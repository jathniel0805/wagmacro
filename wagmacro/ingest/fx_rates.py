"""ECB euro reference rates for the ten currencies the board links.

Source: https://data-api.ecb.europa.eu — the EXR dataset, daily, one
rate per currency per business day (published about 16:00 CET). The ECB
allows reuse of its statistics free of charge with the source cited, so
this feed is fine for a paid site; the page credits "Source: ECB".

The yuan is the ONSHORE rate (CNY). The board shows it as CNH, the
offshore yuan traders quote; the two track each other closely and the
ECB publishes only CNY. The label says so wherever the number appears.

DISPLAY ONLY. Nothing read here reaches a score.

Verified from GitHub's runners on 15 Dec 2026 (probe/markets.py):
status 200, 92 days for each of the nine currencies, newest 14 Dec.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from ..core.types import RawPayload, SourceStamp
from . import transport

#: Board code -> ECB code. EUR is the ECB's base and has no series.
ECB_CODE = {"USD": "USD", "GBP": "GBP", "JPY": "JPY", "AUD": "AUD",
            "NZD": "NZD", "CAD": "CAD", "CHF": "CHF", "CNH": "CNY",
            "SGD": "SGD"}

#: Enough calendar days for 60 trading days plus holidays.
HISTORY_DAYS = 130

Series = dict[str, list[tuple[date, float]]]     # ECB code -> (day, per 1 EUR)


def url(today: date, days: int = HISTORY_DAYS) -> str:
    start = (today - timedelta(days=days)).isoformat()
    codes = "+".join(ECB_CODE[c] for c in ECB_CODE)
    return ("https://data-api.ecb.europa.eu/service/data/EXR/D."
            f"{codes}.EUR.SP00.A?startPeriod={start}&format=csvdata")


def parse(text: str) -> Series:
    """{ECB code: [(day, units per 1 EUR), ...]} oldest first.

    Columns are found by NAME: the response has ~30 of them and a
    free-text title with commas, so counting fields would be fragile.
    """
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
        i_c, i_d, i_v = (header.index("CURRENCY"), header.index("TIME_PERIOD"),
                         header.index("OBS_VALUE"))
    except (StopIteration, ValueError):
        return {}
    out: Series = {}
    for row in reader:
        if len(row) <= max(i_c, i_d, i_v):
            continue
        try:
            day = date.fromisoformat(row[i_d].strip())
            value = float(row[i_v])
        except ValueError:
            continue
        if value <= 0:
            continue
        out.setdefault(row[i_c].strip(), []).append((day, value))
    for s in out.values():
        s.sort()
    return out


def fetch(now: datetime) -> tuple[Series, SourceStamp]:
    """Never raises. An empty dict means the links are unavailable."""
    target = url(now.date())
    raw: RawPayload = transport.fetch("fx_rates", target)
    series = parse(raw.body) if raw.body else {}
    stamp = raw.stamp
    missing = [c for c, e in ECB_CODE.items() if e not in series]
    newest = max((s[-1][0] for s in series.values() if s), default=None)
    if series:
        detail = (f"{len(series)} currencies, newest {newest}"
                  + (f"; missing {', '.join(missing)}" if missing else ""))
        if stamp.detail:
            detail = f"{stamp.detail}; {detail}"
    else:
        detail = stamp.detail or "fetched but no rates parsed"
    return series, SourceStamp(
        name="fx_rates", url=target, retrieved_at=stamp.retrieved_at,
        data_dated=newest, transport=stamp.transport,
        ok=bool(series) and not missing, detail=detail)
