"""The week's events for one currency, in Manila time, ready to display.

Times are shown in Manila (UTC+8) because that is where the board is
read. Manila has no daylight saving, so a fixed offset is exact and
needs no timezone database on the build runner.

Which week is shown:

    Monday to Friday   this week's calendar
    Saturday, Sunday   next week's calendar — the week that just ended
                       is over by Friday night, and a weekend reader is
                       planning Monday, not reviewing Thursday.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from ..core.types import Currency
from ..ingest.actuals import style
from ..ingest.calendar import EventReading
from .guide import impact_for, is_rate_decision
from .surprise import verdict

MANILA = timezone(timedelta(hours=8), "Manila")

IMPACT_NAME = {3: "high", 2: "medium"}


def to_manila(when: datetime) -> datetime:
    """Feed times carry an offset; a naive time is taken as UTC."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(MANILA)


#: The morning build, Manila time, Monday to Saturday.
MORNING_BUILD = time(7, 47)
#: How late the morning build may be before the page calls itself stale.
STALE_GRACE = timedelta(hours=2)


def stale_after(generated: datetime) -> datetime:
    """The moment this page should already have been replaced.

    That is the next morning build after `generated` — 07:47 Manila,
    Monday to Saturday, never Sunday — plus two hours' grace. The page
    carries this deadline and checks it in the reader's browser, so a
    board that silently stopped updating says so the moment it is
    opened, whatever the reason it stopped.
    """
    g = to_manila(generated)
    slot = datetime.combine(g.date(), MORNING_BUILD, tzinfo=MANILA)
    if slot <= g:
        slot += timedelta(days=1)
    while slot.weekday() == 6:                    # no Sunday build
        slot += timedelta(days=1)
    return slot + STALE_GRACE


def shows_next_week(now: datetime) -> bool:
    """True from Saturday 00:00 to Sunday 23:59, Manila time."""
    return to_manila(now).weekday() >= 5


@dataclass(frozen=True, slots=True)
class EventLine:
    when_label: str          # "Wed 07:50"
    title: str
    impact: str              # "high" | "medium"
    forecast: str            # feed text, or "—"
    previous: str
    actual: str
    done: bool               # already released at build time
    rate_decision: bool
    impact_up: str | None    # None when the guide does not know the event
    impact_down: str | None
    when: datetime           # Manila, for sorting and the watch list
    unofficial: bool = False # the actual came from the unofficial feed
    verdict: str = ""        # beat / miss / in line, once released


def _shown(text: str, value: float | None) -> str:
    """The feed's own text ("2.4%"), else the parsed number, else a dash."""
    if text:
        return text
    if value is not None:
        return f"{value:g}"
    return "—"


def lines_for(currency: Currency,
              events: list[EventReading],
              now: datetime) -> tuple[EventLine, ...]:
    """This currency's high and medium events, oldest first."""
    now_mnl = to_manila(now)
    out: list[EventLine] = []
    for e in events:
        if e.currency is not currency or e.impact < 2:
            continue
        when = to_manila(e.when)
        impact = impact_for(e.title, currency)
        decimals, suffix = style(e.forecast_text or e.previous_text)
        out.append(EventLine(
            when_label=when.strftime("%a %H:%M"),
            title=e.title,
            impact=IMPACT_NAME.get(e.impact, "medium"),
            forecast=_shown(e.forecast_text, e.forecast),
            previous=_shown(e.previous_text, e.previous),
            actual=_shown(e.actual_text, e.actual),
            done=when <= now_mnl,
            rate_decision=is_rate_decision(e.title),
            impact_up=impact.up if impact else None,
            impact_down=impact.down if impact else None,
            when=when,
            unofficial=e.actual_unofficial,
            verdict=verdict(e.title, currency, e.actual, e.forecast,
                            decimals, suffix),
        ))
    # Same minute: high impact first, then alphabetical so the order is
    # stable from one build to the next.
    out.sort(key=lambda line: (line.when, line.impact != "high", line.title))
    return tuple(out)
