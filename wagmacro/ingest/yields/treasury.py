"""USD — US Treasury daily par yield curve, 2-year.

WHERE THE DATA LIVES (changed 1 Dec 2026)

Treasury retired its query-style XML feed (`pages/xml?data=…`) and the
matching CSV download around 1 Dec 2026; both answer 404 for every
client. The same OData Atom data now sits in one static file per year:

    …/daily-treasury-rate-archives/par-yield-curve-rates-<year>.xml

Confirmed from GitHub's runners on 2 Dec 2026 (wagmacro/probe/
treasury.py): the 2026 file held 229 days up to the previous US close,
and `parse_xml` read the 2-year from it unchanged. The 2025 file ends
on 31 Dec 2025, so last year's file is final and this year's is updated
daily. No separate current-month file is needed.

EARLY JANUARY

The rate-change measure needs RATES_CHANGE_LOOKBACK_DAYS observations
before the latest. In the first weeks of a year this year's file is
shorter than that — and on 1–2 January it may not exist yet. So when
this year's file is short or missing, last year's is read too and the
two are joined. A newest day more than STALE_DAYS old is refused, so a
failure of this year's file mid-year can never pass off last December
as current. (The old year-only query had the same blind spot: USD's
rate trend went blank for about four weeks every January.)

The parser matches XML fields on their LOCAL name rather than assuming
a namespace URI that Treasury could change. If the 2-year field is ever
missing, `parse_xml` records the field names it did find, and the
failure detail reports them instead of silently scoring zero.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from xml.etree import ElementTree

from ...core.config import RATES_CHANGE_LOOKBACK_DAYS
from ...core.types import Currency
from .base import ProviderResult, Series

ARCHIVE = ("https://home.treasury.gov/resource-center/data-chart-center/"
           "interest-rates/daily-treasury-rate-archives/"
           "par-yield-curve-rates-{year}.xml")

#: Observations needed for the rate-change measure: the latest plus
#: one a lookback window earlier.
NEEDED = RATES_CHANGE_LOOKBACK_DAYS + 1

#: Newest day older than this is refused rather than scored. It matters
#: when this year's file fails mid-year: last year's file would then
#: hand over December's yields as if they were current. The longest
#: normal gap is about four days (a holiday next to a weekend).
STALE_DAYS = 10

# RETIRED 1 Dec 2026 — both answer 404 for every client. Kept only so
# the Treasury probe can keep checking that they are still gone.
_XML = ("https://home.treasury.gov/resource-center/data-chart-center/"
        "interest-rates/pages/xml?data=daily_treasury_yield_curve"
        "&field_tdr_date_value={year}")

_CSV = ("https://home.treasury.gov/resource-center/data-chart-center/"
        "interest-rates/daily-treasury-rates.csv/{year}/all"
        "?type=daily_treasury_yield_curve&field_tdr_date_value={year}"
        "&page&_format=csv")

DATE_FIELD = "NEW_DATE"
TENOR_FIELD = "BC_2YEAR"

#: What the CSV calls the same column.
CSV_DATE = "Date"
CSV_TENOR = "2 Yr"

#: Set by parse_xml when the tenor field is absent, so the failure says
#: what the feed DOES contain rather than just "nothing parsed".
last_seen_fields: tuple[str, ...] = ()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_xml(text: str) -> Series:
    global last_seen_fields
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return ()

    seen: set[str] = set()
    out: list[tuple[date, float]] = []

    for props in root.iter():
        if _local(props.tag) != "properties":
            continue
        when: date | None = None
        value: float | None = None
        for field in props:
            name = _local(field.tag)
            seen.add(name)
            raw = (field.text or "").strip()
            if not raw:
                continue
            if name == DATE_FIELD:
                try:
                    when = datetime.fromisoformat(raw.replace("Z", "")).date()
                except ValueError:
                    when = None
            elif name == TENOR_FIELD:
                try:
                    value = float(raw)
                except ValueError:
                    value = None
        if when is not None and value is not None:
            out.append((when, value))

    last_seen_fields = tuple(sorted(seen))
    out.sort()
    return tuple(out)


def parse_csv(text: str) -> Series:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return ()

    def find(target: str) -> str | None:
        flat = re.sub(r"\s+", "", target).lower()
        for name in reader.fieldnames or ():
            if re.sub(r"\s+", "", name).lower() == flat:
                return name
        return None

    date_col, tenor_col = find(CSV_DATE), find(CSV_TENOR)
    if not date_col or not tenor_col:
        return ()

    out: list[tuple[date, float]] = []
    for row in reader:
        raw_date = (row.get(date_col) or "").strip()
        raw_value = (row.get(tenor_col) or "").strip()
        if not raw_date or not raw_value:
            continue
        when = None
        for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
            try:
                when = datetime.strptime(raw_date, fmt).date()
                break
            except ValueError:
                continue
        if when is None:
            continue
        try:
            out.append((when, float(raw_value)))
        except ValueError:
            continue
    out.sort()
    return tuple(out)


def _year(get, year: int) -> tuple[Series, str]:
    """One year file: (series, note). The note says what went wrong."""
    status, body = get(ARCHIVE.format(year=year))
    if status != 200:
        return (), f"{year} file: HTTP {status}"
    series = parse_xml(body.decode("utf-8", errors="replace"))
    if not series:
        return (), (f"{year} file: 200 but no '{TENOR_FIELD}' field; fields "
                    "present: " + (", ".join(last_seen_fields[:18]) or "none"))
    return series, ""


def fetch(get, today: date | None = None) -> ProviderResult:
    today = today or date.today()
    year = today.year

    series, note = _year(get, year)
    notes = [note] if note else []
    if len(series) < NEEDED:
        older, note = _year(get, year - 1)
        if note:
            notes.append(note)
        joined = dict(older)
        joined.update(series)               # this year's value wins a shared date
        series = tuple(sorted(joined.items()))

    if not series:
        return ProviderResult(Currency.USD, ARCHIVE.format(year=year),
                              detail="; ".join(notes))

    age = (today - series[-1][0]).days
    if age > STALE_DAYS:
        notes.append(f"newest day {series[-1][0]} is {age} days old — "
                     "refused as stale")
        return ProviderResult(Currency.USD, ARCHIVE.format(year=year),
                              detail="; ".join(notes))

    first, last = series[0][0].year, series[-1][0].year
    span = f"{first}-{last} files" if first != last else f"{last} file"
    return ProviderResult(
        Currency.USD, ARCHIVE.format(year=last), series=series, ok=True,
        detail=f"{len(series)} obs from {span}, latest {series[-1][0]}"
               + (f" ({'; '.join(notes)})" if notes else ""))
