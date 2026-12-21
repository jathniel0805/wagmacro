"""CFTC positioning HISTORY — what lets positioning be scored by percentile.

The weekly file (cot.py) holds one week. A percentile needs the weeks
before it, so this module reads the CFTC's yearly Traders in Financial
Futures files — the same columns as the weekly file, one zip per year:

    https://www.cftc.gov/files/dea/history/fut_fin_txt_{year}.zip

Four years are read (this year and the three before), which always
covers the 156 reports a 3-year percentile needs.

How the board gets it, in order:

  1. The MORNING build (the one that archives the board) downloads the
     four files and keeps the result; the cli saves it beside the board
     as history/positioning-history.json.
  2. The hourly REFRESH reads that saved file and downloads nothing.
  3. If the saved file is missing or unreadable, any run downloads.
  4. If all of that fails, the scorer falls back to the level bands and
     says so in its reason — the same behaviour as before this module.

The series are net leveraged-fund position as a share of open interest,
exactly as cot.CotReading.net_share_of_oi computes it, and USD is built
week by week with cot.derive_usd — the same construction as the live
USD cell. Verified against the CFTC files by probe/accuracy.py (18 and
21 Dec 2026).
"""

from __future__ import annotations

import csv
import io
import json
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from ..core.config import COT_CONTRACT_CODES, POSITIONING_LOOKBACK_WEEKS
from ..core.types import Currency, SourceStamp
from . import cot as cot_mod
from .transport import TIMEOUT_SECONDS, USER_AGENT

YEAR_URL = "https://www.cftc.gov/files/dea/history/fut_fin_txt_{year}.zip"
#: This year and the three before: 156 reports always fit inside.
YEARS_BACK = 3
FILE_NAME = "positioning-history.json"

#: {Currency: {report date: net share of open interest}}
Series = dict[Currency, dict[date, float]]


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def parse_year(text: str) -> dict[Currency, dict[date, cot_mod.CotReading]]:
    """Every week of every board contract in one yearly file.

    Same positional columns as the weekly file (see cot.py). The yearly
    file has a header row; it fails the date parse and is skipped, as is
    any row for a contract the board does not track.
    """
    wanted = {code: ccy for ccy, code in COT_CONTRACT_CODES.items()}
    out: dict[Currency, dict[date, cot_mod.CotReading]] = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < cot_mod.MIN_COLUMNS:
            continue
        ccy = wanted.get(row[cot_mod.COL_CONTRACT_CODE].strip())
        if ccy is None:
            continue
        try:
            reading = cot_mod.CotReading(
                currency=ccy,
                report_date=date.fromisoformat(
                    row[cot_mod.COL_REPORT_DATE_ISO].strip()),
                open_interest=cot_mod._to_int(row[cot_mod.COL_OPEN_INTEREST]),
                leveraged_long=cot_mod._to_int(row[cot_mod.COL_LEVERAGED_LONG]),
                leveraged_short=cot_mod._to_int(row[cot_mod.COL_LEVERAGED_SHORT]),
            )
        except ValueError:
            continue
        if reading.open_interest <= 0:
            continue
        out.setdefault(ccy, {})[reading.report_date] = reading
    return out


def to_series(readings: dict[Currency, dict[date, cot_mod.CotReading]]) -> Series:
    """Net shares per currency, plus USD derived week by week."""
    out: Series = {ccy: {d: round(r.net_share_of_oi, 6) for d, r in weeks.items()}
                   for ccy, weeks in readings.items()}
    usd: dict[date, float] = {}
    for d in sorted({d for weeks in readings.values() for d in weeks}):
        week = {ccy: weeks[d] for ccy, weeks in readings.items() if d in weeks}
        value = cot_mod.derive_usd(week)
        if value is not None:
            usd[d] = round(value, 6)
    if usd:
        out[Currency.USD] = usd
    return out


#: A history whose newest report is older than this, measured back from
#: the report being scored, is stale (a saved file nobody refreshed, or
#: a download missing this year) and is not used.
MAX_GAP_DAYS = 28


def before(points: dict[date, float] | None, current: date,
           weeks: int = POSITIONING_LOOKBACK_WEEKS) -> list[float]:
    """The last `weeks` reports strictly BEFORE `current`.

    Counted in reports, not days: the CFTC does not always date reports
    on a Tuesday (14 and 16 Dec 2026 were a Monday and a Wednesday), and
    a calendar window would hold a varying number of them. The current
    week is excluded — a value ranked against a history that contains
    itself is pulled toward the middle. Empty when the history stops
    more than MAX_GAP_DAYS short of `current`.
    """
    if not points:
        return []
    earlier = [(d, v) for d, v in sorted(points.items()) if d < current]
    if not earlier or (current - earlier[-1][0]).days > MAX_GAP_DAYS:
        return []
    return [v for _, v in earlier[-weeks:]]


def latest_report(series: Series) -> date | None:
    dates = [d for points in series.values() for d in points]
    return max(dates) if dates else None


def dumps(series: Series, built: datetime) -> str:
    return json.dumps({
        "built": built.isoformat(timespec="seconds"),
        "source": YEAR_URL.format(year="{year}"),
        "measure": "leveraged funds net / open interest; USD derived",
        "series": {ccy.value: {d.isoformat(): v for d, v in sorted(points.items())}
                   for ccy, points in sorted(series.items(), key=lambda kv: kv[0].value)},
    }, indent=1)


def loads(text: str) -> Series:
    """The saved file back into a Series. Unknown currencies and
    malformed entries are skipped, never fatal."""
    raw = json.loads(text)
    out: Series = {}
    for code, points in (raw.get("series") or {}).items():
        try:
            ccy = Currency(code)
        except ValueError:
            continue
        clean: dict[date, float] = {}
        for d, v in (points or {}).items():
            try:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    clean[date.fromisoformat(d)] = float(v)
            except ValueError:
                continue
        if clean:
            out[ccy] = clean
    return out


# --------------------------------------------------------------------------
# I/O
# --------------------------------------------------------------------------

def _get_zip_text(url: str) -> str:
    """The first file inside the zip at `url`. Raises on any failure."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS * 2) as resp:
        body = resp.read()
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        return z.read(z.namelist()[0]).decode("latin-1")


def download(now: datetime, fetch=None) -> tuple[Series, list[str]]:
    """Read the four yearly files. Returns (series, failures)."""
    fetch = fetch or _get_zip_text
    readings: dict[Currency, dict[date, cot_mod.CotReading]] = {}
    failed: list[str] = []
    for year in range(now.year - YEARS_BACK, now.year + 1):
        try:
            text = fetch(YEAR_URL.format(year=year))
        except (urllib.error.URLError, OSError, ValueError,
                zipfile.BadZipFile, IndexError, TimeoutError) as exc:
            failed.append(f"{year} ({type(exc).__name__})")
            continue
        for ccy, weeks in parse_year(text).items():
            readings.setdefault(ccy, {}).update(weeks)
    return to_series(readings), failed


def obtain(path: Path | None, now: datetime, *, refresh: bool,
           fetch=None) -> tuple[Series, SourceStamp, Series | None]:
    """The history to score with.

    Returns (series, stamp, to_save). `to_save` is the freshly downloaded
    series when every yearly file arrived — the cli writes it beside the
    board, and only on a run that archives the board — otherwise None.
    Never raises: no history only means the level bands.
    """
    saved: Series = {}
    if path is not None and path.exists():
        try:
            saved = loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}

    def stamp(ok: bool, transport: str, detail: str, series: Series) -> SourceStamp:
        return SourceStamp(
            name="positioning_history", url=YEAR_URL.format(year=now.year),
            retrieved_at=now if transport == "http" else None,
            data_dated=latest_report(series), transport=transport, ok=ok,
            detail=detail)

    if saved and not refresh:
        return (saved, stamp(True, "cache",
                             f"saved history to {latest_report(saved)}", saved),
                None)

    fresh, failed = download(now, fetch)
    if fresh and not failed:
        return (fresh, stamp(True, "http",
                             f"{YEARS_BACK + 1} yearly files to "
                             f"{latest_report(fresh)}", fresh),
                fresh)
    # Partial or no download: the saved file, topped up with whatever
    # did arrive (a newer download always wins for the same week).
    merged: Series = {ccy: dict(points) for ccy, points in saved.items()}
    for ccy, points in fresh.items():
        merged.setdefault(ccy, {}).update(points)
    why = "failed: " + ", ".join(failed) if failed else "no rows read"
    if merged:
        return (merged, stamp(True, "cache" if saved else "http",
                              f"download {why}; using what was available "
                              f"to {latest_report(merged)}", merged), None)
    return ({}, stamp(False, "unavailable",
                      f"download {why}; positioning uses level bands", {}),
            None)
