"""Match today's headlines to the rule book — "Events in play".

DISPLAY ONLY. The output decorates the cards and is archived beside the
morning board; no score reads it.

The matching rules are the reviewed document's section "Matching rules",
each learned from the 14 Dec 2026 probe:

  1. HEADLINE FIRST. Trigger words must be in the headline. A summary
     never starts a match (a story on RBA cuts counted as Fed news only
     because its summary named the Fed).
  2. RELEVANCE. A market-news headline must name one of the seven
     currencies, their countries or banks — or, for a global theme, a
     major market (oil, gold, stocks, bonds) or China.
  3. ROUTINE IGNORED. Central-bank housekeeping and China's daily yuan
     fixing light nothing.
  4. FUTURE ITEMS ARE "COMING UP". Central banks list speeches before
     they happen; those never count as in play.
  5. ONE STORY, ONE COUNT, however many feeds carry it.
  6. FADING. Lit for 48 hours after the newest headline; 72 when the
     window crosses a weekend (Saturday to Monday, Manila).
  7. RANKING. Up to three themes a card, newest headline first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..core.types import Currency
from ..ingest.news import Item
from .rulebook import (MAJOR_MARKET, ROUTINE, ROUTINE_ANYWHERE, THEMES, Theme,
                       countries_in, tone)
from .week import to_manila

MAX_THEMES = 3
MAX_HEADLINES = 2
MAX_COMING_UP = 3
#: A clock difference between a feed and the runner is not "the future".
FUTURE_SLACK = timedelta(minutes=10)
COMING_UP_HORIZON = timedelta(days=7)


@dataclass(frozen=True)
class LitTheme:
    theme: Theme
    currency: Currency
    headlines: tuple[Item, ...]      # newest first, one per story
    count: int                       # stories in the window
    newest: datetime
    tone: str | None = None          # bank themes: hawkish | dovish | mixed | None


@dataclass(frozen=True)
class CardEvents:
    currency: Currency
    themes: tuple[LitTheme, ...]     # at most MAX_THEMES, newest first
    more: int                        # lit beyond those shown
    coming_up: tuple[Item, ...]


def window(now: datetime) -> timedelta:
    """48 hours; 72 when it would otherwise lose Friday over a weekend."""
    return timedelta(hours=72 if to_manila(now).weekday() in (5, 6, 0) else 48)


def _story_key(title: str) -> str:
    return re.sub(r"\W+", " ", title.lower()).strip()


def _is_bank_feed(item: Item) -> bool:
    return item.feed is not None and item.feed.group == "central bank"


def _themes_for(item: Item) -> list[tuple[Theme, Currency]]:
    """Which (theme, card) pairs one headline lights."""
    title = item.title
    if ROUTINE_ANYWHERE.search(title):
        return []
    feed_ccy = item.feed.ccy if item.feed else None

    if _is_bank_feed(item):
        # A bank's own feed speaks for that bank only, and its
        # housekeeping speaks for nothing.
        if ROUTINE.search(title) or feed_ccy is None:
            return []
        return [(t, feed_ccy) for t in THEMES
                if t.scope == "bank" and t.bank is feed_ccy and t.key.startswith("bank_")]

    named = set(countries_in(title))
    if feed_ccy is not None:
        named.add(feed_ccy)                  # RNZ business: New Zealand implied
    relevant = bool(named) or bool(MAJOR_MARKET.search(title))

    out: list[tuple[Theme, Currency]] = []
    for t in THEMES:
        if t.trigger is None or not t.trigger.search(title):
            continue
        if t.needs is not None and not t.needs.search(title):
            continue
        if t.scope == "global":
            if relevant:
                out.extend((t, c) for c in sorted(t.currencies(), key=lambda c: c.value))
        elif t.scope == "bank":
            out.append((t, t.bank))          # the bank's own name is the relevance
        else:                                # country: "that currency"
            out.extend((t, c) for c in sorted(named, key=lambda c: c.value))
    return out


def _bank_tone(headlines: list[Item]) -> str | None:
    tones = {tone(h.title) for h in headlines} - {None}
    if len(tones) == 1:
        return tones.pop()
    return "mixed" if tones else None


def match(items: list[Item], now: datetime) -> dict[Currency, CardEvents]:
    """Every card's Events in play. Pure: same items and clock, same answer."""
    now = now.astimezone(timezone.utc)
    since = now - window(now)

    hits: dict[tuple[str, Currency], dict[str, Item]] = {}
    coming: dict[Currency, dict[str, Item]] = {c: {} for c in Currency.all()}

    for item in items:
        if item.when is None or not item.title:
            continue                         # never light on a headline of unknown age
        if item.when > now + FUTURE_SLACK:
            if (_is_bank_feed(item) and item.feed.ccy is not None
                    and item.when <= now + COMING_UP_HORIZON
                    and not ROUTINE.search(item.title)):
                coming[item.feed.ccy].setdefault(_story_key(item.title), item)
            continue
        if item.when < since:
            continue
        for theme, ccy in _themes_for(item):
            stories = hits.setdefault((theme.key, ccy), {})
            key = _story_key(item.title)
            if key not in stories or item.when > stories[key].when:
                stories[key] = item

    by_card: dict[Currency, list[LitTheme]] = {c: [] for c in Currency.all()}
    themes = {t.key: t for t in THEMES}
    for (key, ccy), stories in hits.items():
        ordered = sorted(stories.values(), key=lambda i: i.when, reverse=True)
        theme = themes[key]
        by_card[ccy].append(LitTheme(
            theme=theme, currency=ccy, headlines=tuple(ordered[:MAX_HEADLINES]),
            count=len(ordered), newest=ordered[0].when,
            tone=_bank_tone(ordered) if key.startswith("bank_") else None))

    out = {}
    for ccy in Currency.all():
        lit = sorted(by_card[ccy], key=lambda lt: (lt.newest, lt.count), reverse=True)
        soon = sorted(coming[ccy].values(), key=lambda i: i.when)[:MAX_COMING_UP]
        out[ccy] = CardEvents(ccy, tuple(lit[:MAX_THEMES]),
                              max(0, len(lit) - MAX_THEMES), tuple(soon))
    return out


def archive(cards: dict[Currency, CardEvents], now: datetime) -> dict:
    """What the morning board keeps beside its scores: which themes were
    lit and on what. For checking later whether they lined up with how
    the pairs moved — never read back into a score."""
    def head(i: Item) -> dict:
        return {"title": i.title, "link": i.link,
                "source": i.feed.who if i.feed else "",
                "at": i.when.isoformat() if i.when else None}
    return {
        "generated_at": now.astimezone(timezone.utc).isoformat(),
        "note": "Events in play — display only, never scored",
        "cards": {
            ccy.value: {
                "themes": [{"theme": lt.theme.key, "name": lt.theme.name,
                            "tone": lt.tone, "stories": lt.count,
                            "headlines": [head(h) for h in lt.headlines]}
                           for lt in card.themes],
                "more": card.more,
                "coming_up": [head(i) for i in card.coming_up],
            }
            for ccy, card in cards.items()
        },
    }
