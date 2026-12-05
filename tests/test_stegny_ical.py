"""Testy jednostkowe dla generatora iCalendar Toru Łyżwiarskiego Stegny."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, time
from pathlib import Path
from unittest import mock

import generate_ics
import pdf_parser
import torwar_parser

REPO_ROOT = Path(__file__).resolve().parent.parent


def unfold_ics(raw_bytes: bytes) -> list[str]:
    """Rozwija linie iCalendar (RFC 5545 sekcja 3.1) i sprawdza CRLF."""
    text = raw_bytes.decode("utf-8")
    # Każdy znak \n musi być poprzedzony \r
    if "\n" in text.replace("\r\n", ""):
        raise AssertionError("Wykryto zakończenie linii LF bez CR (wymagane CRLF).")
    if "\r" in text.replace("\r\n", ""):
        raise AssertionError("Wykryto samotny znak CR bez LF.")
    raw_lines = text.split("\r\n")
    # Ostatni element po końcowym CRLF powinien być pusty
    if raw_lines and raw_lines[-1] == "":
        raw_lines = raw_lines[:-1]

    unfolded: list[str] = []
    for line in raw_lines:
        if line.startswith((" ", "\t")):
            if not unfolded:
                raise AssertionError("Linia kontynuacji na początku pliku.")
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    return unfolded


def extract_vevents(unfolded_lines: list[str]) -> list[dict[str, list[str]]]:
    """Parsuje bloki VEVENT do listy słowników {klucz_właściwości: [wartości]}."""
    events: list[dict[str, list[str]]] = []
    current: dict[str, list[str]] | None = None
    for line in unfolded_lines:
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            assert current is not None
            events.append(current)
            current = None
        elif current is not None and ":" in line:
            prop, val = line.split(":", 1)
            current.setdefault(prop, []).append(val)
    return events


class TestRFC5545AndBaseSchedule(unittest.TestCase):
    def _assert_rfc5545_valid(self, raw_bytes: bytes) -> list[str]:
        text = raw_bytes.decode("utf-8")
        self.assertTrue(text.endswith("\r\n"), "Plik musi kończyć się CRLF.")
        physical_lines = text.split("\r\n")[:-1]
        for idx, phys_line in enumerate(physical_lines, start=1):
            byte_len = len(phys_line.encode("utf-8"))
            self.assertLessEqual(
                byte_len,
                75,
                f"Linia {idx} przekracza 75 bajtów UTF-8 ({byte_len}): {phys_line!r}",
            )

        unfolded = unfold_ics(raw_bytes)
        self.assertEqual(unfolded[0], "BEGIN:VCALENDAR")
        self.assertEqual(unfolded[-1], "END:VCALENDAR")
        self.assertIn("VERSION:2.0", unfolded)
        self.assertIn(f"PRODID:{generate_ics.PRODID}", unfolded)
        self.assertIn("BEGIN:VTIMEZONE", unfolded)
        self.assertIn("TZID:Europe/Warsaw", unfolded)
        self.assertIn("END:VTIMEZONE", unfolded)

        events = extract_vevents(unfolded)
        self.assertGreater(len(events), 0)
        uids: set[str] = set()
        for ev in events:
            self.assertIn("UID", ev)
            uid = ev["UID"][0]
            self.assertNotIn(uid, uids, f"Zduplikowany UID: {uid}")
            uids.add(uid)
            self.assertEqual(ev.get("DTSTAMP"), [generate_ics.DEFAULT_DTSTAMP])
            self.assertIn("DTSTART;TZID=Europe/Warsaw", ev)
            self.assertIn("DTEND;TZID=Europe/Warsaw", ev)
            self.assertIn("SUMMARY", ev)
            self.assertIn("LOCATION", ev)
            if "RRULE" in ev:
                rrule = ev["RRULE"][0]
                self.assertTrue(
                    f"UNTIL={generate_ics.SEASON_UNTIL_UTC}" in rrule
                    or f"UNTIL={generate_ics.TORWAR_SEASON_UNTIL_UTC}" in rrule,
                    f"Nieoczekiwane UNTIL w RRULE: {rrule}",
                )
        return unfolded

    def test_fold_ical_line_multibyte_utf8(self) -> None:
        line = "SUMMARY:" + "Ślizgawka łyżwiarska żółć gęślą jaźń " * 5
        folded = generate_ics.fold_ical_line(line)
        for part in folded.split("\r\n"):
            self.assertLessEqual(len(part.encode("utf-8")), 75)
        # Sprawdź bezstratne rozwinięcie
        reconstructed = folded.replace("\r\n ", "")
        self.assertEqual(reconstructed, line)

    def test_generate_all_calendars_rfc5545_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            files1 = generate_ics.generate_all_calendars(output_dir=tmp1)
            files2 = generate_ics.generate_all_calendars(output_dir=tmp2)

            expected_names = {
                "stegny-slizgawki.ics",
                "stegny-treningi-klubowe.ics",
                "stegny-wszystko.ics",
                "torwar-slizgawki.ics",
            }
            self.assertEqual(set(files1.keys()), expected_names)

            for name in expected_names:
                b1 = files1[name].read_bytes()
                b2 = files2[name].read_bytes()
                self.assertEqual(b1, b2, f"Plik {name} nie jest deterministyczny.")
                self._assert_rfc5545_valid(b1)

    def test_holiday_exdates_and_trzech_kroli_adjustment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            files = generate_ics.generate_all_calendars(output_dir=tmp)

            slizgawki_events = extract_vevents(
                unfold_ics(files["stegny-slizgawki.ics"].read_bytes())
            )
            by_uid = {ev["UID"][0]: ev for ev in slizgawki_events}

            # Poranna pn-pt 08:30-14:30: wykluczone 25.12, 01.01, 06.01 (NIE 24.12, NIE 31.12)
            morning = by_uid["slizgawka-pn-pt-poranna-2026-2027@stegny-ical"]
            ex_morning = morning["EXDATE;TZID=Europe/Warsaw"][0].split(",")
            self.assertEqual(
                ex_morning,
                [
                    "20261225T083000",
                    "20270101T083000",
                    "20270106T083000",
                ],
            )

            # Wieczorna pn-pt 18:45-20:45: wykluczone 24.12, 25.12, 31.12
            evening = by_uid["slizgawka-pn-pt-wieczorna-2026-2027@stegny-ical"]
            ex_evening = evening["EXDATE;TZID=Europe/Warsaw"][0].split(",")
            self.assertEqual(
                ex_evening,
                [
                    "20261224T184500",
                    "20261225T184500",
                    "20261231T184500",
                ],
            )

            # Weekend 12:00-14:00: 26.12 nieczynne tylko 08:30-12:00, więc bez EXDATE
            wknd_12 = by_uid["slizgawka-sb-nd-1200-2026-2027@stegny-ical"]
            self.assertNotIn("EXDATE;TZID=Europe/Warsaw", wknd_12)

            # 06.01.2027 korekta 12:00-14:30 obecna w ślizgawkach
            adjusted = [
                ev
                for ev in slizgawki_events
                if ev["DTSTART;TZID=Europe/Warsaw"][0] == "20270106T120000"
                and ev["DTEND;TZID=Europe/Warsaw"][0] == "20270106T143000"
            ]
            self.assertEqual(len(adjusted), 1)

            # Treningi klubowe weekend poranne 08:30-11:15: wykluczony 26.12
            treningi_events = extract_vevents(
                unfold_ics(files["stegny-treningi-klubowe.ics"].read_bytes())
            )
            tr_by_uid = {ev["UID"][0]: ev for ev in treningi_events}
            tr_wknd = tr_by_uid["treningi-sb-nd-0830-2026-2027@stegny-ical"]
            self.assertEqual(
                tr_wknd["EXDATE;TZID=Europe/Warsaw"][0].split(","),
                ["20261226T083000"],
            )

    def test_committed_ics_files_if_present(self) -> None:
        for fname in (
            "stegny-slizgawki.ics",
            "stegny-treningi-klubowe.ics",
            "stegny-wszystko.ics",
            "torwar-slizgawki.ics",
        ):
            path = REPO_ROOT / fname
            if path.exists():
                self._assert_rfc5545_valid(path.read_bytes())


class TestPdfParserAndExdateOverride(unittest.TestCase):
    def test_extract_date_range(self) -> None:
        self.assertEqual(
            pdf_parser.extract_date_range("Harmonogram 01.12.2026 - 14.12.2026"),
            (date(2026, 12, 1), date(2026, 12, 14)),
        )
        self.assertEqual(
            pdf_parser.extract_date_range("Obowiązuje od 28.12 do 10.01.2027"),
            (date(2026, 12, 28), date(2027, 1, 10)),
        )

    def test_exception_column_and_merged_cells(self) -> None:
        full_text = "Harmonogram dostępności Tor Stegny 07.12.2026 - 13.12.2026"
        # Symulacja tabeli z pdfplumber:
        # - scalone poziomo komórki (None) w wierszu 18:45-20:45 dla pn-śr
        # - kolumna wyjątków: "czwartek w dniach 10.12.2026" z Łyżwiarskimi Czwartkami
        raw_table = [
            [
                "Godziny",
                "poniedziałek",
                "wtorek",
                "czwartek",
                "czwartek w dniach 10.12.2026",
            ],
            [
                "08:30-14:30",
                "Ślizgawka poranna",
                None,
                "Ślizgawka poranna",
                "Ślizgawka poranna (godziny wyciszenia)",
            ],
            [
                "15:45-18:00",
                "Treningi klubowe",
                None,
                "Treningi klubowe",
                "Łyżwiarskie Czwartki 16:00-18:00",
            ],
            [
                "18:45-20:45",
                "Ślizgawka publiczna",
                None,
                "Ślizgawka publiczna",
                "Nieczynny (przerwa techniczna)",
            ],
        ]

        parsed = pdf_parser.parse_schedule_tables(
            tables=[raw_table], full_text=full_text, source_name="test.pdf"
        )

        # 07.12 (pn), 08.12 (wt), 10.12 (czw) powinny być w overridden_dates
        self.assertIn(date(2026, 12, 7), parsed.overridden_dates)
        self.assertIn(date(2026, 12, 8), parsed.overridden_dates)
        self.assertIn(date(2026, 12, 10), parsed.overridden_dates)

        # Dla 08.12 (wtorek) scalone komórki None przejęły wpisy z poniedziałku
        tue_events = [e for e in parsed.events if e.event_date == date(2026, 12, 8)]
        self.assertEqual(len(tue_events), 3)

        # Dla 10.12 (czwartek) kolumna wyjątków nadpisała zwykły czwartek:
        # - brak wieczornej ślizgawki (nieczynny),
        # - obecne Łyżwiarskie Czwartki 16:00-18:00 jako "specjalne"
        thu_events = [e for e in parsed.events if e.event_date == date(2026, 12, 10)]
        self.assertEqual(len(thu_events), 2)
        special = [e for e in thu_events if e.category == "specjalne"]
        self.assertEqual(len(special), 1)
        self.assertEqual(special[0].start_time, time(16, 0))
        self.assertEqual(special[0].end_time, time(18, 0))
        self.assertIn("Łyżwiarskie Czwartki", special[0].summary)

        # Sprawdź integrację z generatorem: automatyczne EXDATE + dystrybucja do 3 plików
        with tempfile.TemporaryDirectory() as tmp:
            files = generate_ics.generate_all_calendars(
                output_dir=tmp, schedules=[parsed]
            )
            slizgawki_ev = extract_vevents(
                unfold_ics(files["stegny-slizgawki.ics"].read_bytes())
            )
            wszystko_ev = extract_vevents(
                unfold_ics(files["stegny-wszystko.ics"].read_bytes())
            )

            # W regule bazowej wieczornej ślizgawki pn-pt pojawiły się EXDATE dla 07, 08, 10.12
            by_uid = {ev["UID"][0]: ev for ev in slizgawki_ev}
            evening_ex = by_uid[
                "slizgawka-pn-pt-wieczorna-2026-2027@stegny-ical"
            ]["EXDATE;TZID=Europe/Warsaw"][0].split(",")
            self.assertIn("20261207T184500", evening_ex)
            self.assertIn("20261208T184500", evening_ex)
            self.assertIn("20261210T184500", evening_ex)

            # Łyżwiarskie Czwartki tylko w stegny-wszystko.ics, nie w stegny-slizgawki.ics
            self.assertFalse(
                any(
                    "Łyżwiarskie Czwartki" in ev["SUMMARY"][0]
                    for ev in slizgawki_ev
                )
            )
            self.assertTrue(
                any(
                    "Łyżwiarskie Czwartki" in ev["SUMMARY"][0]
                    for ev in wszystko_ev
                )
            )

    def test_cli_allow_fetch_fail_falls_back_to_base_schedule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(
                    generate_ics,
                    "discover_pdf_urls",
                    side_effect=pdf_parser.FetchError("HTTP 403"),
                ),
                mock.patch.object(
                    generate_ics,
                    "fetch_torwar_closures",
                    side_effect=pdf_parser.FetchError("HTTP 503"),
                ),
            ):
                rc = generate_ics.main(
                    ["--output-dir", tmp, "--fetch", "--allow-fetch-fail"]
                )
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "stegny-slizgawki.ics").exists())
            self.assertTrue((Path(tmp) / "stegny-treningi-klubowe.ics").exists())
            self.assertTrue((Path(tmp) / "stegny-wszystko.ics").exists())
            self.assertTrue((Path(tmp) / "torwar-slizgawki.ics").exists())


class TestTorwarCalendarAndParser(unittest.TestCase):
    def test_extract_closure_dates_from_html(self) -> None:
        sample_html = """
        <html><body>
          <p>UWAGA: 1 listopada 2026 r. COS Torwar Lodowisko będzie nieczynne.</p>
          <p>W dniach 24-26 grudnia 2026 r. ślizgawki są odwołane.</p>
          <p>Dnia 01.01.2027 brak ślizgawek ogólnodostępnych.</p>
          <p>Zwykły komunikat z datą 15 grudnia 2026 bez słowa o zamknięciu.</p>
        </body></html>
        """
        dates = torwar_parser.extract_closure_dates_from_html(sample_html)
        self.assertEqual(
            dates,
            {
                date(2026, 11, 1),
                date(2026, 12, 24),
                date(2026, 12, 25),
                date(2026, 12, 26),
                date(2027, 1, 1),
            },
        )

    def test_torwar_calendar_schedule_and_exdates(self) -> None:
        # 2026-11-01 to niedziela (known closure), 2026-12-24 to czwartek (extra closure)
        ics_str = generate_ics.build_torwar_calendar_ics(
            extra_closures={date(2026, 12, 24)}
        )
        events = extract_vevents(unfold_ics(ics_str.encode("utf-8")))
        by_uid = {ev["UID"][0]: ev for ev in events}

        self.assertEqual(len(events), 3)

        wt_czw = by_uid["torwar-wt-czw-2000-2026-2027@stegny-ical"]
        self.assertEqual(
            wt_czw["EXDATE;TZID=Europe/Warsaw"][0].split(","),
            ["20261224T200000"],
        )

        sb_nd = by_uid["torwar-sb-nd-1830-2026-2027@stegny-ical"]
        self.assertEqual(
            sb_nd["EXDATE;TZID=Europe/Warsaw"][0].split(","),
            ["20261101T183000"],
        )

        nd_11 = by_uid["torwar-nd-1100-2026-2027@stegny-ical"]
        self.assertEqual(
            nd_11["EXDATE;TZID=Europe/Warsaw"][0].split(","),
            ["20261101T110000"],
        )


if __name__ == "__main__":
    unittest.main()
