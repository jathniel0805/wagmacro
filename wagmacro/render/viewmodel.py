"""Turn a Board into something a template can render without thinking.

Kept separate from the HTML so the same view model can feed a Jinja
template, a React page or a JSON API later. The template should contain
no logic beyond loops and substitution — every decision about wording,
colour class and ordering is made here, where it can be tested.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from typing import Mapping, Sequence

from ..core.types import (Band, Board, ComponentKind, Confidence, Currency,
                          CurrencyReading)
from ..explain.guide import NAME
from ..explain.story import Story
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
    week_label: str = "THIS WEEK"
    week_note: str = ""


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
          week_note: str = "") -> BoardView:
    stories = stories or {}
    weeks = weeks or {}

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
        for name, stamp in sorted(board.sources.items())
    )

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
        week_label="NEXT WEEK" if next_week else "THIS WEEK",
        week_note=week_note,
    )
