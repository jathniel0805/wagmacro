"""Write each currency's card in plain words: bottom line, why, what to watch.

PURE: readings and numbers in, sentences out. No I/O, no clock — `now`
is passed in — so every sentence can be tested against the numbers that
produced it.

The rule every function here follows: a sentence may only say what a
number on the board supports. Where the numbers pull in opposite
directions the card says so, rather than picking the more exciting half.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from ..core.config import STALENESS_DAYS
from ..core.types import (Band, ComponentKind, Confidence, Currency,
                          CurrencyReading)
from ..model.scorers import history_span, percentile_phrase
from .guide import ADJ, CENTRAL_BANK, COUNTRY, lookup
from .week import EventLine

#: A differential within this many points of the peer average reads as
#: "in line" — the same width as the scorer's neutral level band.
LEVEL_FLAT_PP = 0.25
#: A repricing smaller than this, in basis points, reads as "steady" —
#: the same width as the scorer's neutral change band.
CHANGE_FLAT_BPS = 5.0
#: A move in the currency's OWN 2-year yield smaller than this, in basis
#: points, reads as "flat" when choosing the headline's verb.
OWN_FLAT_BPS = 2.0
#: Net position, as a share of open interest, that counts as a real bet —
#: the edge of the scorer's neutral positioning band.
BET_SHARE = 0.07
#: Week-on-week change in that share worth describing as a move.
BET_MOVE = 0.02
#: Positioning this one-sided is a risk in itself.
CROWDED_SHARE = 0.25


@dataclass(frozen=True, slots=True)
class WhyPoint:
    title: str      # the cause, in one line
    detail: str     # the number behind it
    effect: str     # what that does to the currency


@dataclass(frozen=True, slots=True)
class Story:
    bottom_line: str
    why: tuple[WhyPoint, ...]
    watch: tuple[str, ...]


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _sign(value: float | None, flat: float) -> int:
    if value is None or abs(value) < flat:
        return 0
    return 1 if value > 0 else -1


# --------------------------------------------------------------------------
# Bottom line
# --------------------------------------------------------------------------

def bottom_line(reading: CurrencyReading) -> str:
    code = reading.currency.value
    return {
        Band.STRONG_BULL: f"Strong case for {code} to rise — favour buying it "
                          f"against the weakest currencies.",
        Band.BULL: f"Leaning stronger — favour buying {code}, but the case "
                   f"is only moderate.",
        Band.NEUTRAL: f"No clear direction — the signals are weak or pull "
                      f"against each other. Look for an edge elsewhere.",
        Band.BEAR: f"Leaning weaker — favour selling {code}, but the case "
                   f"is only moderate.",
        Band.STRONG_BEAR: f"Strong case for {code} to fall — favour selling "
                          f"it against the strongest currencies.",
    }[reading.band]


# --------------------------------------------------------------------------
# Why — rates
# --------------------------------------------------------------------------

def why_rates(reading: CurrencyReading) -> WhyPoint:
    cur = reading.currency
    code, country, adj = cur.value, COUNTRY[cur], ADJ[cur]
    comp = reading.component(ComponentKind.RATES)

    if comp is None or comp.confidence is Confidence.UNAVAILABLE:
        return WhyPoint(
            title=f"No interest-rate data for {country}",
            detail=f"No source we can reach publishes the {adj} 2-year "
                   f"bond yield, so this part scores 0.",
            effect="The reading rests on positioning and the calendar only.",
        )

    diff = comp.inputs.get("differential_pp")
    change = comp.inputs.get("change_bps")
    now_pct = comp.inputs.get("yield_pct")
    prior_pct = comp.inputs.get("yield_prior_pct")
    if not isinstance(diff, (int, float)):
        return WhyPoint(
            title=f"Not enough rate data to compare {country}",
            detail="Too few other countries' yields came in today.",
            effect="Rates score 0 until the comparison can be made.",
        )

    level = _sign(diff, LEVEL_FLAT_PP)
    move = _sign(change if isinstance(change, (int, float)) else None,
                 CHANGE_FLAT_BPS)

    # The headline has to agree with BOTH the gap (what is scored) and
    # the currency's own yield (the figures printed right underneath).
    # The gap can widen while the yield itself falls — the others just
    # fell further — and "rising faster" next to "4.68% → 4.67%" reads
    # as an error even though the score is right.
    own = None
    if isinstance(now_pct, (int, float)) and isinstance(prior_pct, (int, float)):
        own = _sign((now_pct - prior_pct) * 100, OWN_FLAT_BPS)

    if move > 0:
        if own == 1:
            title = f"{adj} interest rates are rising faster than other countries'"
        elif own is None:
            title = f"{adj} interest rates are gaining on other countries'"
        else:
            title = f"{adj} interest rates are holding up better than other countries'"
    elif move < 0:
        if own == -1:
            title = f"{adj} interest rates are falling faster than other countries'"
        elif own == 1:
            title = f"{adj} interest rates are rising more slowly than other countries'"
        else:
            title = f"{adj} interest rates are slipping behind other countries'"
    elif level > 0:
        title = f"{adj} interest rates are higher than most"
    elif level < 0:
        title = f"{adj} interest rates are lower than most"
    else:
        title = f"{adj} interest rates are in line with the others"

    where = ("above" if diff > 0 else "below")
    gap = f"{abs(diff):.2f} points {where} the average of the other majors"
    if isinstance(now_pct, (int, float)) and isinstance(prior_pct, (int, float)):
        detail = (f"2-year government bond yield {prior_pct:.2f}% → "
                  f"{now_pct:.2f}% over about 4 weeks; now {gap}.")
    elif isinstance(now_pct, (int, float)):
        detail = f"2-year government bond yield {now_pct:.2f}%, {gap}."
    else:
        detail = f"2-year government bond yield {gap}."

    # Effect follows BOTH halves the scorer blends — level and change —
    # so the sentence cannot point one way while the score points the other.
    effect = {
        (1, 1): f"{code} pays more and the gap is growing — that draws buyers.",
        (1, 0): f"{code} still pays more than most, which gives it support.",
        (1, -1): f"{code} still pays more than most, but that advantage is "
                 f"shrinking — the two roughly cancel out.",
        (0, 1): f"Rates are catching up with the others, which is mildly "
                f"supportive for {code}.",
        (0, 0): "No real pull either way from rates.",
        (0, -1): f"Rates are slipping against the others, which mildly "
                 f"weighs on {code}.",
        (-1, 1): f"{code} pays less than most, but it is catching up — the "
                 f"two roughly cancel out.",
        (-1, 0): f"{code} pays less than most, which keeps a lid on it.",
        (-1, -1): f"{code} pays less and is falling further behind — money "
                  f"tends to move elsewhere.",
    }[(level, move)]

    return WhyPoint(title=title, detail=detail, effect=effect)


# --------------------------------------------------------------------------
# Why — positioning
# --------------------------------------------------------------------------

def why_positioning(reading: CurrencyReading,
                    previous: tuple[date, float] | None) -> WhyPoint:
    cur = reading.currency
    code = cur.value
    comp = reading.component(ComponentKind.POSITIONING)

    if comp is None or comp.confidence is Confidence.UNAVAILABLE:
        return WhyPoint(
            title=f"No hedge-fund positioning data for {code}",
            detail="The weekly CFTC report did not include this contract.",
            effect="Positioning scores 0 today.",
        )

    share = comp.inputs.get("net_share_of_oi")
    if not isinstance(share, (int, float)):
        return WhyPoint(title=f"No hedge-fund positioning data for {code}",
                        detail="The CFTC figures could not be read.",
                        effect="Positioning scores 0 today.")

    bet = _sign(share, BET_SHARE)
    title = {
        1: f"Hedge funds are betting on {code} to rise",
        -1: f"Hedge funds are betting on {code} to fall",
        0: f"Hedge funds have no strong bet on {code}",
    }[bet]

    side = "long (betting up)" if share > 0 else "short (betting down)"
    report = comp.inputs.get("report_date")
    if reading.derived:
        detail = (f"Net {side} {abs(share):.0%} of open contracts — worked "
                  f"out from the other six currency futures, as there is no "
                  f"{code} contract.")
    else:
        when = ""
        if isinstance(report, str):
            when = f" (CFTC report for {date.fromisoformat(report):%d %b})"
        detail = f"Net {side} {abs(share):.0%} of all open contracts{when}"

    # The week-before figure is stated in the same words as today's
    # ("short 17%"), never as a signed number — "down from -17%" is the
    # kind of phrase that gets read backwards.
    delta = None
    if previous is not None and not reading.derived:
        delta = share - previous[1]
        if abs(delta) < BET_MOVE:
            detail += ", about the same as the week before."
        else:
            was = "long" if previous[1] > 0 else "short"
            detail += f"; the week before it was {was} {abs(previous[1]):.0%}."
    elif not reading.derived:
        detail += "."

    move = _sign(delta, BET_MOVE)

    # Since 1.1.0 the SCORE is a percentile against the last 3 years, so
    # the verdict says where funds sit against their own past; the title
    # and the figures above still state the plain fact (long or short).
    # The two can differ — net long but low for its history leans
    # against — and both are shown so that difference is never hidden.
    pct, weeks = comp.inputs.get("percentile"), comp.inputs.get("history_weeks")
    if isinstance(pct, (int, float)) and isinstance(weeks, int) and weeks > 0:
        phrase = percentile_phrase(round(pct * weeks), weeks)
        if not phrase.startswith("the "):
            phrase = "the " + phrase
        detail += f" That is {phrase}."
        span = history_span(weeks)
        if comp.value > 0:
            effect = (f"Funds hold more {code} than usual for the last {span} "
                      f"— this leans in {code}'s favour.")
        elif comp.value < 0:
            effect = (f"Funds hold less {code} than usual for the last {span} "
                      f"— this leans against {code}.")
        else:
            effect = (f"That is normal for the last {span} — positioning "
                      f"gives no push either way.")
        if move and delta > 0:
            effect += f" This week they bought {code}."
        elif move and delta < 0:
            effect += f" This week they sold {code}."
        return WhyPoint(title=title, detail=detail, effect=effect)

    if move and bet >= 0 and delta > 0:
        effect = f"They are adding to bets on {code} — that buying supports it."
    elif move and bet > 0 and delta < 0:
        effect = f"They are trimming bets on {code} — that selling weighs on it."
    elif move and bet <= 0 and delta < 0:
        effect = f"They are adding to bets against {code} — that selling weighs on it."
    elif move and bet < 0 and delta > 0:
        effect = (f"They are closing bets against {code}, which means buying "
                  f"it back — supportive.")
    elif bet > 0:
        effect = f"This leans in {code}'s favour."
    elif bet < 0:
        effect = f"This leans against {code}."
    else:
        effect = "Positioning gives no push either way."

    return WhyPoint(title=title, detail=detail, effect=effect)


# --------------------------------------------------------------------------
# Why — calendar
# --------------------------------------------------------------------------

def why_calendar(reading: CurrencyReading,
                 lines: tuple[EventLine, ...],
                 next_week: bool) -> WhyPoint:
    cur = reading.currency
    code, adj = cur.value, ADJ[cur]
    span = "next week" if next_week else "this week"

    if not lines:
        return WhyPoint(
            title=f"No major {adj} data {span}",
            detail="No high or medium impact releases scheduled.",
            effect=f"With little local news, {code} will mostly follow what "
                   f"happens elsewhere.",
        )

    high = [ln for ln in lines if ln.impact == "high"]
    title = (f"{len(lines)} key {adj} release"
             f"{'' if len(lines) == 1 else 's'} {span}")
    if high:
        title += f" ({len(high)} high impact)"

    upcoming = [ln for ln in lines if not ln.done]
    pick = next((ln for ln in upcoming if ln.impact == "high"),
                upcoming[0] if upcoming else None)
    if pick is not None:
        label = "Next big one" if pick.impact == "high" else "Next up"
        detail = f"{label}: {pick.title}, {pick.when_label} Manila time."
    else:
        detail = f"All of {span}'s releases are already out."

    comp = reading.component(ComponentKind.CALENDAR)
    if next_week or comp is None or not upcoming:
        effect = f"The surprise on the day is what moves {code} — see the event list."
    elif comp.value > 0:
        effect = (f"Forecasts point to stronger numbers than last time — "
                  f"mildly supportive for {code} if they're met.")
    elif comp.value < 0:
        effect = (f"Forecasts point to weaker numbers than last time — "
                  f"mildly negative for {code} if they're met.")
    else:
        effect = f"Forecasts point neither way — the surprise on the day decides."

    return WhyPoint(title=title, detail=detail, effect=effect)


# --------------------------------------------------------------------------
# Watch before trading
# --------------------------------------------------------------------------

def watch_list(reading: CurrencyReading,
               lines: tuple[EventLine, ...],
               as_of: date,
               next_week: bool) -> tuple[str, ...]:
    cur = reading.currency
    code, country, cb = cur.value, COUNTRY[cur], CENTRAL_BANK[cur]
    out: list[str] = []
    upcoming = [ln for ln in lines if not ln.done]

    # 1. The central bank — the single biggest event a currency has.
    decision = next((ln for ln in upcoming if ln.rate_decision), None)
    if decision is not None:
        out.append(f"{_cap(cb)} rate decision {decision.when_label} — the "
                   f"biggest event of the week for {code}. The bias can "
                   f"reset afterwards.")

    # 2. The next high-impact releases, with the entry rule.
    risky = [ln for ln in upcoming if ln.impact == "high" and not ln.rate_decision]
    for ln in risky[:2]:
        out.append(f"{ln.title} {ln.when_label} — high impact. Avoid fresh "
                   f"entries in the hour before.")

    # 3. What could break the current bias.
    if reading.band is not Band.NEUTRAL:
        bullish = reading.total > 0
        for ln in risky:
            entry = lookup(ln.title)
            if entry is None or entry.higher_bullish is None:
                continue
            bad = "below" if bullish == entry.higher_bullish else "above"
            out.append(f"{ln.title} coming in {bad} forecast would work "
                       f"against the {'bullish' if bullish else 'bearish'} case.")
            break

    # 4. The components pulling in opposite directions.
    rates = reading.component(ComponentKind.RATES)
    pos = reading.component(ComponentKind.POSITIONING)
    if rates and pos and rates.value * pos.value < 0:
        r_dir = "up" if rates.value > 0 else "down"
        p_dir = "up" if pos.value > 0 else "down"
        out.append(f"Signals disagree — interest rates point {r_dir} but "
                   f"hedge funds lean {p_dir}. Expect choppier moves.")

    # 5. Crowding.
    share = pos.inputs.get("net_share_of_oi") if pos else None
    if isinstance(share, (int, float)) and abs(share) >= CROWDED_SHARE:
        side, exit_dir = ("long", "down") if share > 0 else ("short", "up")
        out.append(f"Hedge funds are heavily {side} — if they rush to exit, "
                   f"{code} can move sharply {exit_dir}.")

    # 6. Data quality — never let a thin reading look like a solid one.
    if rates is None or rates.confidence is Confidence.UNAVAILABLE:
        out.append(f"No interest-rate data for {country} — treat this "
                   f"reading as lower confidence.")
    else:
        seen = rates.inputs.get("yield_as_of")
        if isinstance(seen, str):
            age = (as_of - date.fromisoformat(seen)).days
            if age > STALENESS_DAYS["rates"]:
                out.append(f"{ADJ[cur]} bond yield data is {age} days "
                           f"old — the rates read may lag.")
    if pos is not None and pos.confidence is Confidence.STALE:
        report = pos.inputs.get("report_date")
        when = (f" is from {date.fromisoformat(report):%d %b}"
                if isinstance(report, str) else " is old")
        out.append(f"Hedge-fund data{when} — the weekly report is late "
                   f"(it often slips after a US holiday).")

    if not out:
        out.append("Nothing unusual flagged. Your pair has two currencies — "
                   "check the other one's card too.")
    return tuple(out)


# --------------------------------------------------------------------------
# Assembly
# --------------------------------------------------------------------------

def build_story(reading: CurrencyReading,
                lines: tuple[EventLine, ...],
                previous_positioning: tuple[date, float] | None,
                as_of: date,
                next_week: bool) -> Story:
    return Story(
        bottom_line=bottom_line(reading),
        why=(why_rates(reading),
             why_positioning(reading, previous_positioning),
             why_calendar(reading, lines, next_week)),
        watch=watch_list(reading, lines, as_of, next_week),
    )
