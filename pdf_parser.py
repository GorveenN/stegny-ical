"""Parser okresowych harmonogramów PDF dla Toru Łyżwiarskiego Stegny.

Obsługuje:
- wyciąganie zakresu dat z nagłówka dokumentu,
- scalone komórki w tabelach (poziome i pionowe),
- kolumny wyjątków z konkretnymi datami (np. „czwartek w dniach 10.12.2026”),
- klasyfikację bloków na: slizgawki, treningi, specjalne, nieczynny,
- opcjonalne pobieranie linków do PDF ze strony Aktywnej Warszawy.
"""

from __future__ import annotations

import io
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from pathlib import Path
from typing import Iterable, Sequence

HARMONOGRAM_URL = (
    "https://sport.um.warszawa.pl/waw/aktywna-warszawa/harmonogram-dostepnosci"
)

WEEKDAY_MAP: dict[str, int] = {
    "poniedziałek": 0,
    "poniedzialek": 0,
    "pon": 0,
    "wtorek": 1,
    "wt": 1,
    "środa": 2,
    "sroda": 2,
    "śr": 2,
    "sr": 2,
    "czwartek": 3,
    "czw": 3,
    "piątek": 4,
    "piatek": 4,
    "pt": 4,
    "sobota": 5,
    "sob": 5,
    "niedziela": 6,
    "nd": 6,
    "niedz": 6,
}

DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\b")
DATE_RANGE_RE = re.compile(
    r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\s*(?:[-–—]|do)\s*(\d{1,2})\.(\d{1,2})\.(\d{4})",
    re.IGNORECASE,
)
TIME_RANGE_RE = re.compile(
    r"(\d{1,2})[:.](\d{2})\s*[-–—]\s*(\d{1,2})[:.](\d{2})"
)
PDF_HREF_RE = re.compile(
    r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', re.IGNORECASE
)


@dataclass(frozen=True)
class OverrideEvent:
    """Pojedyncze wydarzenie odczytane z okresowego PDF-a."""

    event_date: date
    start_time: time
    end_time: time
    summary: str
    category: str  # "slizgawki" | "treningi" | "specjalne"
    description: str = ""
    source: str = "pdf"


@dataclass
class ParsedPdfSchedule:
    """Wynik parsowania okresowego PDF-a."""

    events: list[OverrideEvent] = field(default_factory=list)
    overridden_dates: set[date] = field(default_factory=set)
    date_range: tuple[date, date] | None = None
    source_name: str = ""


class FetchError(RuntimeError):
    """Błąd pobierania danych z internetu (np. HTTP 403 WAF/geo)."""


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def extract_date_range(
    text: str, default_year: int = 2026
) -> tuple[date, date] | None:
    """Wyciąga zakres dat (od, do) z tekstu nagłówka PDF."""
    match = DATE_RANGE_RE.search(text)
    if not match:
        return None
    d1, m1, y1, d2, m2, y2 = match.groups()
    end_year = int(y2)
    if y1:
        start_year = int(y1)
    else:
        start_year = end_year - 1 if int(m1) > int(m2) else end_year
    try:
        start = date(start_year, int(m1), int(d1))
        end = date(end_year, int(m2), int(d2))
    except ValueError:
        return None
    if start > end:
        return None
    return (start, end)


def _dates_in_range(
    start: date, end: date, weekdays: Iterable[int]
) -> list[date]:
    allowed = set(weekdays)
    result: list[date] = []
    cur = start
    while cur <= end:
        if cur.weekday() in allowed:
            result.append(cur)
        cur += timedelta(days=1)
    return result


def parse_column_header(
    header_text: str,
    date_range: tuple[date, date] | None = None,
    default_year: int = 2026,
) -> tuple[list[date], bool]:
    """Rozpoznaje daty przypisane do kolumny tabeli.

    Zwraca krotkę ``(lista_dat, czy_kolumna_wyjatkow)``.
    Kolumna wyjątków (np. „czwartek w dniach 10.12.2026”) nadpisuje
    ogólną kolumnę tego samego dnia tygodnia dla wskazanych dat.
    """
    cleaned = _clean_text(header_text)
    low = cleaned.lower()
    if not low:
        return ([], False)

    # 1. Konkretne daty w nagłówku (kolumna wyjątków lub nagłówek z datą)
    explicit_dates: list[date] = []
    for d_str, m_str, y_str in DATE_RE.findall(cleaned):
        day_num = int(d_str)
        month_num = int(m_str)
        if y_str:
            year_num = int(y_str)
        elif date_range is not None:
            start_d, end_d = date_range
            year_num = (
                end_d.year
                if (start_d.year != end_d.year and month_num <= end_d.month)
                else start_d.year
            )
        else:
            year_num = default_year
        try:
            explicit_dates.append(date(year_num, month_num, day_num))
        except ValueError:
            continue

    if explicit_dates:
        is_exception = any(
            kw in low for kw in ("w dniach", "w dniu", "wyjąt", "wyjat", "dnia")
        ) or len(explicit_dates) >= 1
        # Deduplikacja z zachowaniem kolejności
        unique_dates = list(dict.fromkeys(explicit_dates))
        return (unique_dates, is_exception)

    # 2. Zakres dni tygodnia, np. "poniedziałek - piątek", "sobota - niedziela"
    if date_range is None:
        return ([], False)

    range_match = re.search(
        r"([a-ząćęłńóśźż]+)\s*[-–—]\s*([a-ząćęłńóśźż]+)", low
    )
    if range_match:
        left, right = range_match.group(1), range_match.group(2)
        if left in WEEKDAY_MAP and right in WEEKDAY_MAP:
            w_start, w_end = WEEKDAY_MAP[left], WEEKDAY_MAP[right]
            if w_start <= w_end:
                days = list(range(w_start, w_end + 1))
            else:
                days = list(range(w_start, 7)) + list(range(0, w_end + 1))
            return (_dates_in_range(date_range[0], date_range[1], days), False)

    # 3. Pojedynczy dzień lub lista dni (np. "poniedziałek, środa")
    found_weekdays: list[int] = []
    for token in re.findall(r"[a-ząćęłńóśźż]+", low):
        if token in WEEKDAY_MAP and WEEKDAY_MAP[token] not in found_weekdays:
            found_weekdays.append(WEEKDAY_MAP[token])
    if found_weekdays:
        return (
            _dates_in_range(date_range[0], date_range[1], found_weekdays),
            False,
        )

    return ([], False)


def parse_time_range(text: str) -> tuple[time, time] | None:
    """Wyciąga przedział czasowy (HH:MM - HH:MM) z tekstu komórki."""
    match = TIME_RANGE_RE.search(text)
    if not match:
        return None
    h1, m1, h2, m2 = (int(x) for x in match.groups())
    if not (0 <= h1 <= 23 and 0 <= m1 <= 59 and 0 <= h2 <= 23 and 0 <= m2 <= 59):
        return None
    start_t = time(h1, m1)
    end_t = time(h2, m2)
    if end_t <= start_t:
        return None
    return (start_t, end_t)


def classify_entry(text: str) -> str:
    """Klasyfikuje wpis harmonogramu PDF do kategorii kalendarza."""
    low = _clean_text(text).lower()
    if any(
        kw in low
        for kw in (
            "nieczynny",
            "nieczynne",
            "zamknięt",
            "zamkniet",
            "przerwa techniczna",
            "czyszczenie lodu",
            "konserwacja",
        )
    ):
        return "nieczynny"
    if any(
        kw in low
        for kw in (
            "łyżwiarskie czwartki",
            "lyzwiarskie czwartki",
            "zawody",
            "mistrzostwa",
            "puchar",
            "impreza",
            "pokaz",
            "wydarzenie",
            "festiwal",
        )
    ):
        return "specjalne"
    if any(
        kw in low
        for kw in (
            "trening",
            "klub",
            "sekcj",
            "szkoł",
            "szkol",
            "kadra",
            "zajęcia zorganizowane",
            "zajecia zorganizowane",
        )
    ):
        return "treningi"
    if any(
        kw in low
        for kw in (
            "ślizgawka",
            "slizgawka",
            "klienci indywidualni",
            "indywidualn",
            "wyciszenia",
            "ogólnodostępn",
            "ogolnodostepn",
            "publiczn",
        )
    ):
        return "slizgawki"
    return "specjalne"


def normalize_merged_table(
    raw_table: Sequence[Sequence[str | None]],
) -> list[list[str]]:
    """Normalizuje tabelę z pdfplumber uwzględniając scalone komórki.

    - Wiersz nagłówkowy (wiersz 0): puste komórki dziedziczą po lewej, jeśli są
      wynikiem poziomego scalenia.
    - Wiersze danych:
      * Kolumna 0 (godziny): puste komórki dziedziczą poprzednią wartość
        pionowo tylko gdy wiersz ma zawartość w innych kolumnach.
      * Pozostałe kolumny: komórka ``None`` (w odróżnieniu od pustego stringa
        lub jawnego wpisu) jest interpretowana jako scalenie poziome z komórką
        po lewej, jeśli w wierszu nie jest to kolumna godzin.
    """
    if not raw_table:
        return []

    max_cols = max((len(row) for row in raw_table), default=0)
    grid: list[list[str | None]] = [
        list(row) + [None] * (max_cols - len(row)) for row in raw_table
    ]

    result: list[list[str]] = []
    for r_idx, row in enumerate(grid):
        cleaned_row: list[str] = []
        for c_idx, cell in enumerate(row):
            if cell is None:
                if r_idx == 0 and c_idx > 0:
                    # Scalony poziomo nagłówek
                    cleaned_row.append(cleaned_row[c_idx - 1])
                elif r_idx > 0 and c_idx == 0:
                    # Scalona pionowo kolumna godzin
                    cleaned_row.append(result[r_idx - 1][0] if result else "")
                elif r_idx > 0 and c_idx > 0:
                    # Scalenie poziome lub pionowe: jeśli w wierszu powyżej ta
                    # sama kolumna miała wartość bez własnego zakresu godzin,
                    # a komórka po lewej ma wartość, propaguj z lewej.
                    left_val = cleaned_row[c_idx - 1] if c_idx > 1 else ""
                    if left_val:
                        cleaned_row.append(left_val)
                    else:
                        cleaned_row.append("")
                else:
                    cleaned_row.append("")
            else:
                cleaned_row.append(_clean_text(cell))
        result.append(cleaned_row)

    return result


def _build_event_title(raw_text: str, category: str) -> str:
    """Tworzy czytelny tytuł wydarzenia bez powielania zakresu godzin."""
    without_time = TIME_RANGE_RE.sub("", raw_text).strip(" -–—:;,\n\t")
    without_time = _clean_text(without_time)
    if not without_time:
        if category == "slizgawki":
            return "Ślizgawka publiczna (Tor Stegny)"
        if category == "treningi":
            return "Treningi klubowe (Tor Stegny)"
        return "Wydarzenie specjalne (Tor Stegny)"
    return without_time


def parse_schedule_tables(
    tables: Sequence[Sequence[Sequence[str | None]]],
    full_text: str = "",
    default_year: int = 2026,
    source_name: str = "pdf",
) -> ParsedPdfSchedule:
    """Parsuje listę tabel (w formacie zwracanym przez pdfplumber) do harmonogramu."""
    date_range = extract_date_range(full_text, default_year=default_year)
    parsed = ParsedPdfSchedule(date_range=date_range, source_name=source_name)

    # Zbieramy wydarzenia rozdzielone na ogólne i z kolumn wyjątków,
    # aby kolumny wyjątków nadpisywały ogólne kolumny dla tych samych dat.
    regular_by_date: dict[date, list[OverrideEvent]] = {}
    exception_by_date: dict[date, list[OverrideEvent]] = {}
    exception_dates: set[date] = set()

    for raw_table in tables:
        table = normalize_merged_table(raw_table)
        if len(table) < 2:
            continue

        # Znajdź wiersz nagłówkowy (pierwszy wiersz z rozpoznanymi datami/dniami)
        header_idx = 0
        col_headers: dict[int, tuple[list[date], bool]] = {}
        for idx, row in enumerate(table[:3]):
            candidate: dict[int, tuple[list[date], bool]] = {}
            for c_idx, cell in enumerate(row):
                dates, is_exc = parse_column_header(
                    cell, date_range=date_range, default_year=default_year
                )
                if dates:
                    candidate[c_idx] = (dates, is_exc)
            if candidate:
                header_idx = idx
                col_headers = candidate
                break

        if not col_headers:
            continue

        for c_idx, (dates, is_exc) in col_headers.items():
            for d in dates:
                parsed.overridden_dates.add(d)
                if is_exc:
                    exception_dates.add(d)

        # Przetwarzaj wiersze danych pod nagłówkiem
        for row in table[header_idx + 1 :]:
            row_time = parse_time_range(row[0]) if row else None
            for c_idx, (dates, is_exc) in col_headers.items():
                if c_idx >= len(row):
                    continue
                cell_text = row[c_idx]
                if not cell_text:
                    continue

                # Komórka może zawierać wiele bloków (każdy ze swoim zakresem godzin)
                cell_time = parse_time_range(cell_text) or row_time
                if cell_time is None:
                    continue

                category = classify_entry(cell_text)
                if category == "nieczynny":
                    # Sama obecność daty w overridden_dates spowoduje wykluczenie
                    # reguł bazowych przez EXDATE.
                    continue

                title = _build_event_title(cell_text, category)
                target_map = exception_by_date if is_exc else regular_by_date
                for d in dates:
                    ev = OverrideEvent(
                        event_date=d,
                        start_time=cell_time[0],
                        end_time=cell_time[1],
                        summary=title,
                        category=category,
                        description=(
                            f"Harmonogram okresowy PDF ({source_name}). "
                            f"Wpis źródłowy: {cell_text}"
                        ),
                        source=source_name,
                    )
                    target_map.setdefault(d, []).append(ev)

    # Połącz: dla dat z kolumn wyjątków użyj wyłącznie wpisów z wyjątków
    all_dates = sorted(parsed.overridden_dates)
    seen_keys: set[tuple[date, time, time, str, str]] = set()
    for d in all_dates:
        day_events = (
            exception_by_date.get(d, [])
            if d in exception_dates
            else regular_by_date.get(d, [])
        )
        for ev in day_events:
            key = (
                ev.event_date,
                ev.start_time,
                ev.end_time,
                ev.summary,
                ev.category,
            )
            if key not in seen_keys:
                seen_keys.add(key)
                parsed.events.append(ev)

    parsed.events.sort(key=lambda e: (e.event_date, e.start_time, e.end_time))
    return parsed


def parse_pdf_bytes(
    pdf_bytes: bytes, source_name: str = "pdf", default_year: int = 2026
) -> ParsedPdfSchedule:
    """Parsuje bajty pliku PDF przy użyciu pdfplumber."""
    try:
        import pdfplumber  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Do parsowania plików PDF wymagany jest pakiet pdfplumber "
            "(pip install -r requirements.txt)."
        ) from exc

    all_tables: list[list[list[str | None]]] = []
    text_parts: list[str] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            if page_text:
                text_parts.append(page_text)
            page_tables = page.extract_tables() or []
            all_tables.extend(page_tables)

    return parse_schedule_tables(
        tables=all_tables,
        full_text="\n".join(text_parts),
        default_year=default_year,
        source_name=source_name,
    )


def parse_pdf_file(
    pdf_path: str | Path, default_year: int = 2026
) -> ParsedPdfSchedule:
    """Parsuje lokalny plik PDF."""
    path = Path(pdf_path)
    return parse_pdf_bytes(
        path.read_bytes(), source_name=path.name, default_year=default_year
    )


def fetch_url_bytes(url: str, timeout: int = 20) -> bytes:
    """Pobiera zawartość URL; rzuca FetchError przy błędach HTTP/sieci (np. 403)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/pdf,*/*;q=0.8",
            "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise FetchError(f"HTTP {exc.code} podczas pobierania {url}") from exc
    except urllib.error.URLError as exc:
        raise FetchError(f"Błąd sieci podczas pobierania {url}: {exc}") from exc
    except TimeoutError as exc:
        raise FetchError(f"Timeout podczas pobierania {url}") from exc


def discover_pdf_urls(
    page_url: str = HARMONOGRAM_URL, timeout: int = 20
) -> list[str]:
    """Wyszukuje linki do PDF-ów harmonogramu na stronie Aktywnej Warszawy."""
    html_bytes = fetch_url_bytes(page_url, timeout=timeout)
    html = html_bytes.decode("utf-8", errors="replace")
    urls: list[str] = []
    for href in PDF_HREF_RE.findall(html):
        full_url = urllib.parse.urljoin(page_url, href)
        if "stegny" in full_url.lower() or "harmonogram" in full_url.lower():
            if full_url not in urls:
                urls.append(full_url)
    # Jeśli brak dopasowania po nazwie, zwróć wszystkie znalezione PDF-y
    if not urls:
        for href in PDF_HREF_RE.findall(html):
            full_url = urllib.parse.urljoin(page_url, href)
            if full_url not in urls:
                urls.append(full_url)
    return urls
