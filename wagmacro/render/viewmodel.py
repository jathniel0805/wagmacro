"""Turn a Board into something a template can render without thinking.

Kept separate from the HTML so the same view model can feed a Jinja
template, a React page or a JSON API later. The template should contain
no logic beyond loops and substitution — every decision about wording,
colour class and ordering is made here, where it can be tested.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Sequence

from ..core.types import (Band, Board, ComponentKind, Confidence, Currency,
                          CurrencyReading, SourceStamp)
from ..explain.events import CardEvents
from ..explain.guide import NAME
from ..explain.rulebook import card_lines
from ..explain.story import Story
from ..explain import links as lk
from ..explain import markets as mk
from ..explain import outlook as olk
from ..explain import sessions as sess
from ..explain.week import EventLine, stale_after, to_manila

BAND_LABEL = {
    Band.STRONG_BULL: "STRONG BULL",
    Band.BULL: "BULL",
    Band.NEUTRAL: "NEUTRAL",
    Band.BEAR: "BEAR",
    Band.STRONG_BEAR: "STRONG BEAR",
}

COMPONENT_LABEL = {
    ComponentKind.RATES: "Rates",
    ComponentKind.POSITIONING: "Positioning",
    ComponentKind.CALENDAR: "Calendar",
}

COMPONENT_BLURB = {
    ComponentKind.RATES: "2y yield differential and its repricing",
    ComponentKind.POSITIONING: "CFTC leveraged-fund net position",
    ComponentKind.CALENDAR: "scheduled high/medium impact releases",
}

CONFIDENCE_LABEL = {
    Confidence.OK: "",
    Confidence.STALE: "stale",
    Confidence.PARTIAL: "partial",
    Confidence.UNAVAILABLE: "no data",
}


@dataclass(frozen=True, slots=True)
class ComponentView:
    label: str
    blurb: str
    value: int
    display: str
    reason: str
    confidence: str
    degraded: bool


@dataclass(frozen=True, slots=True)
class WhyView:
    title: str
    detail: str
    effect: str


@dataclass(frozen=True, slots=True)
class EventView:
    when: str
    title: str
    impact: str           # "high" | "medium" — also the CSS class
    figures: str          # "fcst 2.4%  ·  prev 2.5%  ·  act —"
    done: bool
    status: str           # shown instead of the impact lines once released
    up: str | None
    down: str | None


@dataclass(frozen=True, slots=True)
class HeadlineView:
    title: str
    link: str             # http(s) only, or "" for no link
    source: str
    age: str              # "2h ago"


@dataclass(frozen=True, slots=True)
class ThemeView:
    name: str
    status: str           # "2 stories · newest 2h ago" / "leaning hawkish · …"
    lines: tuple[tuple[str, str], ...]     # ("If oil jumps → CAD ▲", why)
    headlines: tuple[HeadlineView, ...]


@dataclass(frozen=True, slots=True)
class InPlayView:
    themes: tuple[ThemeView, ...]
    more: int
    coming_up: tuple[str, ...]            # "Tue 01:30  Speech: …  (BoC)"


@dataclass(frozen=True, slots=True)
class LinkItem:
    code: str
    value: str            # "+0.74"
    cls: str              # "up" | "down" — colour of the number
    reason: str
    note: str             # "was +0.10 over 60 days", or ""


@dataclass(frozen=True, slots=True)
class LinksView:
    available: bool
    with_: tuple[LinkItem, ...] = ()
    against: tuple[LinkItem, ...] = ()
    changed: tuple[LinkItem, ...] = ()
    spillover: str = ""
    basis: str = ""       # "20 trading days of ECB rates to Fri 11 Dec"


@dataclass(frozen=True, slots=True)
class OutlookView:
    label: str
    cls: str              # "up" | "down" | "mid"
    agree: str
    window: str           # "to Thu 07:47"
    release: str          # "into …" target, or ""
    signals: tuple[tuple[str, str, str, str], ...]   # (arrow, cls, name, text)
    ifs: tuple[str, ...]  # (above line, below line) or ()
    note: str
    record: str


@dataclass(frozen=True, slots=True)
class WatchCardView:
    code: str
    country: str
    links: LinksView
    inplay: "InPlayView | None" = None
    outlook: OutlookView | None = None


@dataclass(frozen=True, slots=True)
class SignalView:
    name: str
    value: str
    reading: str
    cls: str              # "up" (risk-on) | "down" (risk-off) | "mid"


@dataclass(frozen=True, slots=True)
class MoodView:
    label: str
    cls: str
    counts: str           # "5 of 7 point risk-off · 1 risk-on"
    signals: tuple[SignalView, ...]
    context: str          # oil, shown but not counted
    sentence: str
    strength: tuple[tuple[str, str, str], ...]   # (code, "+0.6", cls)


@dataclass(frozen=True, slots=True)
class RowView:
    code: str
    name: str
    price: str
    today: str
    today_cls: str
    session: str
    session_cls: str
    expects: str
    expects_cls: str
    status: str           # shown label
    status_cls: str       # "il" | "ag" | "fl" | "nv"
    pos: float | None     # 0..1 in today's range
    note: str             # "last session", "ECB daily fix", ...


@dataclass(frozen=True, slots=True)
class MonitorView:
    as_of: str
    session_title: str    # "SINCE LONDON OPEN"
    counts: tuple[tuple[str, int, str], ...]     # (label, n, cls)
    biggest: str          # "Biggest divergence: GBPJPY" or ""
    groups: tuple[tuple[str, tuple[RowView, ...]], ...]
    missing: str          # "Unavailable: NIKKEI" or ""


@dataclass(frozen=True, slots=True)
class MarketsView:
    mood: MoodView
    monitor: MonitorView


@dataclass(frozen=True, slots=True)
class CurrencyView:
    code: str
    total: int
    total_display: str
    band_class: str
    band_label: str
    derived: bool
    note: str
    components: tuple[ComponentView, ...]
    degraded: bool
    bar_pct: float          # 0..100, where the total sits on the -9..+9 scale
    flag_label: str = "DEGRADED"
    country: str = ""
    bottom_line: str = ""
    why: tuple[WhyView, ...] = ()
    events: tuple[EventView, ...] = ()
    watch: tuple[str, ...] = ()
    inplay: InPlayView | None = None       # None = news not run (sample)
    links: LinksView | None = None         # None = links not run
    outlook: OutlookView | None = None     # None = outlooks not run


@dataclass(frozen=True, slots=True)
class SourceView:
    name: str
    url: str
    status: str
    detail: str
    ok: bool


@dataclass(frozen=True, slots=True)
class BoardView:
    as_of: str
    generated_at: str
    methodology_version: str
    currencies: tuple[CurrencyView, ...]
    sources: tuple[SourceView, ...]
    live: bool
    banner: str
    updated_manila: str = ""
    stale_after_utc: str = ""   # ISO time after which the page warns it is old
    week_label: str = "THIS WEEK'S CALENDAR"
    week_note: str = ""
    sessions: "SessionsView | None" = None    # None = strip left off
    watch_cards: tuple[WatchCardView, ...] = ()
    markets: MarketsView | None = None        # None = prices not run


@dataclass(frozen=True, slots=True)
class SessionChip:
    code: str
    href: str             # "#eur" for a scored currency, "" otherwise
    display: str          # "▲+3", or "" for a watch-only currency
    cls: str              # "up" | "down" | "mid" | "wo"
    lit: int              # themes lit in Events in play
    title: str            # hover text


@dataclass(frozen=True, slots=True)
class SessionTile:
    key: str
    name: str
    centres: str
    chips: tuple[SessionChip, ...]
    on: bool              # open when the page was built
    status: str           # as at build time; the page's script updates it
    hours: str


@dataclass(frozen=True, slots=True)
class WatchList:
    key: str
    title: str
    items: tuple[str, ...]
    shown: bool


@dataclass(frozen=True, slots=True)
class SessionsView:
    tiles: tuple[SessionTile, ...]
    watch: tuple[WatchList, ...]
    next_up: str
    data_json: str        # windows and events for the page's clock


def _dur(ms: int) -> str:
    """Same wording as the page's script: 42m, 3h 12m, 1d 4h."""
    m = max(0, ms // 60000)
    if m < 60:
        return f"{m}m"
    h = m // 60
    if h < 24:
        return f"{h}h {m % 60}m"
    return f"{h // 24}d {h % 24}h"


def _arrow(total: int) -> str:
    if total == 0:
        return "0"
    return ("▲" if total > 0 else "▼") + f"{total:+d}"


def _session_chip(code: str, by_code: Mapping[str, "CurrencyView"],
                  anchors: "frozenset[str] | set[str]" = frozenset()) -> SessionChip:
    c = by_code.get(code)
    if c is None:
        href = f"#{code.lower()}" if code in anchors else ""
        return SessionChip(code, href, "", "wo", 0,
                           "Watched in this session; not scored on this board")
    lit = (len(c.inplay.themes) + c.inplay.more) if c.inplay else 0
    cls = "up" if c.total > 0 else "down" if c.total < 0 else "mid"
    title = f"{c.code}: {c.band_label} {c.total_display}"
    if lit:
        title += f" · {lit} in play"
    return SessionChip(code, f"#{code.lower()}", _arrow(c.total), cls, lit, title)


def _tile_status(key: str, t: datetime,
                 wins: tuple[sess.Window, ...]) -> tuple[bool, str, str]:
    mine = [w for w in wins if w.key == key]
    cur = next((w for w in mine if w.start <= t < w.end), None)
    if cur:
        return (True,
                f"OPEN · closes in {_dur(sess.epoch_ms(cur.end) - sess.epoch_ms(t))}",
                f"{sess.manila_hm(cur.start)} – {sess.manila_hm(cur.end)}")
    nxt = next((w for w in mine if w.start > t), None)
    if nxt:
        return (False,
                f"opens {sess.manila_day(nxt.start)} · in "
                f"{_dur(sess.epoch_ms(nxt.start) - sess.epoch_ms(t))}",
                f"{sess.manila_hm(nxt.start)} – {sess.manila_hm(nxt.end)}")
    return (False, "times unavailable", "")


def _next_label(e: EventLine, code: str) -> str:
    return f"{code} · {e.title} · {e.when.strftime('%a %H:%M')}"


def sessions_view(now: datetime,
                  currencies: Sequence["CurrencyView"],
                  weeks: Mapping[Currency, tuple[EventLine, ...]],
                  anchors: "frozenset[str] | set[str]" = frozenset()) -> SessionsView:
    """The session strip. Raises if the time-zone database is missing."""
    import json
    wins = sess.windows(now)
    closed = sess.closed_periods(now)
    state = sess.state_at(now, wins, closed)
    by_code = {c.code: c for c in currencies}

    tiles = []
    for s in sess.SESSIONS:
        on, status, hours = _tile_status(s.key, now, wins)
        if state.closed:
            status = "closed"
        tiles.append(SessionTile(
            key=s.key, name=s.name, centres=s.centres,
            chips=tuple(_session_chip(code, by_code, anchors)
                        for code in s.currencies),
            on=on, status=status, hours=hours))

    # The current weekend if we are in one, else the next — the page may
    # be read long after it was built, so the closed list always has it.
    reopen = next((c.end for c in closed if now < c.end), None)
    watch = []
    for key, items in sess.watch_lists().items():
        if key == "closed" and reopen is not None:
            items = (f"Reopens {sess.manila_day(reopen)} Manila "
                     f"(Sunday 17:00 New York)",) + items
        watch.append(WatchList(key, sess.WATCH_TITLE[key], items,
                               key == state.watch_key))

    upcoming = sorted(
        ((e.when, c.value, e) for c, lines in weeks.items() for e in lines
         if e.impact == "high" and e.when > now),
        key=lambda x: (x[0], x[1], x[2].title))[:24]
    events = [{"t": sess.epoch_ms(w), "x": _next_label(e, code)}
              for w, code, e in upcoming]
    next_up = (f"{events[0]['x']} · in "
               f"{_dur(events[0]['t'] - sess.epoch_ms(now))}"
               if events else "")

    data = {
        "w": [{"k": w.key, "s": sess.epoch_ms(w.start), "e": sess.epoch_ms(w.end),
               "sd": sess.manila_day(w.start), "sh": sess.manila_hm(w.start),
               "eh": sess.manila_hm(w.end)} for w in wins],
        "c": [{"s": sess.epoch_ms(c.start), "e": sess.epoch_ms(c.end),
               "ed": sess.manila_day(c.end)} for c in closed],
        "ev": events,
    }
    # Safe inside <script>: no "<", ">" or "&" can survive as themselves.
    blob = (json.dumps(data, ensure_ascii=True, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026"))
    return SessionsView(tuple(tiles), tuple(watch), next_up, blob)


def _link_item(x: lk.Link) -> LinkItem:
    note = ""
    if x.shifted:
        note = f"was {x.long:+.2f} over 60 days"
    return LinkItem(code=x.code, value=f"{x.short:+.2f}",
                    cls="up" if x.short >= 0 else "down",
                    reason=x.reason, note=note)


def links_view(code: str, links: lk.Links | None) -> LinksView:
    if links is None or code not in links.cards:
        return LinksView(available=False, spillover=lk.SPILLOVER.get(code, ""))
    card = links.cards[code]
    when = links.through.strftime("%a %d %b") if links.through else "—"
    return LinksView(
        available=True,
        with_=tuple(_link_item(x) for x in card.with_),
        against=tuple(_link_item(x) for x in card.against),
        changed=tuple(_link_item(x) for x in card.changed),
        spillover=card.spillover,
        basis=f"last {lk.SHORT} trading days of ECB rates, to {when}",
    )


def _signed(x: float | None, fmt: str = "{:+.2f}%") -> str:
    """Signed number with a real minus; a value that rounds to zero shows
    no sign at all, never "−0.00"."""
    if x is None:
        return "—"
    out = fmt.format(x)
    if not any(ch in "123456789" for ch in out):
        return out.lstrip("+-")
    return out.replace("-", "−")


def _cls(x: float | None) -> str:
    return "mid" if not x else ("up" if x > 0 else "down")


STATUS_LABEL = {"against": ("Against", "ag"), "in line": ("In line", "il"),
                "flat": ("Flat", "fl"), "no view": ("No view", "nv"),
                "no data": ("No data", "nv")}


def _row_view(r: mk.Row) -> RowView:
    from ..ingest.prices import BY_CODE
    m, inst = r.move, BY_CODE[r.move.code]
    price = "—" if m.price is None else f"{m.price:,.{inst.decimals}f}"
    note = m.note if m.source in ("ecb", "coingecko", "") else (
        "" if m.live else "last session")
    arrow = "▲ " if r.expects > 0 else "▼ " if r.expects < 0 else ""
    label, cls = STATUS_LABEL[r.status]
    return RowView(
        code=m.code, name=inst.name if inst.name != m.code else "",
        price=price, today=_signed(m.pct), today_cls=_cls(m.pct),
        session=_signed(m.session_pct), session_cls=_cls(m.session_pct),
        expects=arrow + r.why,
        expects_cls="up" if r.expects > 0 else "down" if r.expects < 0 else "mid",
        status=label, status_cls=cls, pos=m.day_pos, note=note)


def markets_view(moves: dict[str, "mk.Move"], scores: dict[str, int],
                 now: datetime, session_name: str | None,
                 weekend: bool) -> MarketsView:
    from ..ingest.prices import INSTRUMENTS
    strong = mk.strength(moves)
    md = mk.mood(moves, strong, weekend)
    cls = {"Risk-off": "down", "Risk-on": "up", "Mixed": "mid"}[md.label]
    counts = f"{md.off} of {mk.SIGNALS} point risk-off · {md.on} risk-on"
    sig_cls = {1: "up", -1: "down", 0: "mid"}
    oil = [moves.get(c) for c in ("WTI", "BRENT")]
    context = "Oil WTI " + _signed(oil[0].pct if oil[0] else None, "{:+.1f}%") \
        + " · Brent " + _signed(oil[1].pct if oil[1] else None, "{:+.1f}%") \
        + " — shown, not counted"
    mood_view = MoodView(
        label=md.label, cls=cls, counts=counts,
        signals=tuple(SignalView(x.name, x.value, x.reading, sig_cls[x.vote])
                      for x in md.signals),
        context=context, sentence=md.sentence,
        strength=tuple((c, _signed(v, "{:+.2f}"), _cls(round(v, 2)))
                       for c, v in sorted(strong.items(), key=lambda kv: -kv[1])))

    rows = [mk.row(moves[i.code], scores) for i in INSTRUMENTS
            if i.kind in ("fx", "metal", "energy") and i.code in moves]
    fx = [r for r in rows if _is_fx(r)]
    other = [r for r in rows if not _is_fx(r)]
    order = (("AGAINST THE BOARD", "against"), ("IN LINE", "in line"),
             ("FLAT", "flat"), ("NO VIEW", "no view"), ("NO DATA", "no data"))
    groups = []
    for title, key in order:
        g = sorted((r for r in fx if r.status == key),
                   key=lambda r: (-r.stretch, r.move.code))
        if g:
            groups.append((title, tuple(_row_view(r) for r in g)))
    groups.append(("METALS AND OIL · FUTURES",
                   tuple(_row_view(r) for r in other)))
    tally = [("In line", sum(r.status == "in line" for r in rows), "il"),
             ("Against", sum(r.status == "against" for r in rows), "ag"),
             ("Flat", sum(r.status == "flat" for r in rows), "fl"),
             ("No view", sum(r.status in ("no view", "no data") for r in rows), "nv")]
    against = sorted((r for r in rows if r.status == "against"),
                     key=lambda r: -r.stretch)
    missing = [c for c, m in moves.items() if m.price is None]
    monitor = MonitorView(
        as_of=f"as of {to_manila(now).strftime('%a %H:%M')} Manila · hourly",
        session_title=(f"SINCE {session_name} OPEN" if session_name
                       else "THIS SESSION"),
        counts=tuple(tally),
        biggest=f"Biggest divergence: {against[0].move.code}" if against else "",
        groups=tuple(groups),
        missing=("Unavailable this run: " + " ".join(sorted(missing))) if missing else "")
    return MarketsView(mood_view, monitor)


def _is_fx(r: "mk.Row") -> bool:
    from ..ingest.prices import BY_CODE
    return BY_CODE[r.move.code].kind == "fx"


def outlook_view(o: "olk.Outlook | None") -> OutlookView | None:
    if o is None:
        return None
    cls = "up" if o.lean > 0 else "down" if o.lean < 0 else "mid"
    arrow = {1: "▲", -1: "▼", 0: "–"}
    sig_cls = {1: "up", -1: "down", 0: "mid"}
    return OutlookView(
        label=o.label, cls=cls, agree=o.agree, window=o.window,
        release=o.release,
        signals=tuple((arrow[s.direction], sig_cls[s.direction], s.name, s.text)
                      for s in o.signals),
        ifs=tuple(o.ifs) if o.ifs else (), note=o.note, record=o.record)


def watch_inplay_view(lits: "list[olk.Lit]", now: datetime) -> InPlayView:
    themes = []
    for lt in lits[:3]:
        stories = f"{lt.count} {'story' if lt.count == 1 else 'stories'}"
        point = ("pointing ▲ · " if lt.direction > 0 else
                 "pointing ▼ · " if lt.direction < 0 else "")
        themes.append(ThemeView(
            name=lt.name, status=f"{point}{stories} · newest {_age(lt.newest, now)}",
            lines=lt.lines,
            headlines=tuple(HeadlineView(
                title=h.title, link=h.link,
                source=h.feed.who if h.feed else "", age=_age(h.when, now))
                for h in lt.headlines)))
    return InPlayView(tuple(themes), max(0, len(lits) - 3), ())


def _component_view(reading: CurrencyReading, kind: ComponentKind) -> ComponentView:
    score = reading.component(kind)
    if score is None:
        return ComponentView(
            label=COMPONENT_LABEL[kind], blurb=COMPONENT_BLURB[kind],
            value=0, display="—", reason="Component not run.",
            confidence="no data", degraded=True,
        )
    return ComponentView(
        label=COMPONENT_LABEL[kind],
        blurb=COMPONENT_BLURB[kind],
        value=score.value,
        display=f"{score.value:+d}" if score.confidence is not Confidence.UNAVAILABLE else "—",
        reason=score.reason,
        confidence=CONFIDENCE_LABEL[score.confidence],
        degraded=score.confidence is not Confidence.OK,
    )


def _event_view(line: EventLine) -> EventView:
    star = "*" if line.unofficial and line.actual != "—" else ""
    figures = (f"fcst {line.forecast}  ·  prev {line.previous}  ·  "
               f"act {line.actual}{star}")
    if line.done:
        status = line.verdict or "Released — result not in yet"
    else:
        status = ""
    return EventView(
        when=line.when_label, title=line.title, impact=line.impact,
        figures=figures, done=line.done, status=status,
        up=None if line.done else line.impact_up,
        down=None if line.done else line.impact_down,
    )


def _age(when: datetime, now: datetime) -> str:
    minutes = max(0, int((now - when).total_seconds() // 60))
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    return f"{hours}h ago" if hours < 48 else f"{hours // 24}d ago"


TONE_LABEL = {"hawkish": "leaning hawkish", "dovish": "leaning dovish",
              "mixed": "mixed signals", None: "in the news"}


def _inplay_view(card: CardEvents, now: datetime) -> InPlayView:
    themes = []
    for lt in card.themes:
        stories = f"{lt.count} {'story' if lt.count == 1 else 'stories'}"
        status = f"{stories} · newest {_age(lt.newest, now)}"
        if lt.theme.key.startswith("bank_"):
            status = f"{TONE_LABEL[lt.tone]} · {status}"
        themes.append(ThemeView(
            name=lt.theme.name, status=status,
            lines=card_lines(lt.theme, card.currency),
            headlines=tuple(HeadlineView(
                title=h.title, link=h.link,
                source=h.feed.who if h.feed else "", age=_age(h.when, now))
                for h in lt.headlines)))
    coming = tuple(
        f"{to_manila(i.when).strftime('%a %H:%M')}  {i.title}"
        f"{f'  ({i.feed.who})' if i.feed else ''}"
        for i in card.coming_up)
    return InPlayView(tuple(themes), card.more, coming)


def _flag_label(r: CurrencyReading) -> str:
    """What the warning tag on a card says.

    The calendar component is PARTIAL on every card, every day: its feed
    has no actual results, so it scores forecasts against previous.
    Calling that "DEGRADED" on all seven cards cried wolf. When the
    calendar is the ONLY thing short of OK, the tag says exactly that;
    a real gap — stale rates, missing positioning — still says DEGRADED.
    """
    short = [c for c in r.components if c.confidence is not Confidence.OK]
    if short and all(c.kind is ComponentKind.CALENDAR
                     and c.confidence is Confidence.PARTIAL for c in short):
        return "CALENDAR: FORECASTS ONLY"
    return "DEGRADED"


def build(board: Board, *, live: bool, banner: str = "",
          stories: Mapping[Currency, Story] | None = None,
          weeks: Mapping[Currency, tuple[EventLine, ...]] | None = None,
          next_week: bool = False,
          week_note: str = "",
          inplay: Mapping[Currency, CardEvents] | None = None,
          now: datetime | None = None,
          sessions: bool = False,
          links: "lk.Links | None" = None,
          links_run: bool = False,
          extra_sources: Sequence[SourceStamp] = (),
          markets: "MarketsView | None" = None,
          outlooks: "Mapping[str, olk.Outlook] | None" = None,
          watch_lit: "Mapping[str, list] | None" = None) -> BoardView:
    stories = stories or {}
    weeks = weeks or {}
    now = now or board.generated_at

    def story_fields(r: CurrencyReading) -> dict:
        story = stories.get(r.currency)
        lines = weeks.get(r.currency, ())
        if story is None:
            return {"country": NAME[r.currency]}
        return {
            "country": NAME[r.currency],
            "bottom_line": story.bottom_line,
            "why": tuple(WhyView(w.title, w.detail, w.effect)
                         for w in story.why),
            "events": tuple(_event_view(ln) for ln in lines),
            "watch": story.watch,
        }

    currencies = tuple(
        CurrencyView(
            code=r.currency.value,
            total=r.total,
            total_display=f"{r.total:+d}",
            band_class=r.band.value.replace("_", "-"),
            band_label=BAND_LABEL[r.band],
            derived=r.derived,
            note=r.note,
            components=tuple(
                _component_view(r, k) for k in
                (ComponentKind.RATES, ComponentKind.POSITIONING,
                 ComponentKind.CALENDAR)
            ),
            degraded=r.weakest_link is not Confidence.OK,
            bar_pct=max(0.0, min(100.0, (r.total + 9) / 18 * 100)),
            flag_label=_flag_label(r),
            inplay=(_inplay_view(inplay[r.currency], now)
                    if inplay is not None and r.currency in inplay else None),
            links=links_view(r.currency.value, links) if links_run else None,
            outlook=outlook_view(outlooks.get(r.currency.value)) if outlooks else None,
            **story_fields(r),
        )
        for r in board.ranked()
    )

    sources = tuple(
        SourceView(
            name=name,
            url=stamp.url,
            status=stamp.transport,
            detail=stamp.detail or ("live" if stamp.ok else "unavailable"),
            ok=stamp.ok,
        )
        for name, stamp in sorted(
            list(board.sources.items())
            + [(st.name, st) for st in extra_sources])
    )
    watch_cards = tuple(
        WatchCardView(
            code, lk.WATCH_NAME[code], links_view(code, links),
            inplay=(watch_inplay_view(watch_lit.get(code, []), now)
                    if watch_lit is not None else None),
            outlook=outlook_view(outlooks.get(code)) if outlooks else None)
        for code in lk.WATCH_ONLY) if links_run else ()

    return BoardView(
        as_of=board.as_of.strftime("%d %B %Y"),
        generated_at=board.generated_at.strftime("%Y-%m-%d %H:%M UTC"),
        methodology_version=board.methodology_version,
        currencies=currencies,
        sources=sources,
        live=live,
        banner=banner,
        updated_manila=to_manila(board.generated_at).strftime("%a %d %b, %H:%M"),
        stale_after_utc=stale_after(board.generated_at)
            .astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        week_label=("NEXT WEEK'S CALENDAR" if next_week
                    else "THIS WEEK'S CALENDAR"),
        week_note=week_note,
        sessions=(_sessions_or_none(now, currencies, weeks,
                                    {w.code for w in watch_cards})
                  if sessions else None),
        watch_cards=watch_cards,
        markets=markets,
    )


def _sessions_or_none(now, currencies, weeks,
                      anchors=frozenset()) -> SessionsView | None:
    # A missing time-zone database must cost the strip, never the board.
    try:
        return sessions_view(now, currencies, weeks, anchors)
    except Exception as exc:                      # noqa: BLE001
        print(f"sessions: strip left off ({type(exc).__name__}: {exc})")
        return None
