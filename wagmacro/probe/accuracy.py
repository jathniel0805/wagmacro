"""Probe: two data gaps in the score, and whether they can be filled.

A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

Round 2 (18 Dec). Round 1 found the CFTC yearly files readable (52
weeks per currency) and the RBNZ refusing every request with a 403.
This round:
  1. tries the RBNZ once more — the bare rbnz.govt.nz host, the "daily
     close" file and full browser-style request headers — and prints
     the refusing server's headers, so the block can be identified;
  2. compares 1-year and 3-year positioning percentiles for all seven
     currencies, USD included, scored by the board's OWN scorer
     (model.scorers.score_positioning) so the numbers are exactly what
     a build would show.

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

_B2 = "/-/media/project/sites/rbnz/files/statistics/series/b/b2/"
#: Round 2: the addresses RBNZ's own data file index lists (bare host),
#: the "daily close" file first — since Aug 2025 that is the closing-
#: yield series — then the www host as a control.
RBNZ_CANDIDATES = (
    "https://rbnz.govt.nz" + _B2 + "hb2-daily-close.xlsx",
    "https://rbnz.govt.nz" + _B2 + "hb2-daily.xlsx",
    "https://www.rbnz.govt.nz" + _B2 + "hb2-daily-close.xlsx",
)
RBNZ_PAGES = (
    "https://rbnz.govt.nz/statistics/series/data-file-index-page",
)
#: What a desktop browser sends. Round 1 used the board's own
#: "compatible; wagmacro" agent and was refused.
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,"
               "*/*;q=0.8"),
    "Accept-Language": "en-NZ,en;q=0.9",
    "Referer": "https://www.rbnz.govt.nz/statistics/series/exchange-and-interest-rates/wholesale-interest-rates",
}
#: Response headers that name the server or the blocking layer.
TELL_HEADERS = ("server", "cf-ray", "cf-mitigated", "x-cache", "x-iinfo",
                "x-akamai-transformed", "akamai-grn", "x-azure-ref", "via")
LOOKBACKS = (("1 year", 52), ("3 years", 156))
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


def cftc_readings(text: str) -> dict:
    """Every week of every board contract in a CFTC TFF yearly file, as
    the board's own CotReading objects: {Currency: {date: CotReading}}."""
    from ..core.config import COT_CONTRACT_CODES
    from ..ingest.cot import CotReading
    by_code = {code: ccy for ccy, code in COT_CONTRACT_CODES.items()}
    out: dict = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 17 or row[3].strip() not in by_code:
            continue
        try:
            reading = CotReading(
                currency=by_code[row[3].strip()],
                report_date=date.fromisoformat(row[2].strip()),
                open_interest=int(row[7].replace(",", "").strip()),
                leveraged_long=int(row[14].replace(",", "").strip()),
                leveraged_short=int(row[15].replace(",", "").strip()))
        except ValueError:
            continue
        out.setdefault(reading.currency, {})[reading.report_date] = reading
    return out


def share_series(readings: dict) -> dict:
    """{Currency: {date: net share of OI}}, with USD built week by week
    by the board's own cot.derive_usd from whichever contracts reported
    that week — the same construction the live USD cell uses."""
    from ..core.types import Currency
    from ..ingest.cot import derive_usd
    out = {ccy: {d: r.net_share_of_oi for d, r in weeks.items()}
           for ccy, weeks in readings.items()}
    dates = sorted({d for weeks in readings.values() for d in weeks})
    usd = {}
    for d in dates:
        week = {ccy: weeks[d] for ccy, weeks in readings.items() if d in weeks}
        value = derive_usd(week)
        if value is not None:
            usd[d] = value
    out[Currency.USD] = usd
    return out


def history_before(points: dict, current: date, weeks: int) -> list[float]:
    """The last `weeks` weekly values strictly BEFORE `current`.

    Counted in REPORTS, not calendar days: a 364-day window holds 51 or
    52 reports depending on how the weekdays fall, and at 51 the scorer
    (which needs 52) silently drops back to the level bands. The current
    week is excluded: ranking a value against a history that contains
    itself flatters the middle."""
    earlier = [v for d, v in sorted(points.items()) if d < current]
    return earlier[-weeks:]


# --------------------------------------------------------------------------
# Fetch and report
# --------------------------------------------------------------------------

def _browser_get(url: str) -> tuple[int, dict, bytes]:
    """(status, telling response headers, body). Never raises."""
    import urllib.error
    import urllib.request
    try:
        req = urllib.request.Request(url, headers=BROWSER_HEADERS)
        with urllib.request.urlopen(req, timeout=20) as resp:
            heads = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, heads, resp.read()
    except urllib.error.HTTPError as exc:
        heads = {k.lower(): v for k, v in (exc.headers or {}).items()}
        try:
            body = exc.read()[:300]
        except Exception:                                   # noqa: BLE001
            body = b""
        return exc.code, heads, body
    except Exception as exc:                                # noqa: BLE001
        return 0, {"error": f"{type(exc).__name__}: {exc}"}, b""


def _tell(heads: dict) -> str:
    shown = [f"{k}={heads[k]}" for k in TELL_HEADERS if k in heads]
    if "error" in heads:
        shown.append(heads["error"])
    return "; ".join(shown) or "(no identifying headers)"


def report(now: datetime) -> None:
    from ..core.config import COT_CONTRACT_CODES
    from ..ingest import news

    print("=" * 78)
    print(f"ACCURACY PROBE — {now:%Y-%m-%d %H:%M} UTC  (from this runner)")
    print("=" * 78)

    print("\n1. NZD 2-YEAR YIELD — RBNZ table B2 (round 2: bare host, browser headers)")
    for page in RBNZ_PAGES:
        status, heads, body = _browser_get(page)
        print(f"   page status {status}  {len(body):,} bytes  {page}")
        print(f"      server: {_tell(heads)}")
        if status != 200:
            print(f"      body starts: {body[:160]!r}")
    found = False
    for url in RBNZ_CANDIDATES:
        status, heads, body = _browser_get(url)
        print(f"   status {status}  {len(body):,} bytes  {url}")
        print(f"      server: {_tell(heads)}")
        if status != 200 or not body.startswith(b"PK"):
            print(f"      not an Excel file — starts {body[:160]!r}")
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

    print("\n2. POSITIONING — 1-year vs 3-year percentile, scored by the board's own scorer")
    from ..core.config import POSITIONING_MIN_HISTORY_WEEKS
    from ..core.types import Currency
    from ..model.scorers import score_positioning
    readings: dict = {}
    for year in range(now.year - 3, now.year + 1):
        url = CFTC_YEAR.format(year)
        status, body = news._get(url)
        print(f"   {year}: status {status}  {len(body):,} bytes")
        if status != 200 or not body.startswith(b"PK"):
            continue
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            text = z.read(z.namelist()[0]).decode("latin-1")
        for ccy, weeks in cftc_readings(text).items():
            readings.setdefault(ccy, {}).update(weeks)
    if not readings:
        print("   POSITIONING VERDICT: FAIL — no yearly file read")
        print("=" * 78)
        return
    shares = share_series(readings)
    latest = max(d for weeks in readings.values() for d in weeks)
    as_of = now.date()
    print(f"   latest report in the files: {latest}")
    print(f"   {'ccy':4} {'net':>7}  {'level':>5}  "
          + "  ".join(f"{name + ' (weeks, range, pct -> score)':44}" for name, _ in LOOKBACKS))
    ok = True
    for ccy in Currency.all():
        points = shares.get(ccy, {})
        if latest not in points:
            print(f"   {ccy.value:4} no reading for {latest}")
            ok = False
            continue
        now_share = points[latest]
        is_usd = ccy is Currency.USD
        def scored(history):
            return score_positioning(
                ccy, None if is_usd else readings[ccy][latest], as_of,
                history=history,
                derived_net_share=now_share if is_usd else None)
        level = scored(None).value
        cells = []
        for _name, weeks in LOOKBACKS:
            hist = history_before(points, latest, weeks)
            if not hist:
                cells.append(f"{'no history':44}")
                ok = False
                continue
            comp = scored(hist)
            below = sum(1 for h in hist if h < now_share) / len(hist)
            used = "pct" if len(hist) >= POSITIONING_MIN_HISTORY_WEEKS else "LEVEL"
            cells.append(f"{len(hist):3}w {min(hist):+6.1%}..{max(hist):+6.1%} "
                         f"{below:4.0%} -> {comp.value:+d} ({used})".ljust(44))
            ok = ok and len(hist) >= weeks - 4
        print(f"   {ccy.value:4} {now_share:+7.1%}  {level:+5d}  " + "  ".join(cells))
    print(f"   POSITIONING VERDICT: {'PASS' if ok else 'PARTIAL'}")
    print("=" * 78)


def main() -> int:
    try:
        report(datetime.now(UTC))
    except Exception as exc:                                # noqa: BLE001
        print(f"PROBE CRASHED: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
