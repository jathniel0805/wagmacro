"""Actual results for released events — display only, never scored.

WHERE THEY COME FROM, AND WHY THEY ARE MARKED "UNOFFICIAL"

ForexFactory's feed carries forecast and previous but never the actual.
biquote.io carries actuals, and was tested from GitHub's runners on 1–2
Dec 2026 (wagmacro/probe/actuals.py). Of six actuals checked by hand
against the official publishers, five were exact and one was wrong —
eurozone headline CPI shown as 3.8% against Eurostat's 3.7%, still
uncorrected a day later. A few German and Japanese releases were also
still empty a day after release.

That record decides how the numbers are used:

  * DISPLAY ONLY. They are attached to a COPY of the displayed events.
    The calendar score reads ForexFactory's own events, built before
    this module runs, and never sees them.
  * MARKED. Every actual from here carries `actual_unofficial`, shown
    on the card as an asterisk.
  * BEAT / MISS ONLY WHEN CLEAR. See explain/surprise.py: a small
    difference reads "in line", so an error of a tenth cannot flip the
    verdict.
  * SCALE-CHECKED. An actual on a different scale from the forecast
    (7.739 against 7,739) is dropped, not shown.

Matching is by COUNTRY and release minute, then name. Currency alone is
not enough: the eurozone and Italy publish CPI in the same minute.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from ..core.types import Currency, SourceStamp
from .calendar import EventReading

BASE = "https://biquote.io/api/calendar"
COUNTRIES = "US,EU,DE,FR,IT,ES,GB,JP,AU,CA,NZ"
_UA = {"User-Agent": "Mozilla/5.0 (compatible; wagmacro/1.2)",
       "Accept": "application/json"}
_TIMEOUT = 20

#: Two releases further apart than this are not the same release.
MATCH_WINDOW = timedelta(minutes=2)
#: An actual more than this many times the forecast (or less than its
#: reciprocal) is on a different scale and is dropped.
SCALE_RATIO = 20.0

HOME = {Currency.USD: "US", Currency.EUR: "EU", Currency.GBP: "GB",
        Currency.JPY: "JP", Currency.AUD: "AU", Currency.CAD: "CA",
        Currency.NZD: "NZ"}
#: ForexFactory names a national euro-area release by its country.
EU_MEMBER = {"german": "DE", "french": "FR", "italian": "IT", "spanish": "ES"}


# --------------------------------------------------------------------------
# Pure helpers — shared with the probe and tested in tests/test_probe.py
# --------------------------------------------------------------------------

def parse_time(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


_UNIT = [(r"3m/y", " 3my "), (r"m/m", " mom "), (r"y/y", " yoy "),
         (r"q/q", " qoq ")]
_STOP = {"the", "of", "and", "s", "a", "index", "rate", "change"}


def tokens(name: str) -> set[str]:
    low = name.lower()
    for pat, rep in _UNIT:
        low = low.replace(pat, rep)
    low = (low.replace("month-over-month", " mom ")
              .replace("year-over-year", " yoy ")
              .replace("quarter-over-quarter", " qoq ")
              .replace("non-farm", "nonfarm"))
    return {t for t in re.split(r"[^a-z0-9]+", low) if t and t not in _STOP}


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def ff_country(e: EventReading) -> str:
    """The country a ForexFactory event belongs to, biquote-style."""
    if e.currency is Currency.EUR:
        first = e.title.split(" ", 1)[0].lower()
        return EU_MEMBER.get(first, "EU")
    return HOME[e.currency]


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def match(ff_events: list[EventReading],
          bq_events: list[dict]) -> list[tuple[EventReading, dict | None, int, float]]:
    """Pair each FF event with the biquote event of the same country and
    minute; among several, the closest name. A biquote event is used once.

    Returns (ff event, biquote event or None, candidates in that minute,
    name score). An event without a countryCode falls back to currency.
    """
    pool: list[tuple[datetime, dict]] = []
    for e in bq_events:
        when = parse_time(e.get("time"))
        if when is not None:
            pool.append((when, e))
    used: set[int] = set()
    out = []
    for f in sorted(ff_events, key=lambda x: _aware(x.when)):
        fw = _aware(f.when)
        want = ff_country(f)

        def same_place(e: dict) -> bool:
            cc = str(e.get("countryCode") or "").upper()
            if cc:
                return cc == want
            return str(e.get("currency", "")).upper() == f.currency.value

        near = [(i, e) for i, (w, e) in enumerate(pool)
                if i not in used and same_place(e)
                and abs(w - fw) <= MATCH_WINDOW]
        if not near:
            out.append((f, None, 0, 0.0))
            continue
        scored = sorted(((similarity(f.title, str(e.get("name", ""))), i, e)
                         for i, e in near), key=lambda t: -t[0])
        best_score, best_i, best = scored[0]
        used.add(best_i)
        out.append((f, best, len(near), best_score))
    return out


def _number(raw: object) -> float | None:
    if isinstance(raw, bool) or raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def plausible(actual: float, reference: float | None) -> bool:
    """False when the actual is clearly on another scale from the feed's
    own forecast (or previous, when there is no forecast)."""
    if reference is None or reference == 0 or actual == 0:
        return True
    ratio = abs(actual) / abs(reference)
    return 1.0 / SCALE_RATIO <= ratio <= SCALE_RATIO


_SUFFIX = re.compile(r"([%KMBT])\s*$", re.IGNORECASE)
_DECIMALS = re.compile(r"\.(\d+)")


def style(template: str) -> tuple[int, str]:
    """(decimals, unit suffix) of a figure as the feed writes it."""
    tmpl = template or ""
    suffix_m = _SUFFIX.search(tmpl)
    dec_m = _DECIMALS.search(tmpl)
    return (len(dec_m.group(1)) if dec_m else 0,
            suffix_m.group(1).upper() if suffix_m else "")


def format_like(value: float, template: str) -> str:
    """The actual written the way the feed writes its forecast: same
    decimals, same unit suffix ("0.3%", "150K", "7.74M")."""
    if not template:
        return f"{value:g}"
    decimals, suffix = style(template)
    return f"{value:.{decimals}f}{suffix}"


def attach(ff_events: list[EventReading], bq_events: list[dict]) -> tuple[list[EventReading], int]:
    """A NEW list: matched, released events carry biquote's actual.

    The originals are never modified, so a score already built from them
    cannot change. Returns (new list, number of actuals attached).
    """
    pairs = {id(f): bq for f, bq, _n, _s in match(ff_events, bq_events)}
    out: list[EventReading] = []
    added = 0
    for e in ff_events:
        bq = pairs.get(id(e))
        value = _number(bq.get("actual")) if bq else None
        if value is None or e.actual is not None:
            out.append(e)
            continue
        reference = e.forecast if e.forecast is not None else e.previous
        if not plausible(value, reference):
            out.append(e)                       # wrong scale: show nothing
            continue
        template = e.forecast_text or e.previous_text
        out.append(replace(e, actual=value,
                           actual_text=format_like(value, template),
                           actual_unofficial=True))
        added += 1
    return out, added


# --------------------------------------------------------------------------
# Fetch
# --------------------------------------------------------------------------

def _get(url: str) -> list[dict] | None:
    try:
        req = urllib.request.Request(url, headers=_UA)
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    if isinstance(data, dict):
        for key in ("data", "events", "items", "results"):
            if isinstance(data.get(key), list):
                return data[key]
        return None
    return data if isinstance(data, list) else None


def fetch(days: list[date], now: datetime) -> tuple[list[dict], SourceStamp]:
    """Our countries, one UTC day per request.

    One day at a time because a single reply is capped (200 events by
    default, found on 1 Dec 2026), and a capped week silently drops
    Friday — NFP day.
    """
    merged: dict[str, dict] = {}
    failed = 0
    for day in days:
        nxt = day + timedelta(days=1)
        lst = _get(f"{BASE}?countries={COUNTRIES}&from={day:%Y-%m-%d}&to={nxt:%Y-%m-%d}")
        if lst is None:
            failed += 1
            continue
        for e in lst:
            key = str(e.get("id") or f"{e.get('eventId')}@{e.get('time')}")
            merged[key] = e
    ok = failed < len(days) if days else False
    stamp = SourceStamp(
        name="actuals", url=BASE, retrieved_at=now, data_dated=now.date(),
        transport="http" if ok else "unavailable", ok=ok,
        detail=(f"{len(merged)} events over {len(days)} days"
                f"{f', {failed} days failed' if failed else ''} — "
                f"unofficial, display only, never scored"))
    return list(merged.values()), stamp


def days_spanned(events: list[EventReading], now: datetime) -> list[date]:
    """UTC days from the first displayed event up to today — only days
    that can already have a released result."""
    if not events:
        return []
    first = min(_aware(e.when) for e in events).astimezone(timezone.utc).date()
    last = now.astimezone(timezone.utc).date()
    out, d = [], first
    while d <= last and len(out) < 9:
        out.append(d)
        d += timedelta(days=1)
    return out
