"""Linked currencies: which ones have been moving together, and why.

DISPLAY ONLY. Nothing here is scored.

How a link is measured
----------------------
Each currency's STRENGTH on a day is its change against the average of
the other nine — the same idea as a currency-strength panel. It has to
be done this way because a currency cannot be measured against itself:
"USD vs EUR" needs a third reference, and the basket of all ten is it.

Two currencies are linked when their daily strength moves have been
correlated over the last 20 trading days (the number shown) — the
60-day figure is kept to spot a relationship that has recently changed.

    moves with      20-day correlation  >= +0.40
    moves against   20-day correlation  <= -0.40
    link changed    20-day and 60-day differ by 0.45 or more (marked on
                    a listed link, or listed on its own)

The numbers come from the ECB's daily reference rates, one per business
day. They describe the last month, not the next one.

The REASONS beside each link are a reviewed table (LINK_REASONS) — why
two currencies are usually tied, in one line. A link with no entry gets
no reason rather than a guessed one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

#: Every currency the board links, scored or not.
LINKED = ("USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNH", "SGD")

WITH_AT = 0.40
AGAINST_AT = -0.40
CHANGED_BY = 0.45
SHORT, LONG = 20, 60
MAX_WITH, MAX_AGAINST, MAX_CHANGED = 3, 2, 2

#: Why two currencies are usually tied. Keys are sorted pairs.
LINK_REASONS: dict[tuple[str, str], str] = {
    ("AUD", "NZD"): "Neighbours and commodity exporters that both sell heavily "
                    "to China — news for one usually moves the other",
    ("AUD", "CNH"): "China is Australia's biggest customer (iron ore, coal, "
                    "gas) — Chinese growth news moves AUD",
    ("CNH", "NZD"): "China is New Zealand's biggest buyer, dairy above all",
    ("CNH", "SGD"): "Singapore steers its dollar against a basket of trade "
                    "partners with China near the top",
    ("CHF", "EUR"): "Switzerland sells most of its exports to the euro area, "
                    "and the SNB watches EUR/CHF closely",
    ("EUR", "GBP"): "Neighbouring economies — ECB and BoE cycles tend to move "
                    "together",
    ("CHF", "JPY"): "Both are safe havens — money runs to them in a risk-off "
                    "move",
    ("JPY", "USD"): "Both can act as havens, but the US–Japan yield gap usually "
                    "decides USD/JPY",
    ("AUD", "JPY"): "The classic risk gauge — risk-on lifts AUD and sinks JPY, "
                    "risk-off does the reverse",
    ("JPY", "NZD"): "A risk gauge like AUD/JPY — higher-yielding NZD against "
                    "haven JPY",
    ("CAD", "USD"): "The US buys about three quarters of Canada's exports — US "
                    "data moves CAD too",
    ("EUR", "USD"): "The most traded pair in the world — one side's news is the "
                    "other side's move",
    ("GBP", "USD"): "Cable — US data and Fed news move it as much as UK news",
    ("CNH", "USD"): "The PBoC steers the yuan against the dollar through its "
                    "daily fixing",
    ("SGD", "USD"): "MAS manages SGD against a basket, so it moves more calmly "
                    "than the dollar",
    ("AUD", "CAD"): "Both commodity currencies — AUD follows metals and China, "
                    "CAD follows oil and the US",
    ("CHF", "USD"): "Both can be havens in a scare, but Swiss and US rates "
                    "usually set the direction",
}

#: One line per currency: where its news usually spills over.
SPILLOVER: dict[str, str] = {
    "USD": "Fed and US data move every pair on the board — USD news is "
           "everyone's news",
    "EUR": "ECB or German news usually drags CHF the same way; Fed news hits "
           "EUR through EUR/USD",
    "GBP": "UK news often shows up in EUR/GBP; US data moves GBP through cable",
    "JPY": "Risk-off lifts JPY alongside CHF; rising US yields usually weaken "
           "JPY",
    "AUD": "China data and metal prices move AUD, and NZD usually follows",
    "NZD": "Usually follows AUD; China and dairy prices matter most",
    "CAD": "Oil and US data move CAD more than most Canadian releases",
    "CHF": "Moves with EUR on European news and with JPY in a risk-off scare",
    "CNH": "Chinese news spills into AUD, NZD and SGD",
    "SGD": "Follows CNH and regional Asian flows; MAS policy days (January, "
           "April, July, October) can move it",
}

#: Country names for the cards that are not scored.
WATCH_NAME = {"CHF": "Switzerland", "CNH": "China · offshore yuan",
              "SGD": "Singapore"}
WATCH_ONLY = ("CHF", "CNH", "SGD")


def reason(a: str, b: str) -> str:
    return LINK_REASONS.get(tuple(sorted((a, b))), "")


# --------------------------------------------------------------------------
# Strength series and correlations
# --------------------------------------------------------------------------

def usd_values(series: dict[str, list[tuple[date, float]]],
               ecb_code: dict[str, str]) -> dict[str, dict[date, float]]:
    """USD value of one unit of each currency per day, from per-EUR rates.

    `series` is keyed by ECB code (CNY for CNH); `ecb_code` maps the
    board's code to it. USD is the numeraire, so its value is 1.
    """
    usd = dict(series.get("USD", ()))
    out: dict[str, dict[date, float]] = {"USD": {d: 1.0 for d in usd},
                                         "EUR": dict(usd)}
    for code, ecb in ecb_code.items():
        if code == "USD":
            continue
        rates = dict(series.get(ecb, ()))
        out[code] = {d: usd[d] / v for d, v in rates.items() if d in usd and v}
    return out


def strength(values: dict[str, dict[date, float]]) -> tuple[list[date], dict[str, list[float]]]:
    """Daily strength moves on the days every linked currency has a rate.

    strength_i = change_i − average change of the other nine.
    """
    if any(c not in values for c in LINKED):
        return [], {}
    days = sorted(set.intersection(*(set(values[c]) for c in LINKED)))
    if len(days) < 2:
        return [], {}
    n = len(LINKED)
    moves: dict[str, list[float]] = {c: [] for c in LINKED}
    for x, y in zip(days, days[1:]):
        r = {c: math.log(values[c][y] / values[c][x]) for c in LINKED}
        total = sum(r.values())
        for c in LINKED:
            moves[c].append(r[c] - (total - r[c]) / (n - 1))
    return days[1:], moves


def corr(a: list[float], b: list[float], window: int) -> float | None:
    if len(a) < window or len(b) < window:
        return None
    a, b = a[-window:], b[-window:]
    ma, mb = sum(a) / window, sum(b) / window
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


# --------------------------------------------------------------------------
# Per-currency reading
# --------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Link:
    code: str
    short: float               # 20-day
    long: float | None         # 60-day, None if history is too short
    reason: str

    @property
    def shifted(self) -> bool:
        return self.long is not None and abs(self.short - self.long) >= CHANGED_BY


@dataclass(frozen=True, slots=True)
class CurrencyLinks:
    code: str
    with_: tuple[Link, ...]
    against: tuple[Link, ...]
    changed: tuple[Link, ...]
    spillover: str


@dataclass(frozen=True, slots=True)
class Links:
    cards: dict[str, CurrencyLinks]
    through: date | None       # newest ECB day used
    days: int                  # strength days available


def build(series: dict[str, list[tuple[date, float]]],
          ecb_code: dict[str, str]) -> Links | None:
    """None when there is not even 20 days of history to work from."""
    days, moves = strength(usd_values(series, ecb_code))
    if len(days) < SHORT:
        return None
    cards: dict[str, CurrencyLinks] = {}
    for c in LINKED:
        links = []
        for o in LINKED:
            if o == c:
                continue
            s = corr(moves[c], moves[o], SHORT)
            if s is None:
                continue
            links.append(Link(o, s, corr(moves[c], moves[o], LONG), reason(c, o)))
        with_ = sorted((x for x in links if x.short >= WITH_AT),
                       key=lambda x: (-x.short, x.code))[:MAX_WITH]
        against = sorted((x for x in links if x.short <= AGAINST_AT),
                         key=lambda x: (x.short, x.code))[:MAX_AGAINST]
        # A shifted link already listed above is marked there instead
        # of being repeated here.
        shown = {x.code for x in with_ + against}
        changed = sorted((x for x in links if x.shifted and x.code not in shown),
                         key=lambda x: (-abs(x.short - x.long), x.code))[:MAX_CHANGED]
        cards[c] = CurrencyLinks(c, tuple(with_), tuple(against),
                                 tuple(changed), SPILLOVER[c])
    return Links(cards, days[-1], len(days))
