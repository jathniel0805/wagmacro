"""Outlooks: a possible lean for each currency over the coming hours.

DISPLAY ONLY. Shown on every card, archived and graded — never scored.

This is the reviewed Rule book section "Outlooks — for review" (16 Dec
2026) turned into code. In short:

    Window      Monday-Thursday: the next 24 hours.
                Friday-Sunday: to the end of Monday (Manila).
    Signals     News — the lit Events-in-play themes, each read for the
                  direction its headlines point (below)
                Expectation — the next high or medium release in the
                  window, forecast against previous
                Bias — the board score, for the seven scored currencies
                Risk mood — for CHF only, in place of a score
    Lean        two or more agree and none against -> a lean
                at least one each way              -> two-way risk
                only one points                    -> no clear lean
                none                               -> no outlook

How a lit theme gets a direction
--------------------------------
A theme's "If ... -> usually ..." lines are conditional; the headline's
own words pick the line. LINE_WHEN holds those words, one pattern per
line. A headline that picks lines pointing different ways for the card,
or picks none, gives no direction. Bank themes use the existing
hawkish/dovish reading (`rulebook.tone`). A theme's direction is the
sign of its stories' total; the news signal is the sign of the themes'
total.

The watch-only currencies (CHF, CNH, SGD) run through their own themes
(WATCH_THEMES) and feeds (WATCH_FEEDS), entirely apart from the seven:
the scored cards' Events in play and every score are untouched.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from ..core.types import Currency
from ..ingest.news import Feed, Item
from . import events as ev
from .guide import Kind, lookup
from .rulebook import (BY_KEY, MAJOR_MARKET, ROUTINE, ROUTINE_ANYWHERE, THAT,
                       Theme, countries_in, tone)
from .surprise import threshold
from .week import MANILA, to_manila

UTC = timezone.utc
WATCH = ("CHF", "CNH", "SGD")
GRADE_MOVE = 0.001          # 0.10% strength move, in log terms
RECORD_FROM = 20


def _rx(p: str, case: bool = False) -> re.Pattern:
    return re.compile(p, 0 if case else re.IGNORECASE)


# --------------------------------------------------------------------------
# Window
# --------------------------------------------------------------------------

def window_end(now: datetime) -> datetime:
    """24 hours ahead, or — from Friday to Sunday — the end of Monday."""
    m = to_manila(now)
    if m.weekday() in (4, 5, 6):
        monday = m.date() + timedelta(days=7 - m.weekday())
        return datetime.combine(monday + timedelta(days=1), time(0), MANILA)
    return now + timedelta(hours=24)


# --------------------------------------------------------------------------
# Which line of a theme a headline means
# --------------------------------------------------------------------------

UP_WORDS = r"jump|surge|soar|spike|rise|rising|rall|climb|record|high"
DOWN_WORDS = r"fall|drop|slump|tumble|plunge|sink|slide|lower|low\b"

#: (theme key, line index) -> words that pick that line.
LINE_WHEN: dict[tuple[str, int], re.Pattern] = {
    ("tariffs", 0): _rx(r"\bimpos|\bannounc|\brais|\bhik|\bnew tariffs?|\bthreat|"
                        r"\bescalat|\bslap"),
    ("tariffs", 1): _rx(r"\bpause|\bdelay|\bcut|\blower|\bdeal\b|\bagreement|\btruce|"
                        r"\bexempt|\broll ?back|\bscrap"),
    ("tariffs", 2): _rx(r"\bcanad"),
    ("oil", 0): _rx(rf"\b({UP_WORDS})"),
    ("oil", 1): _rx(rf"\b({DOWN_WORDS})"),
    ("war", 0): _rx(r"\bescalat|\bstrikes?\b|\battack|\binva|\boffensive|\bmissile|"
                    r"\bdrone|\bshelling|\bsanction"),
    ("war", 1): _rx(r"\bceasefire|\btruce|\bpeace\b|de-?escalat|\bpeace talks|\barmistice"),
    ("riskoff", 1): _rx(r"\brecover|\brebound|\brally|\bbounce"),
    ("china", 0): _rx(r"\bstimulus|\bbeat|\bsupport|\beas(e|ing)\b|\bboost|"
                      r"\bstronger|\bexpand"),
    ("china", 1): _rx(r"\bmiss|\bslump|\bweak|\bdisappoint|\bcontract|\bslow|"
                      r"\bfall|\bdrop|\bdeflation"),
    ("gold", 0): _rx(rf"\b({UP_WORDS})"),
    ("gold", 1): _rx(rf"\b({DOWN_WORDS})"),
    ("fed_independence", 0): _rx(r"\bpressure|\bfire|\bremov|\boust|\battack|\bthreat"),
    ("fed_independence", 1): _rx(r"\buph[eo]ld|\bprotect|\bruling for|\bdefend"),
    ("politics", 0): _rx(r"\bcollapse|\bresign|\bsnap\b|\bshutdown|no-?confidence|\bfall"),
    ("politics", 1): _rx(r"\bwins?\b|\bclear\b|\bends?\b|\bmajority|\bdeal\b|\breopen"),
    ("debt", 0): _rx(r"sell-?off|\brout|\bslump|\bworr|\bsurge in (debt|borrowing)"),
    ("debt", 1): _rx(r"\bdowngrad|\bcut .{0,15}rating"),
    ("debt", 2): _rx(r"\bwelcom|\bcuts? borrowing|\bupgrad|\bsurplus"),
    ("inflation", 0): _rx(r"\brise|\brising|\bjump|\bhot|\bsticky|\baccelerat|"
                          r"\bhigher|\babove|\bsurge|\bpersist"),
    ("inflation", 1): _rx(r"\bcool|\beas(e|es|ing)\b|\bslow|\bfall|\blower|\bbelow|\bdrop"),
    ("housing", 0): _rx(r"\bfall|\bdrop|\bslump|\bdecline|\bstress|\bslide|\bweak"),
    ("housing", 1): _rx(r"\brise|\bjump|\bsurge|\brecord|\bheat|\brebound"),
}

#: Line used when no pattern picks one, for themes whose trigger words
#: already say which way (a sell-off, a default, a war).
DEFAULT_LINE = {"riskoff": 0, "war": 0, "intervention": 0}

NEGATIVE_RATES = _rx(r"negative (interest )?rates?")


def _moves_for(theme: Theme, line_idx: int, code: str) -> int:
    for c, d in theme.lines[line_idx].moves:
        if (c is not None and c.value == code) or (c is THAT and theme.scope == "country"):
            return d
    return 0


def headline_direction(theme: Theme, code: str, title: str) -> int:
    """+1, −1 or 0 for what this headline implies for `code`."""
    if theme.key.startswith("bank_"):
        t = tone(title)
        return 1 if t == "hawkish" else -1 if t == "dovish" else 0
    picked = [i for i in range(len(theme.lines))
              if (theme.key, i) in LINE_WHEN and LINE_WHEN[(theme.key, i)].search(title)]
    if not picked and theme.key in DEFAULT_LINE:
        picked = [DEFAULT_LINE[theme.key]]
    dirs = {_moves_for(theme, i, code) for i in picked} - {0}
    return dirs.pop() if len(dirs) == 1 else 0


# --------------------------------------------------------------------------
# Watch-only currencies: feeds, themes, matching
# --------------------------------------------------------------------------

#: Verified from GitHub's runners on 15 Dec 2026 (probe/outlook.py).
WATCH_FEEDS: tuple[Feed, ...] = (
    Feed("central bank", "SNB", None, "https://www.snb.ch/public/en/rss/news"),
    Feed("central bank", "SNB", None, "https://www.snb.ch/public/en/rss/pressrel"),
    Feed("central bank", "SNB", None, "https://www.snb.ch/public/en/rss/speeches"),
    Feed("market news", "SCMP", None, "https://www.scmp.com/rss/92/feed"),
    Feed("market news", "Straits Times", None,
         "https://www.straitstimes.com/news/business/rss.xml"),
    Feed("market news", "Business Times", None,
         "https://www.businesstimes.com.sg/rss/top-stories"),
)

#: SNB press items that are housekeeping (its banknote-paper company,
#: the data-portal notices) on top of the shared ROUTINE words.
SNB_ROUTINE = _rx(r"\blandqart\b|\btakeover\b|data portal|monetary policy data|"
                  r"\bannual report\b|\bgeneral meeting\b|\bdividend")

BEAT = _rx(r"\bbeat|\btops?\b|\btopped\b|stronger than|better than|\brises?\b|\brose\b|"
           r"\bjumps?\b|\baccelerat|\bhotter|\bsurg|\bexpand|\bpicks? up|\brebound")
MISS = _rx(r"\bmiss|weaker than|worse than|\bfalls?\b|\bfell\b|\bdrops?\b|\bslump|"
           r"\bslow|\bcool|\bcontract|\bdisappoint|\bdecline|\bshrink|\bdeflation")
JOBLESS = _rx(r"unemployment|jobless")


def econ_direction(title: str) -> int:
    b, m = bool(BEAT.search(title)), bool(MISS.search(title))
    if b == m:
        return 0
    d = 1 if b else -1
    return -d if JOBLESS.search(title) else d


@dataclass(frozen=True)
class WatchLine:
    cond: str
    d: int
    why: str


@dataclass(frozen=True)
class WatchTheme:
    key: str
    name: str
    code: str
    trigger: re.Pattern
    lines: tuple[WatchLine, ...]
    needs: re.Pattern | None = None
    reader: str = "econ"        # how a headline's direction is read

    def direction(self, title: str) -> int:
        if self.reader == "fixed_down":
            return -1
        if self.reader == "tone":
            if NEGATIVE_RATES.search(title):
                return -1
            t = tone(title)
            return 1 if t == "hawkish" else -1 if t == "dovish" else 0
        if self.reader == "pboc":
            if _rx(r"\bcut|\beas(e|es|ing)\b|\bstimulus|\binject|\bliquidity|\bloosen"
                   ).search(title):
                return -1
            if _rx(r"\btighten|\bdefend|\bsupport (for )?the yuan|\bcurb|\bstabili[sz]"
                   ).search(title):
                return 1
            return 0
        if self.reader == "fix":
            if _rx(r"stronger than expected|\bstrongest").search(title):
                return 1
            if _rx(r"weaker than expected|\bweakest").search(title):
                return -1
            return 0
        if self.reader == "mas":
            if _rx(r"\btighten|\bsteep|\bappreciat|\bstrengthen|\braise").search(title):
                return 1
            if _rx(r"\beas(e|es|ing)\b|\bflatt|\bloosen|\breduc\w* .{0,20}slope|\bweaken"
                   ).search(title):
                return -1
            return 0
        return econ_direction(title)


_ECON = (r"cpi|inflation|gdp|kof|unemployment|jobless|pmi|retail sales|"
         r"industrial (output|production)|exports?|imports?|trade|ppi|"
         r"home prices|property|factory|nodx|non-oil domestic exports")

WATCH_THEMES: tuple[WatchTheme, ...] = (
    WatchTheme("snb", "Swiss National Bank", "CHF",
               _rx(r"\bsnb\b|swiss national bank|\bschlegel\b"),
               (WatchLine("Hawkish (hike, tighten)", 1, "Higher expected rates attract money."),
                WatchLine("Dovish (cut, negative rates)", -1,
                          "Lower or negative rates push money away.")),
               reader="tone"),
    WatchTheme("snb_intervention", "SNB intervention", "CHF",
               _rx(r"\binterven\w*|sell(ing)? francs|(foreign )?currency purchases|"
                   r"fx purchases"),
               (WatchLine("If the SNB sells francs or says it will", -1,
                          "Direct franc selling caps the currency."),),
               needs=_rx(r"\bsnb\b|swiss|\bfranc"), reader="fixed_down"),
    WatchTheme("swiss_economy", "Swiss economy", "CHF",
               _rx(rf"\b(swiss|switzerland)('s)?\b.{{0,40}}\b({_ECON})\b"),
               (WatchLine("If Swiss data beats", 1, "Stronger data, firmer franc."),
                WatchLine("If Swiss data misses", -1, "Weaker data, softer franc."))),
    WatchTheme("pboc", "People's Bank of China", "CNH",
               _rx(r"\bpbo?c\b|people'?s bank of china|loan prime rate|\blpr\b|\brrr\b|"
                   r"reserve requirement"),
               (WatchLine("If the PBoC cuts or eases", -1, "Cheaper money weighs on the yuan."),
                WatchLine("If the PBoC tightens or defends the yuan", 1,
                          "Support for the currency.")),
               reader="pboc"),
    WatchTheme("yuan_fix", "Yuan fixing surprise", "CNH",
               _rx(r"\bfixing\b|\bmidpoint\b|reference rate"),
               (WatchLine("If the fixing is stronger than expected", 1,
                          "A signal the PBoC wants a firmer yuan."),
                WatchLine("If the fixing is weaker than expected", -1,
                          "A signal it will tolerate a softer yuan.")),
               needs=_rx(r"(stronger|weaker) than expected|\bstrongest\b|\bweakest\b"),
               reader="fix"),
    WatchTheme("china_economy", "China economy", "CNH",
               _rx(rf"\b(china|chinese)('s)?\b.{{0,40}}\b({_ECON})\b"),
               (WatchLine("If Chinese data beats", 1, "Growth supports the yuan."),
                WatchLine("If Chinese data misses", -1, "Weak growth weighs on the yuan."))),
    WatchTheme("mas", "Monetary Authority of Singapore", "SGD",
               _rx(r"monetary authority of singapore|(?-i:\bMAS\b)|s\$neer|policy band|\bslope\b"),
               (WatchLine("If MAS tightens or steepens the slope", 1,
                          "Faster appreciation is the policy."),
                WatchLine("If MAS eases or flattens the slope", -1,
                          "Slower appreciation is the policy.")),
               needs=_rx(r"singapore|(?-i:\bMAS\b)|s\$"), reader="mas"),
    WatchTheme("sg_economy", "Singapore economy", "SGD",
               _rx(rf"\bsingapore('s)?\b.{{0,40}}\b({_ECON})\b"),
               (WatchLine("If Singapore data beats", 1, "Stronger data, firmer SGD."),
                WatchLine("If Singapore data misses", -1, "Weaker data, softer SGD."))),
)

#: Existing global themes that also move a watch-only currency:
#: (theme key, line index, currency, direction).
EXTENSIONS: tuple[tuple[str, int, str, int], ...] = (
    ("china", 0, "CNH", 1),
    ("china", 1, "CNH", -1),
    ("tariffs", 0, "CNH", -1),
    ("riskoff", 0, "CHF", 1),
)

WATCH_COUNTRY = {
    "CHF": _rx(r"\bswiss\b|switzerland|\bfranc\b|\bzurich\b|(?-i:\bSNB\b|\bCHF\b)"),
    "CNH": _rx(r"\bchina\b|\bchinese\b|\bbeijing\b|\byuan\b|renminbi|"
               r"(?-i:\bPBO?C\b|\bCNH\b|\bCNY\b)"),
    "SGD": _rx(r"singapore|(?-i:\bMAS\b|\bSGD\b)|s\$"),
}


@dataclass(frozen=True)
class Lit:
    """One lit theme on one card, with the direction it points."""
    key: str
    name: str
    code: str
    direction: int
    count: int
    newest: datetime
    headlines: tuple[Item, ...]
    lines: tuple[tuple[str, str], ...]    # ("If … → CHF ▲", why)


def _arrow(d: int) -> str:
    return "▲" if d > 0 else "▼"


def _ext_lines(key: str, code: str) -> tuple[tuple[str, str], ...]:
    theme = BY_KEY[key]
    out = []
    for k, i, c, d in EXTENSIONS:
        if k == key and c == code:
            ln = theme.lines[i]
            out.append((f"{ln.cond} → {code} {_arrow(d)}", ln.why))
    return tuple(out)


def _ext_direction(key: str, code: str, title: str) -> int:
    theme = BY_KEY[key]
    picked = [i for i in range(len(theme.lines))
              if (key, i) in LINE_WHEN and LINE_WHEN[(key, i)].search(title)]
    if not picked and key in DEFAULT_LINE:
        picked = [DEFAULT_LINE[key]]
    dirs = {d for k, i, c, d in EXTENSIONS if k == key and c == code and i in picked}
    return dirs.pop() if len(dirs) == 1 else 0


def _sign(x: int) -> int:
    return (x > 0) - (x < 0)


def watch_match(items: list[Item], now: datetime) -> dict[str, list[Lit]]:
    """Lit themes for CHF, CNH and SGD, newest first. Same rules as the
    seven: headline first, routine ignored, one story one count, the
    same fading window."""
    now = now.astimezone(UTC)
    since = now - ev.window(now)
    stories: dict[tuple[str, str], dict[str, tuple[Item, int]]] = {}
    themes = {t.key: t for t in WATCH_THEMES}

    def hit(key: str, code: str, item: Item, d: int) -> None:
        bucket = stories.setdefault((key, code), {})
        k = ev._story_key(item.title)
        if k not in bucket or item.when > bucket[k][0].when:
            bucket[k] = (item, d)

    for item in items:
        title = item.title
        if item.when is None or not title or item.when > now + ev.FUTURE_SLACK \
                or item.when < since:
            continue
        snb_feed = item.feed is not None and item.feed.who == "SNB"
        if snb_feed:
            if ROUTINE.search(title) or SNB_ROUTINE.search(title):
                continue
            t = themes["snb"]
            hit("snb", "CHF", item, t.direction(title))
            if themes["snb_intervention"].trigger.search(title):
                hit("snb_intervention", "CHF", item, -1)
            continue
        is_fixing = themes["yuan_fix"].trigger.search(title)
        for t in WATCH_THEMES:
            if t.key == "yuan_fix":
                pass                      # surprise fixings pass the routine filter
            elif ROUTINE_ANYWHERE.search(title):
                continue
            if t.key == "pboc" and is_fixing:
                continue                  # a fixing is not policy news
            if not t.trigger.search(title):
                continue
            if t.needs is not None and not t.needs.search(title):
                continue
            hit(t.key, t.code, item, t.direction(title))
        if ROUTINE_ANYWHERE.search(title):
            continue
        relevant = (bool(countries_in(title)) or bool(MAJOR_MARKET.search(title))
                    or any(rx.search(title) for rx in WATCH_COUNTRY.values()))
        if not relevant:
            continue
        for key, code in sorted({(k, c) for k, _i, c, _d in EXTENSIONS}):
            theme = BY_KEY[key]
            if theme.trigger is not None and theme.trigger.search(title):
                hit(key, code, item, _ext_direction(key, code, title))

    out: dict[str, list[Lit]] = {c: [] for c in WATCH}
    for (key, code), bucket in stories.items():
        got = sorted(bucket.values(), key=lambda x: x[0].when, reverse=True)
        total = _sign(sum(d for _i, d in got))
        if key in themes:
            t = themes[key]
            lines = tuple((f"{ln.cond} → {code} {_arrow(ln.d)}", ln.why) for ln in t.lines)
            name = t.name
        else:
            lines = _ext_lines(key, code)
            name = BY_KEY[key].name
        out[code].append(Lit(key, name, code, total, len(got), got[0][0].when,
                             tuple(i for i, _d in got[:ev.MAX_HEADLINES]), lines))
    for code in out:
        out[code].sort(key=lambda lt: (lt.newest, lt.count), reverse=True)
    return out


def scored_news(items: list[Item], now: datetime) -> dict[str, list[Lit]]:
    """Every lit theme on the seven cards with its direction — the same
    matching as Events in play (`events._themes_for`), without the
    three-theme display cap."""
    now = now.astimezone(UTC)
    since = now - ev.window(now)
    stories: dict[tuple[str, str], dict[str, tuple[Item, int]]] = {}
    for item in items:
        if item.when is None or not item.title or item.when > now + ev.FUTURE_SLACK \
                or item.when < since:
            continue
        for theme, ccy in ev._themes_for(item):
            bucket = stories.setdefault((theme.key, ccy.value), {})
            k = ev._story_key(item.title)
            if k not in bucket or item.when > bucket[k][0].when:
                bucket[k] = (item, headline_direction(theme, ccy.value, item.title))
    out: dict[str, list[Lit]] = {c.value: [] for c in Currency.all()}
    for (key, code), bucket in stories.items():
        got = sorted(bucket.values(), key=lambda x: x[0].when, reverse=True)
        out[code].append(Lit(key, BY_KEY[key].name, code,
                             _sign(sum(d for _i, d in got)), len(got), got[0][0].when,
                             tuple(i for i, _d in got[:ev.MAX_HEADLINES]), ()))
    return out


# --------------------------------------------------------------------------
# The calendar for the watch-only currencies (the seven come parsed)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Release:
    code: str
    title: str
    when: datetime
    impact: int
    forecast: float | None
    previous: float | None
    forecast_text: str = ""
    previous_text: str = ""


_NUM = re.compile(r"-?\d+(\.\d+)?")


def _num(raw) -> float | None:
    m = _NUM.search(str(raw or "").replace(",", ""))
    return float(m.group()) if m else None


def watch_releases(body: str) -> list[Release]:
    """CHF and China (CNY → CNH) releases of medium or high impact."""
    try:
        rows = json.loads(body or "")
    except ValueError:
        return []
    if not isinstance(rows, list):
        return []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        country = str(r.get("country", "")).upper()
        code = {"CHF": "CHF", "CNY": "CNH"}.get(country)
        impact = {"high": 3, "medium": 2}.get(str(r.get("impact", "")).lower(), 0)
        if code is None or impact < 2:
            continue
        try:
            when = datetime.fromisoformat(str(r.get("date", "")))
        except ValueError:
            continue
        out.append(Release(code, str(r.get("title", "")).strip(), when, impact,
                           _num(r.get("forecast")), _num(r.get("previous")),
                           str(r.get("forecast") or ""), str(r.get("previous") or "")))
    return out


def expectation(title: str, forecast: float | None, previous: float | None) -> int:
    """Forecast against previous: +1 better, −1 worse, 0 no clear change.

    A data release needs a gap of at least half its clear-surprise
    distance (surprise.py) — a CPI forecast 0.05 above previous is noise.
    A rate decision counts any expected change. Speeches and statements
    have no numbers and give nothing.
    """
    if forecast is None or previous is None:
        return 0
    entry = lookup(title)
    if entry is None:
        return 0
    gap = forecast - previous
    if entry.kind is Kind.POLICY:
        return _sign(round(gap, 6))
    if entry.kind is not Kind.DATA or entry.higher_bullish is None:
        return 0
    thr = threshold(title)
    if thr is None or abs(gap) < thr / 2 - 1e-9:
        return 0
    return 1 if (gap > 0) == entry.higher_bullish else -1


def watch_ifs(title: str, code: str) -> tuple[str, str] | None:
    entry = lookup(title)
    if entry is None:
        return None
    if entry.kind is Kind.POLICY:
        return (f"Higher rate or a tougher message than expected → {code} ▲",
                f"Lower rate or a softer message than expected → {code} ▼")
    if entry.kind is Kind.TONE:
        return (f"Hawkish (hints at higher rates) → {code} ▲",
                f"Dovish (hints at cuts) → {code} ▼")
    if entry.kind is Kind.DATA and entry.higher_bullish is not None:
        up = "Above" if entry.higher_bullish else "Below"
        down = "Below" if entry.higher_bullish else "Above"
        return (f"{up} forecast → usually {code} ▲", f"{down} forecast → usually {code} ▼")
    return None


# --------------------------------------------------------------------------
# The outlook
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Signal:
    name: str           # "News" | "Expectation" | "Bias" | "Risk mood"
    direction: int
    text: str


@dataclass(frozen=True)
class Outlook:
    code: str
    lean: int                      # +1, −1, 0
    label: str                     # "Might lean higher", "Two-way risk", ...
    kind: str                      # "lean" | "two-way" | "one" | "none"
    agree: str                     # "2 of 3 signals agree" or ""
    signals: tuple[Signal, ...]
    release: str                   # "German Prelim CPI m/m · Wed 15:00" or ""
    ifs: tuple[str, str] | None
    window: str                    # "to Thu 07:47" / "to the end of Monday"
    note: str = ""
    record: str = ""


def _news_signal(lits: list[Lit]) -> Signal:
    pointed = [lt for lt in lits if lt.direction]
    total = _sign(sum(lt.direction for lt in pointed))
    if not pointed:
        text = "no lean in today's headlines" if lits else "no theme lit"
        return Signal("News", 0, text)
    parts = [f"{lt.name} {_arrow(lt.direction)} ({lt.count} "
             f"{'story' if lt.count == 1 else 'stories'})" for lt in pointed[:3]]
    if total == 0:
        return Signal("News", 0, "split — " + "; ".join(parts))
    return Signal("News", total, "; ".join(parts))


def _fmt_release(title: str, when: datetime, f_txt: str, p_txt: str) -> str:
    return (f"{title} · {to_manila(when).strftime('%a %H:%M')}"
            + (f" — forecast {f_txt} vs previous {p_txt}" if f_txt and p_txt else ""))


def build(code: str, now: datetime, lits: list[Lit], *,
          release: tuple | None,           # (title, when, forecast, previous, f_txt, p_txt)
          ifs: tuple[str, str] | None,
          score: int | None, risk_label: str | None,
          calendar_missing: bool = False) -> Outlook:
    end = window_end(now)
    m = to_manila(now)
    window = ("to the end of Monday" if m.weekday() in (4, 5, 6)
              else f"to {to_manila(end).strftime('%a %H:%M')}")
    signals = [_news_signal(lits)]

    rel_text = ""
    if release is not None:
        title, when, f, p, f_txt, p_txt = release
        d = expectation(title, f, p)
        rel_text = f"{title} · {to_manila(when).strftime('%a %H:%M')}"
        detail = _fmt_release(title, when, f_txt, p_txt)
        signals.append(Signal("Expectation", d,
                              detail if d else f"{detail} — no clear change expected"))
    else:
        signals.append(Signal("Expectation", 0,
                              "nothing high or medium on the calendar in the window"))
    if score is not None:
        d = 1 if score >= 2 else -1 if score <= -2 else 0
        signals.append(Signal("Bias", d, f"board score {score:+d}"))
    elif code == "CHF":
        d = {"Risk-off": 1, "Risk-on": -1}.get(risk_label or "", 0)
        text = ("risk-off favours the franc" if d > 0 else
                "risk-on usually weakens the franc" if d < 0 else
                f"{(risk_label or 'unavailable').lower()} — no haven lead")
        signals.append(Signal("Risk mood", d, text))

    ups = sum(1 for s in signals if s.direction > 0)
    downs = sum(1 for s in signals if s.direction < 0)
    n = len(signals)
    if ups and downs:
        lean, label, kind, agree = 0, "Two-way risk", "two-way", f"{ups} up, {downs} down"
    elif max(ups, downs) >= 2:
        lean = 1 if ups else -1
        label = "Might lean higher" if ups else "Might lean lower"
        kind, agree = "lean", f"{max(ups, downs)} of {n} signals agree"
    elif ups or downs:
        one = next(s for s in signals if s.direction)
        lean, kind, agree = 0, "one", ""
        label = f"No clear lean — only {one.name.lower()} points " \
                f"{'up' if one.direction > 0 else 'down'}"
    else:
        lean, label, kind, agree = 0, "No outlook — nothing scheduled and no news lean", \
            "none", ""
    note = ""
    if calendar_missing:
        note = ("Monday's calendar isn't published yet — this outlook rests on "
                "the news until it is.")
    elif code == "SGD":
        note = "Singapore has no releases on the calendar — news only."
    return Outlook(code, lean, label, kind, agree, tuple(signals), rel_text,
                   ifs if release is not None else None, window, note)


def _aware(t: datetime) -> datetime:
    """Feed times carry an offset; a naive time is taken as UTC (as
    week.to_manila does)."""
    return t if t.tzinfo is not None else t.replace(tzinfo=UTC)


def next_release(candidates: list, now: datetime) -> object | None:
    """The first medium- or high-impact item strictly inside the window."""
    end = window_end(now)
    inside = [c for c in candidates if now < _aware(c.when) <= end]
    return min(inside, key=lambda c: _aware(c.when)) if inside else None


# --------------------------------------------------------------------------
# Archive and grading
# --------------------------------------------------------------------------

def archive(outlooks: dict[str, Outlook], now: datetime) -> dict:
    return {
        "generated_at": now.astimezone(UTC).isoformat(),
        "window_end": window_end(now).astimezone(UTC).isoformat(),
        "note": "Outlooks — display only, never scored; graded on ECB fixes",
        "cards": {code: {"lean": o.lean, "label": o.label, "kind": o.kind,
                         "signals": {s.name: s.direction for s in o.signals}}
                  for code, o in outlooks.items()},
    }


def _fix_time(d: date) -> datetime:
    """When the ECB's reference rates for day `d` exist: about 14:15 CET."""
    return datetime.combine(d, time(13, 15), UTC)


@dataclass
class Record:
    right: int = 0
    wrong: int = 0
    flat: int = 0
    pending: int = 0

    @property
    def graded(self) -> int:
        return self.right + self.wrong


def grade(archives: list[dict], days: list[date],
          moves: dict[str, list[float]]) -> dict[str, Record]:
    """Each archived lean against the strength move from the last ECB fix
    before it was made to the first fix after its window ended."""
    out: dict[str, Record] = {}
    for a in archives:
        try:
            made = datetime.fromisoformat(a["generated_at"])
            end = datetime.fromisoformat(a["window_end"])
            cards = a["cards"]
        except (KeyError, TypeError, ValueError):
            continue
        before = [i for i, d in enumerate(days) if _fix_time(d) <= made]
        after = [i for i, d in enumerate(days) if _fix_time(d) >= end]
        for code, c in cards.items():
            lean = c.get("lean", 0) if isinstance(c, dict) else 0
            if lean not in (1, -1):
                continue
            rec = out.setdefault(code, Record())
            if not before or not after or code not in moves:
                rec.pending += 1
                continue
            total = sum(moves[code][before[-1] + 1: after[0] + 1])
            if abs(total) <= GRADE_MOVE:
                rec.flat += 1
            elif (total > 0) == (lean > 0):
                rec.right += 1
            else:
                rec.wrong += 1
    return out


def record_line(code: str, records: dict[str, Record]) -> str:
    total = Record()
    for r in records.values():
        total.right += r.right
        total.wrong += r.wrong
    if total.graded < RECORD_FROM:
        return (f"Track record: {total.graded} graded so far — shown once "
                f"{RECORD_FROM} are in.")
    mine = records.get(code, Record())
    pct = round(100 * total.right / total.graded)
    line = f"Track record: {total.right} of {total.graded} right ({pct}%) across all cards"
    if mine.graded:
        line += f" · {code} {mine.right} of {mine.graded}"
    return line
