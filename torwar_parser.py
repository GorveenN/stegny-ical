"""Parser komunikatów ze strony COS Torwar Lodowisko.

Wyciąga daty wyłączeń / odwołanych ślizgawek (np. „UWAGA: 1 listopada 2026 r.
COS Torwar Lodowisko będzie nieczynne.”) z HTML oficjalnej strony COS Torwar.
Działa w czystym Pythonie (stdlib).
"""

from __future__ import annotations

import html as html_lib
import re
from datetime import date, timedelta

from pdf_parser import fetch_url_bytes

TORWAR_URL = "https://torwar.cos.pl/2702/slizgawki-w-cos-torwar-lodowisko"
TORWAR_TICKETS_URL = "https://bilety.naszelodowisko.pl/MSI/mvc/pl"

POLISH_MONTHS: dict[str, int] = {
    "stycznia": 1,
    "styczen": 1,
    "styczeń": 1,
    "lutego": 2,
    "luty": 2,
    "marca": 3,
    "marzec": 3,
    "kwietnia": 4,
    "kwiecien": 4,
    "kwiecień": 4,
    "maja": 5,
    "maj": 5,
    "czerwca": 6,
    "czerwiec": 6,
    "lipca": 7,
    "lipiec": 7,
    "sierpnia": 8,
    "sierpien": 8,
    "sierpień": 8,
    "września": 9,
    "wrzesnia": 9,
    "wrzesień": 9,
    "wrzesien": 9,
    "października": 10,
    "pazdziernika": 10,
    "październik": 10,
    "pazdziernik": 10,
    "listopada": 11,
    "listopad": 11,
    "grudnia": 12,
    "grudzien": 12,
    "grudzień": 12,
}

CLOSURE_KEYWORDS = (
    "nieczyn",
    "odwoł",
    "odwol",
    "brak ślizgaw",
    "brak slizgaw",
    "nie odbęd",
    "nie odbed",
    "zamknięt",
    "zamkniet",
)

MONTH_PATTERN = "|".join(sorted(POLISH_MONTHS.keys(), key=len, reverse=True))
NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
NUMERIC_RANGE_RE = re.compile(
    r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\s*[-–—]\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\b"
)
POLISH_RANGE_RE = re.compile(
    rf"\b(\d{{1,2}})\s*[-–—]\s*(\d{{1,2}})\s+({MONTH_PATTERN})\s+(\d{{4}})\b",
    re.IGNORECASE,
)
POLISH_SINGLE_RE = re.compile(
    rf"\b(\d{{1,2}})\s+({MONTH_PATTERN})\s+(\d{{4}})\b",
    re.IGNORECASE,
)


def _html_to_lines(raw_html: str) -> list[str]:
    cleaned = re.sub(
        r"<(script|style)[^>]*>.*?</\1>", "", raw_html, flags=re.S | re.I
    )
    text = html_lib.unescape(re.sub(r"<[^>]+>", "\n", cleaned))
    return [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]


def extract_closure_dates_from_text(text: str) -> set[date]:
    """Wyciąga daty wyłączeń z linii tekstu zawierających słowa kluczowe zamknięcia."""
    closures: set[date] = set()
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            continue
        low = line.lower()
        if not any(kw in low for kw in CLOSURE_KEYWORDS):
            continue

        # 1. Zakresy numeryczne: 24.12-26.12.2026 lub 24.12.2026 - 26.12.2026
        for d1, m1, y1, d2, m2, y2 in NUMERIC_RANGE_RE.findall(line):
            end_y = int(y2)
            start_y = int(y1) if y1 else (end_y - 1 if int(m1) > int(m2) else end_y)
            try:
                cur = date(start_y, int(m1), int(d1))
                end = date(end_y, int(m2), int(d2))
            except ValueError:
                continue
            while cur <= end:
                closures.add(cur)
                cur += timedelta(days=1)

        # 2. Pojedyncze daty numeryczne: 24.12.2026
        for d_s, m_s, y_s in NUMERIC_DATE_RE.findall(line):
            try:
                closures.add(date(int(y_s), int(m_s), int(d_s)))
            except ValueError:
                continue

        # 3. Zakresy słowne: 24-26 grudnia 2026
        for d1, d2, m_word, y_s in POLISH_RANGE_RE.findall(line):
            month = POLISH_MONTHS.get(m_word.lower())
            if not month:
                continue
            try:
                cur = date(int(y_s), month, int(d1))
                end = date(int(y_s), month, int(d2))
            except ValueError:
                continue
            while cur <= end:
                closures.add(cur)
                cur += timedelta(days=1)

        # 4. Pojedyncze daty słowne: 1 listopada 2026
        for d_s, m_word, y_s in POLISH_SINGLE_RE.findall(line):
            month = POLISH_MONTHS.get(m_word.lower())
            if not month:
                continue
            try:
                closures.add(date(int(y_s), month, int(d_s)))
            except ValueError:
                continue

    return closures


def extract_closure_dates_from_html(raw_html: str) -> set[date]:
    """Wyciąga daty wyłączeń ze źródła HTML strony COS Torwar."""
    lines = _html_to_lines(raw_html)
    return extract_closure_dates_from_text("\n".join(lines))


def fetch_torwar_closures(
    url: str = TORWAR_URL, timeout: int = 20
) -> set[date]:
    """Pobiera stronę COS Torwar i zwraca wykryte daty wyłączeń."""
    raw = fetch_url_bytes(url, timeout=timeout).decode("utf-8", errors="replace")
    return extract_closure_dates_from_html(raw)
