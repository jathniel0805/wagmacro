"""Pairs monitor and risk mood: how prices are behaving against the board.

DISPLAY ONLY. Nothing here is scored, and nothing here changes a score.

The trading day
---------------
FX days run 17:00 to 17:00 New York time, Sunday evening to Friday
evening. "Today" for every instrument is its move since the close of the
previous trading day. An instrument that has not traded yet in the
current day (the S&P 500 during Asia, say) shows its LAST SESSION's move
instead, and says so. Over the weekend Bitcoin, which keeps trading,
shows its move since Friday's close.

Status of a pair
----------------
    Board expects   base score − quote score: +2 or more = up,
                    −2 or less = down, otherwise no view
    Flat            today's move is under a quarter of the pair's usual
                    daily range (average of the last 20 full days)
    In line         moved the way the board expects, by more than flat
    Against         moved the other way, by more than flat
    No view         the scores are too close, or a side is not scored
                    (CHF, until it has an outlook)

Gold and silver are judged from the USD score alone (a weak dollar
usually lifts metals). Oil has no view: its moves are about supply as
much as mood.

Risk mood
---------
Seven signals, each risk-on, risk-off or neutral (thresholds below).
Five or more one way sets the mood; anything less is "mixed" — the panel
never forces a call. Oil is shown beside them but never counted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from ..ingest.prices import BY_CODE, INSTRUMENTS, Bar, Prices

UTC = timezone.utc
HOUR = timedelta(hours=1)

FLAT_SHARE = 0.25
RANGE_DAYS = 20
VIEW_GAP = 2

#: (on at or above, off at or below) for each signal, in its own unit.
STOCKS_PCT = 0.4
VIX_POINTS = 1.0
YIELD_POINTS = 0.05
GOLD_PCT = 0.7
COPPER_PCT = 0.7
BTC_PCT = 2.0
HAVEN_PCT = 0.3
MOOD_AT = 5
SIGNALS = 7


def _ny():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


def day_start(t: datetime) -> datetime:
    """The 17:00 New York that opened the trading day containing `t`.

    Saturday 17:00 is not a day start, so the weekend belongs to Friday's
    day and a weekend move is measured from Friday's close.
    """
    ny = t.astimezone(_ny())
    d = ny.date()
    start = datetime.combine(d, time(17), _ny())
    if ny < start:
        d -= timedelta(days=1)
    while d.weekday() == 5:
        d -= timedelta(days=1)
    return datetime.combine(d, time(17), _ny()).astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Move:
    code: str
    price: float | None
    change: float | None        # price units
    pct: float | None
    live: bool                  # True = today, False = last session
    session_pct: float | None
    usual: float | None         # usual daily range, price units
    day_pos: float | None       # 0..1 within today's range
    source: str
    note: str = ""

    @property
    def flat(self) -> bool:
        if self.change is None:
            return False
        if self.usual:
            return abs(self.change) < FLAT_SHARE * self.usual
        return abs(self.pct or 0.0) < 0.05


def _close_before(bars: tuple[Bar, ...], when: datetime) -> float | None:
    """The close of the last bar that ENDED at or before `when`."""
    ref = None
    for b in bars:
        if b.t + HOUR <= when:
            ref = b.close
        else:
            break
    return ref


def usual_range(bars: tuple[Bar, ...], before: datetime) -> float | None:
    days: dict[datetime, list[Bar]] = {}
    for b in bars:
        if b.t < before:
            days.setdefault(day_start(b.t), []).append(b)
    full = [v for _, v in sorted(days.items()) if len(v) >= 6][-RANGE_DAYS:]
    if len(full) < 5:
        return None
    return sum(max(b.high for b in v) - min(b.low for b in v) for v in full) / len(full)


def move(p: Prices, now: datetime, session_start: datetime | None) -> Move:
    if p.source == "ecb" and len(p.daily) >= 2:
        (_, prev), (_, last) = p.daily[-2], p.daily[-1]
        return Move(p.code, last, last - prev, (last / prev - 1) * 100, False,
                    None, None, None, "ecb", p.note)
    if not p.bars:
        return Move(p.code, None, None, None, False, None, None, None,
                    p.source, p.note)
    if p.source == "coingecko":
        return Move(p.code, p.bars[-1].close, None, None, True, None, None,
                    None, "coingecko", p.note)
    bars = p.bars
    last = bars[-1]
    start = day_start(last.t)
    ref = _close_before(bars, start)
    live = start == day_start(now)
    change = pct = None
    if ref:
        change = last.close - ref
        pct = (last.close / ref - 1) * 100
    today = [b for b in bars if b.t >= start]
    hi, lo = max(b.high for b in today), min(b.low for b in today)
    pos = (last.close - lo) / (hi - lo) if hi > lo else 0.5
    s_pct = None
    if live and session_start is not None and last.t + HOUR > session_start:
        s_ref = _close_before(bars, session_start)
        if s_ref:
            s_pct = (last.close / s_ref - 1) * 100
    return Move(p.code, last.close, change, pct, live, s_pct,
                usual_range(bars, start), max(0.0, min(1.0, pos)), p.source,
                p.note)


# --------------------------------------------------------------------------
# What the board expects, and how the pair is doing against it
# --------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Row:
    move: Move
    expects: int            # +1 up, −1 down, 0 no view
    why: str                # "EUR +3 vs USD −2", "CHF not scored yet"
    status: str             # "against" | "in line" | "flat" | "no view" | "no data"
    stretch: float          # today's move ÷ usual range, for ordering


def expectation(code: str, scores: dict[str, int]) -> tuple[int, str]:
    inst = BY_CODE[code]
    if inst.kind == "fx":
        b, q = code[:3], code[3:]
        missing = [c for c in (b, q) if c not in scores]
        if missing:
            return 0, f"{missing[0]} not scored yet"
        gap = scores[b] - scores[q]
        why = f"{b} {scores[b]:+d} vs {q} {scores[q]:+d}"
        if gap >= VIEW_GAP:
            return 1, why
        if gap <= -VIEW_GAP:
            return -1, why
        return 0, f"{why} — too close to call"
    if inst.kind == "metal" and "USD" in scores:
        usd = scores["USD"]
        if usd <= -VIEW_GAP:
            return 1, f"USD {usd:+d} — a weak dollar usually lifts metals"
        if usd >= VIEW_GAP:
            return -1, f"USD {usd:+d} — a strong dollar usually weighs on metals"
        return 0, f"USD {usd:+d} — no clear dollar lead"
    return 0, "supply as much as mood — no view"


def row(m: Move, scores: dict[str, int]) -> Row:
    exp, why = expectation(m.code, scores)
    stretch = abs(m.change) / m.usual if (m.change is not None and m.usual) else 0.0
    if m.change is None:
        status = "no data"
    elif exp == 0:
        status = "no view"
    elif m.flat:
        status = "flat"
    elif (m.change > 0) == (exp > 0):
        status = "in line"
    else:
        status = "against"
    return Row(m, exp, why, status, stretch)


def strength(moves: dict[str, Move]) -> dict[str, float]:
    """Each currency's average % move across its seven pairs today."""
    total: dict[str, list[float]] = {}
    for inst in INSTRUMENTS:
        m = moves.get(inst.code)
        # Yahoo rows only: an ECB fallback is a different (daily) clock.
        if inst.kind != "fx" or m is None or m.pct is None or m.source != "yahoo":
            continue
        b, q = inst.code[:3], inst.code[3:]
        total.setdefault(b, []).append(m.pct)
        total.setdefault(q, []).append(-m.pct)
    return {c: sum(v) / len(v) for c, v in total.items() if len(v) >= 4}


# --------------------------------------------------------------------------
# Risk mood
# --------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Signal:
    key: str
    name: str
    value: str          # "−1.2%", "24.6 ▲+3.1"
    vote: int           # +1 risk-on, −1 risk-off, 0 neutral, None-ish = 0
    reading: str        # "risk-off", "fear rising", "no signal", "no data"
    counted: bool = True


@dataclass(frozen=True, slots=True)
class Mood:
    label: str          # "Risk-on" | "Risk-off" | "Mixed"
    on: int
    off: int
    signals: tuple[Signal, ...]
    sentence: str


def _vote(x: float | None, at: float, up_is_on: bool) -> int:
    if x is None:
        return 0
    if x >= at:
        return 1 if up_is_on else -1
    if x <= -at:
        return -1 if up_is_on else 1
    return 0


def _pct(x: float | None) -> str:
    if x is None:
        return "—"
    out = f"{x:+.1f}%"
    if not any(ch in "123456789" for ch in out):
        return out.lstrip("+-")
    return out.replace("-", "−")


_PHRASE = {
    ("stocks", -1): "stocks down", ("stocks", 1): "stocks up",
    ("vix", -1): "fear rising", ("vix", 1): "fear easing",
    ("yield", -1): "money into bonds", ("yield", 1): "yields rising",
    ("gold", -1): "gold bid", ("gold", 1): "gold sold",
    ("copper", -1): "copper falling", ("copper", 1): "copper rising",
    ("btc", -1): "Bitcoin down", ("btc", 1): "Bitcoin up",
    ("havens", -1): "JPY and CHF bid", ("havens", 1): "AUD and NZD bid",
}


def mood(moves: dict[str, Move], strong: dict[str, float],
         weekend: bool = False) -> Mood:
    def m(code):
        return moves.get(code)

    stocks = [m(c).pct for c in ("SPX", "NIKKEI", "DAX")
              if m(c) is not None and m(c).pct is not None]
    stocks_avg = sum(stocks) / len(stocks) if stocks else None
    vix, tny = m("VIX"), m("US10Y")
    gold, copper, btc = m("XAUUSD"), m("COPPER"), m("BTCUSD")
    havens = None
    if all(c in strong for c in ("JPY", "CHF", "AUD", "NZD")):
        havens = (strong["JPY"] + strong["CHF"]) / 2 - (strong["AUD"] + strong["NZD"]) / 2

    def sig(key, name, value, vote, words, have=True):
        reading = "no data" if not have else (
            words[0] if vote == 1 else words[1] if vote == -1 else "no signal")
        return Signal(key, name, value, vote if have else 0, reading)

    v_stocks = _vote(stocks_avg, STOCKS_PCT, True)
    v_vix = _vote(vix.change if vix else None, VIX_POINTS, False)
    v_tny = _vote(tny.change if tny else None, YIELD_POINTS, True)
    v_gold = _vote(gold.pct if gold else None, GOLD_PCT, False)
    v_cop = _vote(copper.pct if copper else None, COPPER_PCT, True)
    v_btc = _vote(btc.pct if btc else None, BTC_PCT, True)
    v_hav = _vote(havens, HAVEN_PCT, False)

    idx = " · ".join(_pct(m(c).pct if m(c) else None) for c in ("SPX", "NIKKEI", "DAX"))
    vix_v = "—" if not vix or vix.price is None else (
        f"{vix.price:.1f}" + ("" if vix.change is None else
                              f" {'▲' if vix.change >= 0 else '▼'}{abs(vix.change):.1f}"))
    tny_v = "—" if not tny or tny.price is None else (
        f"{tny.price:.2f}%" + ("" if tny.change is None else
                               f" {'▲' if tny.change >= 0 else '▼'}{abs(tny.change):.2f}"))
    signals = (
        sig("stocks", "S&P 500 · NIKKEI · DAX", idx, v_stocks,
            ("risk-on", "risk-off"), stocks_avg is not None),
        sig("vix", "VIX", vix_v, v_vix, ("fear easing", "fear rising"),
            bool(vix and vix.change is not None)),
        sig("yield", "US 10-YEAR", tny_v, v_tny, ("yields rising", "money into bonds"),
            bool(tny and tny.change is not None)),
        sig("gold", "GOLD", _pct(gold.pct if gold else None), v_gold,
            ("gold sold", "haven demand"), bool(gold and gold.pct is not None)),
        sig("copper", "COPPER", _pct(copper.pct if copper else None), v_cop,
            ("growth holding", "growth worry"), bool(copper and copper.pct is not None)),
        sig("btc", "BITCOIN", _pct(btc.pct if btc else None), v_btc,
            ("risk appetite", "appetite fading"), bool(btc and btc.pct is not None)),
        sig("havens", "JPY & CHF vs AUD & NZD",
            "—" if havens is None else f"{havens:+.2f}%".replace("-", "−"), v_hav,
            ("havens sold", "havens bid"), havens is not None),
    )
    on = sum(1 for s in signals if s.vote == 1)
    off = sum(1 for s in signals if s.vote == -1)
    label = "Risk-off" if off >= MOOD_AT else "Risk-on" if on >= MOOD_AT else "Mixed"

    if label == "Mixed":
        sentence = (f"Signals are split — {off} risk-off, {on} risk-on, "
                    f"{SIGNALS - on - off} neutral or missing. No clear risk mood; "
                    "let each currency's own news lead.")
    else:
        want = -1 if label == "Risk-off" else 1
        parts = [_PHRASE[(s.key, want)] for s in signals if s.vote == want]
        lead = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]
        lead = lead[0].upper() + lead[1:]
        if label == "Risk-off":
            sentence = (f"{lead}: the usual risk-off picture, which favours JPY "
                        "and CHF over AUD and NZD.")
            if v_cop == 1:
                sentence += (" Copper holding up says it may be a scare rather "
                             "than a growth worry.")
        else:
            sentence = (f"{lead}: the usual risk-on picture, which favours AUD, "
                        "NZD and CAD over JPY and CHF.")
    if weekend:
        sentence += (" Markets are shut: readings are Friday's close, and "
                     "Bitcoin shows the weekend so far.")
    return Mood(label, on, off, signals, sentence)
