# Tor Łyżwiarski Stegny & COS Torwar — Kalendarze iCalendar (`.ics`)

Kalendarze iCalendar (RFC 5545, strefa czasowa `Europe/Warsaw`, zakończenia linii CRLF, zawijanie linii do 75 bajtów UTF-8, deterministyczny `DTSTAMP`) z rozkładem ślizgawek i treningów na **Torze Łyżwiarskim Stegny** (ul. Inspektowa 1, sezon `01.12.2026 – 14.03.2027`) oraz w **COS Torwar Lodowisko** (ul. Łazienkowska 6a, sezon `01.09.2026 – 30.04.2027`).

## Subskrypcja (GitHub Pages)

Strona z przyciskami subskrypcji (`webcal://`), kopiowania linku i pobierania:
- https://gorveenn.github.io/stegny-ical/

Bezpośrednie adresy plików `.ics`:
- **Tor Stegny — Ślizgawki (klienci indywidualni):** `https://gorveenn.github.io/stegny-ical/stegny-slizgawki.ics`
- **Tor Stegny — Treningi klubowe:** `https://gorveenn.github.io/stegny-ical/stegny-treningi-klubowe.ics`
- **Tor Stegny — Pełny harmonogram (+ wydarzenia specjalne z PDF):** `https://gorveenn.github.io/stegny-ical/stegny-wszystko.ics`
- **COS Torwar Lodowisko — Ślizgawki:** `https://gorveenn.github.io/stegny-ical/torwar-slizgawki.ics`

## COS Torwar Lodowisko (sezon 2026/2027)

- **Wtorek:** `20:00–21:30`
- **Czwartek:** `20:00–21:30`
- **Sobota:** `18:30–20:00`
- **Niedziela:** `11:00–12:30` (strefa dla dzieci i uczących się), `18:30–20:00`
- Komunikaty o zamknięciach są automatycznie odczytywane ze strony [COS Torwar](https://torwar.cos.pl/2702/slizgawki-w-cos-torwar-lodowisko) przy użyciu `--fetch`. Bilety online: https://bilety.naszelodowisko.pl/MSI/mvc/pl

## Tor Stegny — bazowy harmonogram (sezon 2026/2027)

- **Ślizgawki (klienci indywidualni):**
  - Poniedziałek–Piątek: `08:30–14:30` (ślizgawka poranna, godziny wyciszenia), `18:45–20:45` (ślizgawka publiczna)
  - Sobota–Niedziela: `12:00–14:00` (godziny wyciszenia), `15:00–17:00`, `18:00–20:00`
- **Treningi klubowe:**
  - Poniedziałek–Piątek: `15:45–18:00`
  - Sobota–Niedziela: `08:30–11:15`, `20:30–22:00`
- **Wyłączenia świąteczne:**
  - `24.12.2026` — nieczynny od `14:30`
  - `25.12.2026` — nieczynny cały dzień
  - `26.12.2026` — nieczynny `08:30–12:00` (ślizgawki weekendowe od `12:00` bez zmian)
  - `31.12.2026` — nieczynny `14:30–22:00`
  - `01.01.2027` — nieczynny `08:30–15:00`
  - `06.01.2027` — nieczynny `08:30–12:00` (otwarte od `12:00`)

Oficjalne źródła Aktywnej Warszawy:
- https://sport.um.warszawa.pl/waw/aktywna-warszawa/osrodek-stegny
- https://sport.um.warszawa.pl/waw/aktywna-warszawa/harmonogram-dostepnosci

## Uruchamianie lokalne

Wygenerowanie plików `.ics` z rozkładu bazowego (czysty Python 3, bez zewnętrznych zależności):

```bash
python3 generate_ics.py
```

Opcjonalne parsowanie okresowych harmonogramów PDF (wymaga `pip install -r requirements.txt`):

```bash
# Lokalny plik PDF
python3 generate_ics.py --pdf harmonogram.pdf

# Bezpośredni URL do PDF
python3 generate_ics.py --pdf-url "https://..." --allow-fetch-fail

# Automatyczna próba pobrania ze strony Aktywnej Warszawy (fallback przy HTTP 403)
python3 generate_ics.py --fetch --allow-fetch-fail
```

Dla każdej daty nadpisanej przez okresowy PDF generator automatycznie dodaje `EXDATE` w bazowych regułach cyklicznych.

## Testy

```bash
python3 -m unittest discover -s tests -v
```
