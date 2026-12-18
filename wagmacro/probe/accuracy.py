"""Probe: two data gaps in the score, and whether they can be filled.

A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

  1. NZD 2-YEAR YIELD. The board has never had an NZD yield source, so
     NZD's Rates part is always blank. Candidate: the Reserve Bank of
     New Zealand's wholesale interest rates table B2 (daily, Excel),
     which carries the 2-year government bond yield. Fixed addresses
     first, then the .xlsx links listed on RBNZ's own page. The Excel
     file is read with the standard library (it is a zip of XML).

  2. POSITIONING HISTORY. The Positioning part is meant to rank this
     week's hedge-fund bet against the contract's own past year (52
     weeks), but the weekly CFTC file only holds the current week and
     the score has never been handed any history — so it always falls
     back to fixed level bands. The CFTC publishes each year's weeks as
     a zip (Traders in Financial Futures, futures only). This checks
     that GitHub can read them and that they hold 52+ weeks per contract.

Run:  python -m wagmacro.probe.accuracy
It always exits 0: a failed probe is a finding, not a broken build.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from xml.etree import ElementTree as ET

UTC = timezone.utc

RBNZ_CANDIDATES = (
    "https://www.rbnz.govt.nz/-/media/project/sites/rbnz/files/statistics/series/b/b2/hb2-daily.xlsx",
    "https://www.rbnz.govt.nz/-/media/ReserveBank/Files/Statistics/tables/b2/hb2-daily.xlsx",
)
RBNZ_PAGES = (
    "https://www.rbnz.govt.nz/statistics/series/exchange-and-interest-rates/wholesale-interest-rates",
    "https://www.rbnz.govt.nz/statistics/series/exchange-and-interest-rates",
)
CFTC_YEAR = "https://www.cftc.gov/files/dea/history/fut_fin_txt_{}.zip"

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


# --------------------------------------------------------------------------
# Pure helpers — tested offline in tests/test_probe_accuracy.py
# --------------------------------------------------------------------------

def xlsx_rows(data: bytes, sheet_index: int = 0, max_rows: int = 20000) -> list[list[str]]:
    """Cell text of one worksheet, row by row, without openpyxl."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        sheets = sorted(n for n in z.namelist()
                        if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not sheets:
            return []
        name = sheets[min(sheet_index, len(sheets) - 1)]
        root = ET.fromstring(z.read(name))
    out = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        cells: dict[int, str] = {}
        for c in row.findall("m:c", _NS):
            letters = re.match(r"[A-Z]*", c.get("r", "")).group()
            col = 0
            for ch in letters:
                col = col * 26 + (ord(ch) - 64)
            v = c.find("m:v", _NS)
            text = ""
            if c.get("t") == "s" and v is not None:
                text = shared[int(v.text)]
            elif c.get("t") == "inlineStr":
                t = c.find(".//m:t", _NS)
                text = t.text if t is not None else ""
            elif v is not None:
                text = v.text or ""
            cells[max(col - 1, 0)] = text
        if cells:
            width = max(cells) + 1
            out.append([cells.get(i, "") for i in range(width)])
        if len(out) >= max_rows:
            break
    return out


def excel_date(raw: str) -> date | None:
    """An Excel serial day number, or an ISO / d/m/y date string."""
    try:
        serial = float(raw)
        if 20000 < serial < 80000:
            return date(1899, 12, 30) + timedelta(days=int(serial))
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%b %Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def find_2y_column(rows: list[list[str]]) -> tuple[int, str] | None:
    """The column whose header text names a 2-year government bond."""
    for row in rows[:15]:
        for i, cell in enumerate(row):
            text = cell.lower()
            if re.search(r"\b2[\s-]*(year|yr)", text) and "gov" in text:
                return i, cell
    return None


def series(rows: list[list[str]], col: int) -> list[tuple[date, float]]:
    out = []
    for row in rows:
        if len(row) <= col or not row:
            continue
        d = excel_date(row[0])
        if d is None:
            continue
        try:
            out.append((d, float(row[col])))
        except ValueError:
            continue
    return sorted(out)


def cftc_weeks(text: str, codes: dict[str, str]) -> dict[str, list[tuple[date, float]]]:
    """Weekly leveraged-fund net share of open interest per currency
    from a CFTC TFF yearly file (which, unlike the weekly one, has a
    header row — skipped because its fields are not numbers)."""
    by_code = {v: k for k, v in codes.items()}
    out: dict[str, list[tuple[date, float]]] = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 17:
            continue
        code = row[3].strip()
        if code not in by_code:
            continue
        try:
            when = date.fromisoformat(row[2].strip())
            oi = int(row[7].replace(",", "").strip())
            net = int(row[14].replace(",", "").strip()) - int(row[15].replace(",", "").strip())
        except ValueError:
            continue
        if oi > 0:
            out.setdefault(by_code[code], []).append((when, net / oi))
    for v in out.values():
        v.sort()
    return out


# --------------------------------------------------------------------------
# Fetch and report
# --------------------------------------------------------------------------

def report(now: datetime) -> None:
    from ..core.config import COT_CONTRACT_CODES
    from ..ingest import news

    print("=" * 78)
    print(f"ACCURACY PROBE — {now:%Y-%m-%d %H:%M} UTC  (from this runner)")
    print("=" * 78)

    print("\n1. NZD 2-YEAR YIELD — RBNZ table B2")
    urls = list(RBNZ_CANDIDATES)
    for page in RBNZ_PAGES:
        status, body = news._get(page)
        links = []
        if status == 200:
            html = body.decode("utf-8", "replace")
            links = [u for u in re.findall(r"""href\s*=\s*["']([^"']+\.xlsx[^"']*)["']""", html, re.I)]
            links = [u if u.startswith("http") else "https://www.rbnz.govt.nz" + u for u in links]
        print(f"   page status {status}: {len(links)} .xlsx links  {page}")
        for u in links:
            if "b2" in u.lower() and u not in urls:
                urls.append(u)
    found = False
    for url in urls[:8]:
        status, body = news._get(url)
        print(f"   status {status}  {len(body):,} bytes  {url}")
        if status != 200 or not body.startswith(b"PK"):
            if status == 200:
                print(f"      not an Excel file — starts {body[:60]!r}")
            continue
        try:
            rows = xlsx_rows(body)
        except Exception as exc:                            # noqa: BLE001
            print(f"      could not read: {type(exc).__name__}: {exc}")
            continue
        print(f"      {len(rows)} rows; first header rows:")
        for r in rows[:6]:
            print("        " + " | ".join(c[:28] for c in r[:8]))
        col = find_2y_column(rows)
        if col is None:
            print("      no column names a 2-year government bond")
            continue
        s = series(rows, col[0])
        print(f"      2-year column {col[0]}: {col[1][:70]!r}")
        if s:
            print(f"      {len(s)} days, {s[0][0]} .. {s[-1][0]}; last 5:"
                  f" {', '.join(f'{d} {v}' for d, v in s[-5:])}")
            found = True
            break
        print("      the column has no dated numbers")
    print(f"   NZD VERDICT: {'PASS' if found else 'FAIL'}")

    print("\n2. POSITIONING HISTORY — CFTC yearly files")
    codes = {c.value: code for c, code in COT_CONTRACT_CODES.items()}
    merged: dict[str, list[tuple[date, float]]] = {}
    for year in (now.year - 1, now.year):
        url = CFTC_YEAR.format(year)
        status, body = news._get(url)
        print(f"   {year}: status {status}  {len(body):,} bytes  {url}")
        if status != 200 or not body.startswith(b"PK"):
            continue
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            names = z.namelist()
            print(f"      files: {names}")
            text = z.read(names[0]).decode("latin-1")
        weeks = cftc_weeks(text, codes)
        for ccy, pts in sorted(weeks.items()):
            merged.setdefault(ccy, []).extend(pts)
            print(f"      {ccy}: {len(pts)} weeks, {pts[0][0]} .. {pts[-1][0]}")
    cutoff = now.date() - timedelta(days=365)
    ok = True
    for ccy in sorted(codes):
        pts = sorted(set(merged.get(ccy, [])))
        year = [p for p in pts if p[0] >= cutoff]
        last = pts[-1] if pts else None
        rank = ""
        if year and last:
            below = sum(1 for _, s in year if s < last[1])
            rank = f"  latest {last[1]:+.1%} -> {below / len(year):.0%} percentile of the year"
        print(f"   {ccy}: {len(year)} weeks in the last 52{rank}")
        ok = ok and len(year) >= 52
    print(f"   POSITIONING VERDICT: {'PASS' if ok else 'PARTIAL' if merged else 'FAIL'}")
    print("=" * 78)


def main() -> int:
    try:
        report(datetime.now(UTC))
    except Exception as exc:                                # noqa: BLE001
        print(f"PROBE CRASHED: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
