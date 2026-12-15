"""Hourly prices for the pairs monitor and the risk-mood panel.

Source: Yahoo Finance's chart endpoint, one request per instrument,
one month of hourly bars. Verified from GitHub's runners on 15 Dec 2026
(probe/markets.py): 39 of 39 instruments read, all current, and the FX
prices within 0.32% of the ECB's reference rates a day apart.

READ THIS BEFORE RELYING ON IT
  * Yahoo is UNOFFICIAL. It can block a runner or change without
    notice, and its terms do not allow use on a paid website. Fine for
    testing; before subscriptions it must be replaced by a licensed
    feed. Everything that reads prices goes through `fetch()`, so the
    swap is this one module.
  * Gold, silver, oil and copper are FUTURES (COMEX/NYMEX/ICE), not the
    spot price a broker quotes. Moves match; the level sits a little
    apart. The page labels them.

Fallbacks when Yahoo fails for an instrument:
  * the 28 pairs   -> the ECB's last two daily fixes (delayed, labelled)
  * Bitcoin        -> CoinGecko
  * everything else -> shown as unavailable

DISPLAY ONLY. Nothing read here reaches a score.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.parse import quote

UTC = timezone.utc
_UA = "Mozilla/5.0 (compatible; wagmacro/1.1; research)"
_TIMEOUT = 20
_WORKERS = 6

#: The usual market quoting order: the first in this list is the base.
_ORDER = ("EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY")
MAJORS = ("USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD")


def pairs() -> tuple[str, ...]:
    """The 21 crosses of the seven majors plus the seven CHF pairs."""
    out = []
    ccys = MAJORS + ("CHF",)
    for i, a in enumerate(ccys):
        for b in ccys[i + 1:]:
            base, quote_ = sorted((a, b), key=_ORDER.index)
            out.append(base + quote_)
    return tuple(sorted(out))


@dataclass(frozen=True, slots=True)
class Instrument:
    code: str
    name: str
    yahoo: str
    kind: str          # fx | metal | energy | index | vol | yield | crypto | copper
    decimals: int


def _fx(p: str) -> Instrument:
    return Instrument(p, p, f"{p}=X", "fx", 3 if p.endswith("JPY") else 5)


INSTRUMENTS: tuple[Instrument, ...] = tuple(_fx(p) for p in pairs()) + (
    Instrument("XAUUSD", "Gold · futures", "GC=F", "metal", 2),
    Instrument("XAGUSD", "Silver · futures", "SI=F", "metal", 3),
    Instrument("WTI", "WTI oil · futures", "CL=F", "energy", 2),
    Instrument("BRENT", "Brent oil · futures", "BZ=F", "energy", 2),
    Instrument("SPX", "S&P 500", "^GSPC", "index", 1),
    Instrument("NIKKEI", "Nikkei 225", "^N225", "index", 0),
    Instrument("DAX", "DAX", "^GDAXI", "index", 0),
    Instrument("VIX", "VIX", "^VIX", "vol", 2),
    Instrument("US10Y", "US 10-year yield", "^TNX", "yield", 3),
    Instrument("COPPER", "Copper · futures", "HG=F", "copper", 3),
    Instrument("BTCUSD", "Bitcoin", "BTC-USD", "crypto", 0),
)
BY_CODE = {i.code: i for i in INSTRUMENTS}


@dataclass(frozen=True, slots=True)
class Bar:
    t: datetime        # bar start, UTC
    high: float
    low: float
    close: float


@dataclass(frozen=True, slots=True)
class Prices:
    code: str
    bars: tuple[Bar, ...]          # hourly, oldest first; may be empty
    source: str                    # "yahoo" | "ecb" | "coingecko" | ""
    note: str = ""                 # why a fallback or nothing was used
    daily: tuple[tuple[date, float], ...] = ()   # ECB fallback only


def yahoo_url(sym: str) -> str:
    return (f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym)}"
            "?range=1mo&interval=60m")


COINGECKO = ("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin"
             "&vs_currencies=usd&include_last_updated_at=true")


def parse_yahoo(text: str) -> tuple[Bar, ...]:
    """Hourly bars with every field present; anything else is skipped."""
    try:
        res = json.loads(text)["chart"]["result"][0]
        ts = res.get("timestamp") or []
        q = res["indicators"]["quote"][0]
        hi, lo, cl = q.get("high") or [], q.get("low") or [], q.get("close") or []
    except (ValueError, KeyError, IndexError, TypeError):
        return ()
    out = []
    for t, h, l_, c in zip(ts, hi, lo, cl):
        if None in (t, h, l_, c) or c <= 0 or h < l_:
            continue
        out.append(Bar(datetime.fromtimestamp(int(t), UTC), float(h), float(l_),
                       float(c)))
    out.sort(key=lambda b: b.t)
    return tuple(out)


def parse_coingecko(text: str) -> Bar | None:
    try:
        b = json.loads(text)["bitcoin"]
        price = float(b["usd"])
        when = datetime.fromtimestamp(int(b["last_updated_at"]), UTC)
    except (ValueError, KeyError, TypeError):
        return None
    return Bar(when, price, price, price)


def _get(url: str) -> tuple[int, str]:
    """(status, body). Never raises. One retry on a dropped connection
    or a 429/5xx; a 4xx is an answer and is not retried."""
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _UA})
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            if attempt == 1 and (exc.code == 429 or exc.code >= 500):
                time.sleep(2)
                continue
            return exc.code, ""
        except Exception:                                   # noqa: BLE001
            if attempt == 1:
                time.sleep(2)
                continue
            return 0, ""
    return 0, ""


def _ecb_pair(code: str, fx: dict) -> tuple[tuple[date, float], ...]:
    """A pair's daily fixes from the ECB per-EUR series.

    The ECB quotes every currency per 1 EUR, so BASEQUOTE = quote/base.
    """
    base, quote_ = code[:3], code[3:]
    b = None if base == "EUR" else dict(fx.get(base, ()))
    q = None if quote_ == "EUR" else dict(fx.get(quote_, ()))
    if (b is not None and not b) or (q is not None and not q):
        return ()
    keys = [set(x) for x in (b, q) if x is not None]
    out = []
    for d in sorted(set.intersection(*keys)):
        bv = 1.0 if b is None else b[d]
        qv = 1.0 if q is None else q[d]
        if bv > 0 and qv > 0:
            out.append((d, qv / bv))
    return tuple(out)


def fetch(fx_series: dict | None = None, get=_get) -> dict[str, Prices]:
    """Every instrument, in parallel. Never raises."""
    def one(inst: Instrument) -> Prices:
        status, body = get(yahoo_url(inst.yahoo))
        bars = parse_yahoo(body) if status == 200 else ()
        if bars:
            return Prices(inst.code, bars, "yahoo")
        why = f"Yahoo {'HTTP ' + str(status) if status else 'unreachable'}" \
            if status != 200 else "Yahoo answered with no prices"
        if inst.kind == "fx" and fx_series:
            daily = _ecb_pair(inst.code, fx_series)
            if len(daily) >= 2:
                return Prices(inst.code, (), "ecb", f"{why}; ECB daily fix", daily)
        if inst.code == "BTCUSD":
            s2, b2 = get(COINGECKO)
            bar = parse_coingecko(b2) if s2 == 200 else None
            if bar:
                return Prices(inst.code, (bar,), "coingecko", f"{why}; CoinGecko")
        return Prices(inst.code, (), "", why)

    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        got = list(pool.map(one, INSTRUMENTS))
    return {p.code: p for p in got}
