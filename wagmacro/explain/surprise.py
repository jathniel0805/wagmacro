"""Beat, miss or in line — called only when the gap is clear.

The actual results come from an unofficial feed that has been exact
most of the time and wrong at least once (eurozone CPI, 1 Dec 2026:
3.8% shown, 3.7% real). Forex moves on the surprise, and for the big
releases a tenth decides it, so an error of a tenth must not be able to
flip a verdict.

The rule: a release is a BEAT or a MISS only when it lands at least the
"clear surprise" distance from forecast. Anything closer is IN LINE.
With CPI's 0.2, the 1 Dec release reads "in line" whether the feed says
3.8 or Eurostat says 3.7 — the error stops mattering.

Release types not in the table get the number and no verdict. A missing
verdict is honest; an invented threshold is not.
"""

from __future__ import annotations

from ..core.types import Currency
from .guide import Kind, lookup

#: (substring of the title, clear-surprise distance). First match wins,
#: so specific entries come first — "unemployment rate" before anything
#: a broader word would catch.
CLEAR_SURPRISE: tuple[tuple[str, float], ...] = (
    ("unemployment rate", 0.2),
    ("non-farm employment", 50.0),        # thousands (NFP, ADP)
    ("payrolls", 50.0),
    ("core cpi", 0.2),
    ("cpi", 0.2),
    ("core pce", 0.2),
    ("pce", 0.2),
    ("ppi", 0.2),
    ("inflation", 0.2),
    ("gdp", 0.2),
    ("retail sales", 0.3),
    ("pmi", 1.0),
    ("ism", 1.0),
    ("sentiment", 1.0),
    ("confidence", 1.0),
    ("zew", 1.0),
    ("ifo", 1.0),
    ("tankan", 1.0),
)

#: A gap this many times the clear-surprise distance is not a surprise,
#: it is a units mix-up — no verdict.
SCALE_GUARD = 20.0


def threshold(title: str) -> float | None:
    low = title.lower()
    for needle, value in CLEAR_SURPRISE:
        if needle in low:
            return value
    return None


def _fmt(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}"


def verdict(title: str, currency: Currency, actual: float | None,
            forecast: float | None, decimals: int = 1, suffix: str = "") -> str:
    """One short line for a released event. Empty when there is no actual."""
    if actual is None:
        return ""
    if forecast is None:
        return "Released — no forecast to compare against"

    thr = threshold(title)
    if thr is None:
        return "Released"

    gap = actual - forecast
    size = abs(gap)
    if size > thr * SCALE_GUARD:
        return "Released"                        # units mix-up, say nothing
    # A forecast written "2%" has no decimals, but a 0.1 gap still needs
    # one to be readable.
    if thr < 1.0:
        decimals = max(decimals, 1)
    shown = _fmt(size, decimals) + suffix

    if size < thr - 1e-9:
        if size < 1e-9:
            return "In line — exactly as forecast"
        side = "above" if gap > 0 else "below"
        return (f"In line — {shown} {side} forecast, under the "
                f"{_fmt(thr, decimals if thr < 10 else 0)}{suffix} surprise mark")

    entry = lookup(title)
    code = currency.value
    if entry is None or entry.kind is not Kind.DATA or entry.higher_bullish is None:
        return f"{'Above' if gap > 0 else 'Below'} forecast by {shown}"

    good = (gap > 0) == entry.higher_bullish
    if good:
        return f"Beat by {shown} — better than forecast → usually {code} ▲"
    return f"Missed by {shown} — worse than forecast → usually {code} ▼"
