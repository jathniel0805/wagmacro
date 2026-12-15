"""The three trading sessions: when each is open and what to watch in it.

DISPLAY ONLY. Nothing here is scored.

Every session is defined in the local time of its own financial centre,
so daylight saving moves the Manila hours by itself:

    Asian      Sydney 08:00  ->  Tokyo 17:00
    London     London 08:00  ->  London 17:00
    New York   New York 08:00 ->  New York 17:00

The FX week runs from Sunday 17:00 to Friday 17:00, New York time.
Session windows are clipped to that week, so Monday's Asian session in
December starts at the market open (06:00 Manila), not at the Sydney
office open (05:00 Manila, still Sunday in New York).

The build works out the windows for the next eight days and writes them
into the page as UTC times. The page then only compares the reader's
clock against that list, so it stays right between hourly rebuilds and
all of the time-zone arithmetic is here, where the tests can reach it.

Time zones come from the operating system's database (present on the
GitHub runner). If it is missing, `windows()` raises and the caller
leaves the strip off the page rather than showing wrong hours.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .week import to_manila

UTC = timezone.utc


@dataclass(frozen=True, slots=True)
class Session:
    key: str
    name: str
    centres: str
    currencies: tuple[str, ...]
    opens: tuple[str, int]        # (IANA zone, local hour)
    closes: tuple[str, int]
    watch: tuple[str, ...]


SESSIONS: tuple[Session, ...] = (
    Session(
        "asia", "ASIAN", "Tokyo · Singapore · Hong Kong · Sydney",
        ("JPY", "AUD", "NZD", "CNH", "SGD"),
        ("Australia/Sydney", 8), ("Asia/Tokyo", 17),
        ("Mark the Asian high and low — they often become reference "
         "levels later in the day",
         "Note which currencies show strength or weakness",
         "Local data and regional flows move JPY, AUD and NZD; China "
         "news moves CNH, AUD and NZD together",
         "Liquidity is thinner — don't force trades in unclear "
         "conditions"),
    ),
    Session(
        "london", "LONDON", "London · Frankfurt · Zurich · Paris",
        ("EUR", "GBP", "CHF"),
        ("Europe/London", 8), ("Europe/London", 17),
        ("Does price accept beyond the Asian range, or reject it?",
         "Wait for structure, a clean pullback and confirmation",
         "European data and the big dealing desks opening can expand "
         "the range",
         "A sweep of prior highs or lows doesn't guarantee a reversal"),
    ),
    Session(
        "ny", "NEW YORK", "New York · Chicago · Toronto",
        ("USD", "CAD", "EUR", "GBP", "JPY"),
        ("America/New_York", 8), ("America/New_York", 17),
        ("Does New York confirm London's direction, or invalidate it?",
         "Recheck USD strength and how the pairs are moving together",
         "US data, Treasury yields and Fed speakers drive the USD pairs",
         "Don't assume the first move after a release is the final "
         "direction"),
    ),
)

#: Shown while London and New York are both open.
OVERLAP_WATCH: tuple[str, ...] = (
    "Participation is at its highest — moves can extend or reverse fast",
    "Does New York confirm London's direction, or invalidate it?",
    "Don't assume the first move after a release is the final direction",
)

#: Shown in the gap between New York's close and Asia's open.
BETWEEN_WATCH: tuple[str, ...] = (
    "Rollover at 17:00 New York — spreads often widen for a while",
    "Few desks are active; a move now can reverse once Asia opens",
)

#: Shown from Friday 17:00 to Sunday 17:00, New York time.
CLOSED_WATCH: tuple[str, ...] = (
    "Weekend news still lands — check Events in play before Monday",
    "Expect gaps at the open if something big happened",
)

#: The scored currencies; the rest of a session's list is watch-only.
SCORED = ("USD", "EUR", "GBP", "JPY", "AUD", "CAD", "NZD")

_NY = "America/New_York"


@dataclass(frozen=True, slots=True)
class Window:
    key: str              # session key, or "closed" for the weekend
    start: datetime       # UTC
    end: datetime         # UTC


def _zone(name: str):
    from zoneinfo import ZoneInfo     # raises if the database is missing
    return ZoneInfo(name)


def _at(day: date, hour: int, zone: str) -> datetime:
    return datetime.combine(day, time(hour), _zone(zone)).astimezone(UTC)


def closed_periods(now: datetime, days: int = 8) -> tuple[Window, ...]:
    """Weekend closures (Fri 17:00 -> Sun 17:00 New York) near `now`."""
    ny_today = now.astimezone(_zone(_NY)).date()
    out = []
    for back in range(-7, days + 7):
        d = ny_today + timedelta(days=back)
        if d.weekday() == 4:                         # Friday
            out.append(Window("closed", _at(d, 17, _NY),
                              _at(d + timedelta(days=2), 17, _NY)))
    return tuple(w for w in out
                 if w.end > now - timedelta(days=1)
                 and w.start < now + timedelta(days=days))


def _clip(start: datetime, end: datetime,
          closed: tuple[Window, ...]) -> tuple[datetime, datetime] | None:
    for c in closed:
        if c.start <= start < c.end:
            start = c.end
        if c.start < end <= c.end:
            end = c.start
    return (start, end) if start < end else None


def windows(now: datetime, days: int = 8) -> tuple[Window, ...]:
    """Every session window from yesterday to `days` ahead, in UTC."""
    closed = closed_periods(now, days)
    out: list[Window] = []
    for s in SESSIONS:
        base = now.astimezone(_zone(s.opens[0])).date()
        for back in range(-2, days + 1):
            d = base + timedelta(days=back)
            if d.weekday() >= 5:
                continue
            start = _at(d, s.opens[1], s.opens[0])
            end = _at(d, s.closes[1], s.closes[0])
            clipped = _clip(start, end, closed)
            if clipped is None:
                continue
            start, end = clipped
            if end > now - timedelta(days=1) and start < now + timedelta(days=days):
                out.append(Window(s.key, start, end))
    out.sort(key=lambda w: (w.start, w.key))
    return tuple(out)


@dataclass(frozen=True, slots=True)
class State:
    open: tuple[str, ...]     # session keys open at the moment
    closed: bool              # weekend
    watch_key: str            # which watch list applies


def state_at(t: datetime, wins: tuple[Window, ...],
             closed: tuple[Window, ...]) -> State:
    """What the strip shows at time `t`. The page's script mirrors this."""
    if any(c.start <= t < c.end for c in closed):
        return State((), True, "closed")
    is_open = tuple(s.key for s in SESSIONS
                    if any(w.key == s.key and w.start <= t < w.end
                           for w in wins))
    if "london" in is_open and "ny" in is_open:
        key = "overlap"
    elif "ny" in is_open:
        key = "ny"
    elif "london" in is_open:
        key = "london"
    elif "asia" in is_open:
        key = "asia"
    else:
        key = "between"
    return State(is_open, False, key)


def watch_lists() -> dict[str, tuple[str, ...]]:
    lists = {s.key: s.watch for s in SESSIONS}
    lists["overlap"] = OVERLAP_WATCH
    lists["between"] = BETWEEN_WATCH
    lists["closed"] = CLOSED_WATCH
    return lists


WATCH_TITLE = {
    "asia": "THINGS TO WATCH · ASIAN SESSION",
    "london": "THINGS TO WATCH · LONDON SESSION",
    "ny": "THINGS TO WATCH · NEW YORK SESSION",
    "overlap": "THINGS TO WATCH · LONDON–NEW YORK OVERLAP",
    "between": "BETWEEN SESSIONS",
    "closed": "MARKET CLOSED",
}


def manila_day(t: datetime) -> str:
    return to_manila(t).strftime("%a %H:%M")


def manila_hm(t: datetime) -> str:
    return to_manila(t).strftime("%H:%M")


def epoch_ms(t: datetime) -> int:
    return int(t.astimezone(UTC).timestamp() * 1000)
