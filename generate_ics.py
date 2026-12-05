#!/usr/bin/env python3
"""Generator kalendarzy iCalendar (.ics, RFC 5545) dla Toru Łyżwiarskiego Stegny.

Generuje trzy pliki w katalogu wyjściowym:
- stegny-slizgawki.ics
- stegny-treningi-klubowe.ics
- stegny-wszystko.ics

Rozkład bazowy działa w czystym Pythonie (stdlib). Opcjonalnie można dołączyć
okresowe harmonogramy PDF (--pdf, --pdf-url, --fetch, --allow-fetch-fail).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass
from datetime import date, time, timedelta
from pathlib import Path
from typing import Iterable, Sequence

from pdf_parser import (
    HARMONOGRAM_URL,
    FetchError,
    OverrideEvent,
    ParsedPdfSchedule,
    discover_pdf_urls,
    fetch_url_bytes,
    parse_pdf_bytes,
    parse_pdf_file,
)
from torwar_parser import (
    TORWAR_TICKETS_URL,
    TORWAR_URL,
    fetch_torwar_closures,
)

TZID = "Europe/Warsaw"
PRODID = "-//Tor Stegny iCal//Aktywna Warszawa 2026-2027//PL"
DEFAULT_DTSTAMP = "20261201T000000Z"

LOCATION = "Tor Łyżwiarski Stegny, ul. Inspektowa 1, 02-711 Warszawa"
SOURCE_MAIN_URL = (
    "https://sport.um.warszawa.pl/waw/aktywna-warszawa/osrodek-stegny"
)
SOURCE_SCHEDULE_URL = HARMONOGRAM_URL

SEASON_START = date(2026, 12, 1)
SEASON_END = date(2027, 3, 14)
# 2027-03-14 23:59:59 CET (UTC+1) = 2027-03-14 22:59:59Z
SEASON_UNTIL_UTC = "20270314T225959Z"

ICAL_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


@dataclass(frozen=True)
class RecurringSeries:
    """Definicja cyklicznego bloku w rozkładzie bazowym."""

    series_id: str
    category: str  # "slizgawki" | "treningi"
    weekdays: tuple[int, ...]  # 0=Mon .. 6=Sun
    start_time: time
    end_time: time
    summary: str
    description: str


@dataclass(frozen=True)
class HolidayClosure:
    """Wyłączenie świąteczne w sezonie 2026/2027."""

    closure_date: date
    start_time: time
    end_time: time
    note: str


BASE_SERIES: tuple[RecurringSeries, ...] = (
    # Ślizgawki — dni powszednie
    RecurringSeries(
        series_id="slizgawka-pn-pt-poranna",
        category="slizgawki",
        weekdays=(0, 1, 2, 3, 4),
        start_time=time(8, 30),
        end_time=time(14, 30),
        summary="Ślizgawka poranna (godziny wyciszenia)",
        description=(
            "Ślizgawka dla klientów indywidualnych — godziny wyciszenia.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
    RecurringSeries(
        series_id="slizgawka-pn-pt-wieczorna",
        category="slizgawki",
        weekdays=(0, 1, 2, 3, 4),
        start_time=time(18, 45),
        end_time=time(20, 45),
        summary="Ślizgawka publiczna",
        description=(
            "Ślizgawka publiczna dla klientów indywidualnych.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
    # Ślizgawki — weekend
    RecurringSeries(
        series_id="slizgawka-sb-nd-1200",
        category="slizgawki",
        weekdays=(5, 6),
        start_time=time(12, 0),
        end_time=time(14, 0),
        summary="Ślizgawka publiczna (godziny wyciszenia)",
        description=(
            "Ślizgawka weekendowa dla klientów indywidualnych — godziny wyciszenia.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
    RecurringSeries(
        series_id="slizgawka-sb-nd-1500",
        category="slizgawki",
        weekdays=(5, 6),
        start_time=time(15, 0),
        end_time=time(17, 0),
        summary="Ślizgawka publiczna",
        description=(
            "Ślizgawka weekendowa dla klientów indywidualnych.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
    RecurringSeries(
        series_id="slizgawka-sb-nd-1800",
        category="slizgawki",
        weekdays=(5, 6),
        start_time=time(18, 0),
        end_time=time(20, 0),
        summary="Ślizgawka publiczna",
        description=(
            "Ślizgawka weekendowa dla klientów indywidualnych.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
    # Treningi klubowe — dni powszednie
    RecurringSeries(
        series_id="treningi-pn-pt-1545",
        category="treningi",
        weekdays=(0, 1, 2, 3, 4),
        start_time=time(15, 45),
        end_time=time(18, 0),
        summary="Treningi klubowe",
        description=(
            "Treningi klubowe na Torze Łyżwiarskim Stegny.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
    # Treningi klubowe — weekend
    RecurringSeries(
        series_id="treningi-sb-nd-0830",
        category="treningi",
        weekdays=(5, 6),
        start_time=time(8, 30),
        end_time=time(11, 15),
        summary="Treningi klubowe",
        description=(
            "Poranne treningi klubowe na Torze Łyżwiarskim Stegny.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
    RecurringSeries(
        series_id="treningi-sb-nd-2030",
        category="treningi",
        weekdays=(5, 6),
        start_time=time(20, 30),
        end_time=time(22, 0),
        summary="Treningi klubowe",
        description=(
            "Wieczorne treningi klubowe na Torze Łyżwiarskim Stegny.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
    ),
)

HOLIDAY_CLOSURES: tuple[HolidayClosure, ...] = (
    HolidayClosure(
        date(2026, 12, 24),
        time(14, 30),
        time(23, 59),
        "Wigilia — obiekt nieczynny od 14:30",
    ),
    HolidayClosure(
        date(2026, 12, 25),
        time(0, 0),
        time(23, 59),
        "Boże Narodzenie — obiekt nieczynny cały dzień",
    ),
    HolidayClosure(
        date(2026, 12, 26),
        time(8, 30),
        time(12, 0),
        "Drugi dzień Świąt — obiekt nieczynny 08:30–12:00",
    ),
    HolidayClosure(
        date(2026, 12, 31),
        time(14, 30),
        time(22, 0),
        "Sylwester — obiekt nieczynny 14:30–22:00",
    ),
    HolidayClosure(
        date(2027, 1, 1),
        time(8, 30),
        time(15, 0),
        "Nowy Rok — obiekt nieczynny 08:30–15:00",
    ),
    HolidayClosure(
        date(2027, 1, 6),
        time(8, 30),
        time(12, 0),
        "Święto Trzech Króli — obiekt nieczynny 08:30–12:00 (otwarte od 12:00)",
    ),
)

# 06.01.2027 (środa) obiekt jest nieczynny 08:30–12:00, otwarty od 12:00 —
# poranna ślizgawka 08:30–14:30 zostaje skrócona do 12:00–14:30.
HOLIDAY_ADJUSTED_EVENTS: tuple[OverrideEvent, ...] = (
    OverrideEvent(
        event_date=date(2027, 1, 6),
        start_time=time(12, 0),
        end_time=time(14, 30),
        summary="Ślizgawka poranna (godziny wyciszenia — otwarte od 12:00)",
        category="slizgawki",
        description=(
            "Święto Trzech Króli: obiekt nieczynny 08:30–12:00, otwarty od 12:00.\n"
            f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
            f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
        ),
        source="holiday-adjustment",
    ),
)

# ---------------------------------------------------------------------------
# COS Torwar Lodowisko (Torwar II) — sezon 2026/2027
# ---------------------------------------------------------------------------
TORWAR_LOCATION = "COS Torwar Lodowisko, ul. Łazienkowska 6a, 00-449 Warszawa"
TORWAR_SEASON_START = date(2026, 9, 1)
TORWAR_SEASON_END = date(2027, 4, 30)
# 2027-04-30 23:59:59 CEST (UTC+2) = 2027-04-30 21:59:59Z
TORWAR_SEASON_UNTIL_UTC = "20270430T215959Z"
TORWAR_KNOWN_CLOSURES: frozenset[date] = frozenset({date(2026, 11, 1)})

TORWAR_SERIES: tuple[RecurringSeries, ...] = (
    RecurringSeries(
        series_id="torwar-wt-czw-2000",
        category="slizgawki",
        weekdays=(1, 3),  # Wtorek, Czwartek
        start_time=time(20, 0),
        end_time=time(21, 30),
        summary="Ślizgawka ogólnodostępna (COS Torwar)",
        description=(
            "Ogólnodostępna ślizgawka w COS Torwar Lodowisko (operator: Piruet S.C.).\n"
            "Kasa, wypożyczalnia i ostrzalnia otwierane są 30 min przed rozpoczęciem.\n"
            f"Informacje: {TORWAR_URL}\n"
            f"Bilety online: {TORWAR_TICKETS_URL}"
        ),
    ),
    RecurringSeries(
        series_id="torwar-sb-nd-1830",
        category="slizgawki",
        weekdays=(5, 6),  # Sobota, Niedziela
        start_time=time(18, 30),
        end_time=time(20, 0),
        summary="Ślizgawka ogólnodostępna (COS Torwar)",
        description=(
            "Wieczorna ślizgawka ogólnodostępna w COS Torwar Lodowisko (operator: Piruet S.C.).\n"
            "Kasa, wypożyczalnia i ostrzalnia otwierane są 30 min przed rozpoczęciem.\n"
            f"Informacje: {TORWAR_URL}\n"
            f"Bilety online: {TORWAR_TICKETS_URL}"
        ),
    ),
    RecurringSeries(
        series_id="torwar-nd-1100",
        category="slizgawki",
        weekdays=(6,),  # Niedziela
        start_time=time(11, 0),
        end_time=time(12, 30),
        summary="Ślizgawka poranna — strefa dla dzieci (COS Torwar)",
        description=(
            "Poranna ślizgawka ogólnodostępna z wydzieloną częścią lodowiska "
            "dla dzieci i osób uczących się jeździć (operator: Piruet S.C.).\n"
            "Kasa, wypożyczalnia i ostrzalnia otwierane są 30 min przed rozpoczęciem.\n"
            f"Informacje: {TORWAR_URL}\n"
            f"Bilety online: {TORWAR_TICKETS_URL}"
        ),
    ),
)


def escape_ical_text(text: str) -> str:
    """Escapuje tekst zgodnie z RFC 5545 sekcja 3.3.11."""
    escaped = text.replace("\\", "\\\\")
    escaped = escaped.replace("\r\n", "\n").replace("\r", "\n")
    escaped = escaped.replace(";", "\\;").replace(",", "\\,")
    escaped = escaped.replace("\n", "\\n")
    return escaped


def fold_ical_line(line: str, max_octets: int = 75) -> str:
    """Zawija linię iCalendar do maks. 75 bajtów UTF-8 (RFC 5545 sekcja 3.1)."""
    if len(line.encode("utf-8")) <= max_octets:
        return line

    chunks: list[str] = []
    current_chars: list[str] = []
    current_bytes = 0
    limit = max_octets

    for ch in line:
        ch_bytes = len(ch.encode("utf-8"))
        if current_bytes + ch_bytes > limit and current_chars:
            chunks.append("".join(current_chars))
            current_chars = [ch]
            current_bytes = ch_bytes
            # Kolejne linie zaczynają się od spacji (1 bajt), więc na treść zostaje max_octets - 1
            limit = max_octets - 1
        else:
            current_chars.append(ch)
            current_bytes += ch_bytes

    if current_chars:
        chunks.append("".join(current_chars))

    return "\r\n ".join(chunks)


def _first_date_for_weekdays(start: date, weekdays: Iterable[int]) -> date:
    allowed = set(weekdays)
    cur = start
    while cur.weekday() not in allowed:
        cur += timedelta(days=1)
    return cur


def _times_overlap(
    start_a: time, end_a: time, start_b: time, end_b: time
) -> bool:
    return start_a < end_b and start_b < end_a


def _fmt_local_dt(d: date, t: time) -> str:
    return f"{d.strftime('%Y%m%d')}T{t.strftime('%H%M%S')}"


def _vtimezone_lines() -> list[str]:
    return [
        "BEGIN:VTIMEZONE",
        f"TZID:{TZID}",
        f"X-LIC-LOCATION:{TZID}",
        "BEGIN:DAYLIGHT",
        "TZOFFSETFROM:+0100",
        "TZOFFSETTO:+0200",
        "TZNAME:CEST",
        "DTSTART:19700329T020000",
        "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
        "END:DAYLIGHT",
        "BEGIN:STANDARD",
        "TZOFFSETFROM:+0200",
        "TZOFFSETTO:+0100",
        "TZNAME:CET",
        "DTSTART:19701025T030000",
        "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]


def compute_exdates_for_series(
    series: RecurringSeries,
    overridden_dates: set[date] | None = None,
) -> list[date]:
    """Wyznacza posortowaną listę dat EXDATE dla danej serii bazowej."""
    exdates: set[date] = set()

    # 1. Wyłączenia świąteczne
    for closure in HOLIDAY_CLOSURES:
        if (
            SEASON_START <= closure.closure_date <= SEASON_END
            and closure.closure_date.weekday() in series.weekdays
            and _times_overlap(
                series.start_time,
                series.end_time,
                closure.start_time,
                closure.end_time,
            )
        ):
            exdates.add(closure.closure_date)

    # 2. Daty nadpisane przez okresowe PDF-y
    if overridden_dates:
        for d in overridden_dates:
            if (
                SEASON_START <= d <= SEASON_END
                and d.weekday() in series.weekdays
            ):
                exdates.add(d)

    return sorted(exdates)


def _recurring_vevent_lines(
    series: RecurringSeries,
    exdates: Sequence[date],
    dtstamp: str,
    *,
    season_start: date = SEASON_START,
    until_utc: str = SEASON_UNTIL_UTC,
    location: str = LOCATION,
    source_url: str = SOURCE_SCHEDULE_URL,
) -> list[str]:
    first_date = _first_date_for_weekdays(season_start, series.weekdays)
    byday = ",".join(ICAL_WEEKDAYS[w] for w in series.weekdays)
    uid = f"{series.series_id}-2026-2027@stegny-ical"

    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART;TZID={TZID}:{_fmt_local_dt(first_date, series.start_time)}",
        f"DTEND;TZID={TZID}:{_fmt_local_dt(first_date, series.end_time)}",
        f"RRULE:FREQ=WEEKLY;BYDAY={byday};UNTIL={until_utc}",
    ]
    if exdates:
        ex_vals = ",".join(_fmt_local_dt(d, series.start_time) for d in exdates)
        lines.append(f"EXDATE;TZID={TZID}:{ex_vals}")
    lines.extend(
        [
            f"SUMMARY:{escape_ical_text(series.summary)}",
            f"DESCRIPTION:{escape_ical_text(series.description)}",
            f"LOCATION:{escape_ical_text(location)}",
            f"URL:{source_url}",
            f"CATEGORIES:{escape_ical_text(series.category.upper())}",
            "STATUS:CONFIRMED",
            "TRANSP:OPAQUE",
            "END:VEVENT",
        ]
    )
    return lines


def _single_vevent_lines(event: OverrideEvent, dtstamp: str) -> list[str]:
    slug_src = (
        f"{event.event_date.isoformat()}-{event.start_time.strftime('%H%M')}-"
        f"{event.end_time.strftime('%H%M')}-{event.category}-{event.summary}"
    )
    digest = hashlib.sha256(slug_src.encode("utf-8")).hexdigest()[:12]
    uid = (
        f"override-{event.event_date.strftime('%Y%m%d')}-"
        f"{event.start_time.strftime('%H%M')}-{digest}@stegny-ical"
    )
    desc = event.description or (
        f"Ośrodek Stegny (Aktywna Warszawa): {SOURCE_MAIN_URL}\n"
        f"Harmonogram dostępności: {SOURCE_SCHEDULE_URL}"
    )
    return [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART;TZID={TZID}:{_fmt_local_dt(event.event_date, event.start_time)}",
        f"DTEND;TZID={TZID}:{_fmt_local_dt(event.event_date, event.end_time)}",
        f"SUMMARY:{escape_ical_text(event.summary)}",
        f"DESCRIPTION:{escape_ical_text(desc)}",
        f"LOCATION:{escape_ical_text(LOCATION)}",
        f"URL:{SOURCE_SCHEDULE_URL}",
        f"CATEGORIES:{escape_ical_text(event.category.upper())}",
        "STATUS:CONFIRMED",
        "TRANSP:OPAQUE",
        "END:VEVENT",
    ]


def build_calendar_ics(
    cal_name: str,
    cal_desc: str,
    categories: set[str],
    overridden_dates: set[date] | None = None,
    pdf_events: Sequence[OverrideEvent] = (),
    dtstamp: str = DEFAULT_DTSTAMP,
) -> str:
    """Buduje kompletny dokument RFC 5545 (.ics) z zakończeniami CRLF."""
    overridden = overridden_dates or set()
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_ical_text(cal_name)}",
        f"X-WR-CALDESC:{escape_ical_text(cal_desc)}",
        f"X-WR-TIMEZONE:{TZID}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        "X-PUBLISHED-TTL:PT12H",
    ]
    lines.extend(_vtimezone_lines())

    # 1. Cykliczne serie bazowe z EXDATE
    for series in BASE_SERIES:
        if series.category not in categories:
            continue
        exdates = compute_exdates_for_series(series, overridden)
        lines.extend(_recurring_vevent_lines(series, exdates, dtstamp=dtstamp))

    # 2. Korekty świąteczne (jeśli dany dzień nie został nadpisany przez PDF)
    single_events: list[OverrideEvent] = []
    for adj in HOLIDAY_ADJUSTED_EVENTS:
        if adj.category in categories and adj.event_date not in overridden:
            single_events.append(adj)

    # 3. Wydarzenia z okresowych PDF-ów
    for ev in pdf_events:
        if ev.category in categories:
            single_events.append(ev)

    single_events.sort(
        key=lambda e: (e.event_date, e.start_time, e.end_time, e.summary)
    )
    for ev in single_events:
        lines.extend(_single_vevent_lines(ev, dtstamp=dtstamp))

    lines.append("END:VCALENDAR")

    folded = [fold_ical_line(line) for line in lines]
    return "\r\n".join(folded) + "\r\n"


def build_torwar_calendar_ics(
    extra_closures: set[date] | None = None,
    dtstamp: str = DEFAULT_DTSTAMP,
) -> str:
    """Buduje kompletny dokument RFC 5545 (.ics) dla COS Torwar Lodowisko."""
    closures = set(TORWAR_KNOWN_CLOSURES)
    if extra_closures:
        closures.update(extra_closures)

    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_ical_text('COS Torwar — Ślizgawki')}",
        f"X-WR-CALDESC:{escape_ical_text('Ogólnodostępne ślizgawki w COS Torwar Lodowisko (ul. Łazienkowska 6a, Warszawa, sezon 2026/2027).')}",
        f"X-WR-TIMEZONE:{TZID}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        "X-PUBLISHED-TTL:PT12H",
    ]
    lines.extend(_vtimezone_lines())

    for series in TORWAR_SERIES:
        exdates = sorted(
            d
            for d in closures
            if TORWAR_SEASON_START <= d <= TORWAR_SEASON_END
            and d.weekday() in series.weekdays
        )
        lines.extend(
            _recurring_vevent_lines(
                series,
                exdates,
                dtstamp=dtstamp,
                season_start=TORWAR_SEASON_START,
                until_utc=TORWAR_SEASON_UNTIL_UTC,
                location=TORWAR_LOCATION,
                source_url=TORWAR_URL,
            )
        )

    lines.append("END:VCALENDAR")
    folded = [fold_ical_line(line) for line in lines]
    return "\r\n".join(folded) + "\r\n"


def generate_all_calendars(
    output_dir: str | Path = ".",
    schedules: Sequence[ParsedPdfSchedule] = (),
    torwar_closures: set[date] | None = None,
    dtstamp: str = DEFAULT_DTSTAMP,
) -> dict[str, Path]:
    """Generuje pliki .ics (Tor Stegny + COS Torwar) i zapisuje je na dysku."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    overridden_dates: set[date] = set()
    pdf_events: list[OverrideEvent] = []
    for sched in schedules:
        overridden_dates.update(sched.overridden_dates)
        pdf_events.extend(sched.events)

    specs = [
        (
            "stegny-slizgawki.ics",
            "Tor Stegny — Ślizgawki",
            "Ślizgawki publiczne i poranne (godziny wyciszenia) na Torze "
            "Łyżwiarskim Stegny w Warszawie (sezon 2026/2027).",
            {"slizgawki"},
        ),
        (
            "stegny-treningi-klubowe.ics",
            "Tor Stegny — Treningi klubowe",
            "Treningi klubowe na Torze Łyżwiarskim Stegny w Warszawie "
            "(sezon 2026/2027).",
            {"treningi"},
        ),
        (
            "stegny-wszystko.ics",
            "Tor Stegny — Pełny harmonogram",
            "Pełny harmonogram Toru Łyżwiarskiego Stegny: ślizgawki, treningi "
            "klubowe oraz wydarzenia specjalne (sezon 2026/2027).",
            {"slizgawki", "treningi", "specjalne"},
        ),
    ]

    written: dict[str, Path] = {}
    for filename, cal_name, cal_desc, cats in specs:
        content = build_calendar_ics(
            cal_name=cal_name,
            cal_desc=cal_desc,
            categories=cats,
            overridden_dates=overridden_dates,
            pdf_events=pdf_events,
            dtstamp=dtstamp,
        )
        file_path = out_path / filename
        file_path.write_bytes(content.encode("utf-8"))
        written[filename] = file_path

    # COS Torwar Lodowisko
    torwar_content = build_torwar_calendar_ics(
        extra_closures=torwar_closures, dtstamp=dtstamp
    )
    torwar_path = out_path / "torwar-slizgawki.ics"
    torwar_path.write_bytes(torwar_content.encode("utf-8"))
    written["torwar-slizgawki.ics"] = torwar_path

    return written


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generuje pliki iCalendar (.ics) dla Toru Łyżwiarskiego Stegny "
            "(sezon 2026/2027)."
        )
    )
    parser.add_argument(
        "--output-dir",
        default=".",
        help="Katalog docelowy na pliki .ics (domyślnie bieżący katalog).",
    )
    parser.add_argument(
        "--pdf",
        action="append",
        default=[],
        help="Ścieżka do lokalnego pliku PDF z okresowym harmonogramem (można podać wielokrotnie).",
    )
    parser.add_argument(
        "--pdf-url",
        action="append",
        default=[],
        help="Bezpośredni URL do pliku PDF z okresowym harmonogramem (można podać wielokrotnie).",
    )
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Spróbuj pobrać aktualne linki PDF ze strony Aktywnej Warszawy.",
    )
    parser.add_argument(
        "--allow-fetch-fail",
        action="store_true",
        help=(
            "Nie przerywaj generowania, jeśli pobranie PDF (--fetch / --pdf-url) "
            "nie powiedzie się (np. HTTP 403 WAF/geo na serwerach w chmurze)."
        ),
    )
    parser.add_argument(
        "--dtstamp",
        default=DEFAULT_DTSTAMP,
        help=f"Deterministyczny DTSTAMP UTC (domyślnie {DEFAULT_DTSTAMP}).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    schedules: list[ParsedPdfSchedule] = []

    # 1. Lokalne pliki PDF
    for pdf_path in args.pdf:
        schedules.append(parse_pdf_file(pdf_path))

    # 2. Zdalne URL-e PDF
    pdf_urls: list[str] = list(args.pdf_url)
    if args.fetch:
        try:
            discovered = discover_pdf_urls()
            for u in discovered:
                if u not in pdf_urls:
                    pdf_urls.append(u)
            if not discovered:
                print(
                    "Uwaga: nie znaleziono linków PDF na stronie harmonogramu.",
                    file=sys.stderr,
                )
        except FetchError as exc:
            if args.allow_fetch_fail:
                print(
                    f"Uwaga: nie udało się pobrać listy PDF ({exc}). "
                    "Kontynuuję na rozkładzie bazowym.",
                    file=sys.stderr,
                )
            else:
                print(f"Błąd pobierania listy PDF: {exc}", file=sys.stderr)
                return 1

    for url in pdf_urls:
        try:
            pdf_bytes = fetch_url_bytes(url)
            source_name = url.rsplit("/", 1)[-1] or "remote.pdf"
            schedules.append(parse_pdf_bytes(pdf_bytes, source_name=source_name))
        except FetchError as exc:
            if args.allow_fetch_fail:
                print(
                    f"Uwaga: nie udało się pobrać PDF {url} ({exc}). "
                    "Pomijam i kontynuuję.",
                    file=sys.stderr,
                )
            else:
                print(f"Błąd pobierania PDF {url}: {exc}", file=sys.stderr)
                return 1

    torwar_closures: set[date] = set()
    if args.fetch:
        try:
            torwar_closures = fetch_torwar_closures()
        except FetchError as exc:
            if args.allow_fetch_fail:
                print(
                    f"Uwaga: nie udało się pobrać komunikatów COS Torwar ({exc}). "
                    "Kontynuuję na rozkładzie bazowym.",
                    file=sys.stderr,
                )
            else:
                print(f"Błąd pobierania COS Torwar: {exc}", file=sys.stderr)
                return 1

    written = generate_all_calendars(
        output_dir=args.output_dir,
        schedules=schedules,
        torwar_closures=torwar_closures,
        dtstamp=args.dtstamp,
    )
    for name, path in written.items():
        print(f"Wygenerowano: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
