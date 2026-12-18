"""Probe: the data for the Quant part of the score, and what it would say today.

A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

The Quant part (proposed, 18 Dec 2026) is Momentum (−2..+2) plus Risk
beta (−1..+1). Before any scoring code changes, this checks from
GitHub's runners:

  1. ECB rates     the same daily rates the links use — enough history
                   for 63 trading days of momentum and 60 days of beta?
  2. S&P 500, VIX  daily closes for about six months, from two sources:
                   Yahoo (already used for the pairs monitor) and FRED
                   (the St. Louis Fed's public data), so there is a backup.
  3. TODAY'S VALUES  each currency's 3-month momentum, its risk beta, the
                   daily risk regime, and the Quant score the proposed
                   rules would give — so the thresholds are judged on
                   real numbers before they are written into the score.

Run:  python -m wagmacro.probe.quant
It always exits 0: a failed probe is a finding, not a broken build.
"""

from __future__ import annotations

import csv
import io
import json
import math
from datetime import date, datetime, timezone

UTC = timezone.utc

MOMENTUM_DAYS = 63
BETA_DAYS = 60
MOM_1, MOM_2 = 1.0, 2.0          # % strength change for ±1 and ±2
BETA_AT = 0.05                   # |beta| that makes a currency haven- or risk-type
SCORED = ("USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD")

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=6mo&interval=1d"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}"


# --------------------------------------------------------------------------
# Pure helpers — tested offline in tests/test_probe_quant.py
# --------------------------------------------------------------------------

def parse_yahoo_daily(text: str) -> dict[date, float]:
    try:
        res = json.loads(text)["chart"]["result"][0]
        ts = res.get("timestamp") or []
        cl = res["indicators"]["quote"][0].get("close") or []
    except (ValueError, KeyError, IndexError, TypeError):
        return {}
    return {datetime.fromtimestamp(int(t), UTC).date(): float(c)
            for t, c in zip(ts, cl) if t is not None and c is not None and c > 0}


def parse_fred(text: str) -> dict[date, float]:
    """FRED CSV: a date column and a value column; '.' marks a holiday."""
    out = {}
    rows = list(csv.reader(io.StringIO(text)))
    for row in rows[1:]:
        if len(row) < 2:
            continue
        try:
            out[date.fromisoformat(row[0].strip())] = float(row[1])
        except ValueError:
            continue
    return out


def momentum_pct(moves: list[float], days: int = MOMENTUM_DAYS) -> float | None:
    """Total strength change over the last `days`, in % (from log moves)."""
    if len(moves) < days:
        return None
    return (math.exp(sum(moves[-days:])) - 1) * 100


def momentum_score(pct: float | None) -> int:
    if pct is None:
        return 0
    if pct >= MOM_2:
        return 2
    if pct >= MOM_1:
        return 1
    if pct <= -MOM_2:
        return -2
    if pct <= -MOM_1:
        return -1
    return 0


def beta(ccy: dict[date, float], market: dict[date, float],
         days: int = BETA_DAYS) -> float | None:
    """Slope of the currency's daily strength move on the market's daily
    % move, over the last `days` dates both have."""
    common = sorted(set(ccy) & set(market))[-days:]
    if len(common) < days // 2:
        return None
    xs = [market[d] for d in common]
    ys = [ccy[d] for d in common]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    vx = sum((x - mx) ** 2 for x in xs)
    if vx <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx


def daily_returns(closes: dict[date, float]) -> dict[date, float]:
    days = sorted(closes)
    return {b: math.log(closes[b] / closes[a]) for a, b in zip(days, days[1:])}


def regime(vix: float | None, spx_5d_pct: float | None) -> str:
    """Daily risk regime: risk-off, risk-on or neutral."""
    if vix is None or spx_5d_pct is None:
        return "neutral"
    if vix >= 20 or spx_5d_pct <= -2.0:
        return "risk-off"
    if vix <= 15 and spx_5d_pct >= 1.0:
        return "risk-on"
    return "neutral"


def beta_score(b: float | None, reg: str) -> int:
    if b is None or reg == "neutral" or abs(b) < BETA_AT:
        return 0
    haven = b < 0
    if reg == "risk-off":
        return 1 if haven else -1
    return -1 if haven else 1


# --------------------------------------------------------------------------
# Fetch and report
# --------------------------------------------------------------------------

def report(now: datetime) -> None:
    from ..explain import links
    from ..ingest import fx_rates, news

    print("=" * 78)
    print(f"QUANT PROBE — {now:%Y-%m-%d %H:%M} UTC  (from this runner)")
    print("=" * 78)

    print("\n1. ECB RATES")
    series, stamp = fx_rates.fetch(now)
    days, moves = links.strength(links.usd_values(series, fx_rates.ECB_CODE)) \
        if series else ([], {})
    print(f"   {stamp.detail}")
    print(f"   strength days available: {len(days)} "
          f"(momentum needs {MOMENTUM_DAYS}, beta {BETA_DAYS})")

    print("\n2. S&P 500 AND VIX, DAILY")
    got: dict[str, dict[date, float]] = {}
    for name, ysym, fsym in (("SPX", "%5EGSPC", "SP500"), ("VIX", "%5EVIX", "VIXCLS")):
        for src, url, parse in (("yahoo", YAHOO.format(ysym), parse_yahoo_daily),
                                ("fred", FRED.format(fsym), parse_fred)):
            status, body = news._get(url)
            data = parse(body.decode("utf-8", "replace")) if status == 200 else {}
            newest = max(data) if data else None
            print(f"   {name:4s} {src:6s} status {status:3d}  {len(data):4d} days"
                  f"  newest {newest}  last {data[newest] if newest else '-'}")
            if data and name not in got:
                got[name] = data

    print("\n3. WHAT THE PROPOSED RULES WOULD SAY TODAY")
    spx, vix = got.get("SPX", {}), got.get("VIX", {})
    spx_days = sorted(spx)
    spx_5d = ((spx[spx_days[-1]] / spx[spx_days[-6]] - 1) * 100
              if len(spx_days) >= 6 else None)
    vix_last = vix[max(vix)] if vix else None
    reg = regime(vix_last, spx_5d)
    print(f"   VIX {vix_last}  S&P 5-day {spx_5d if spx_5d is None else round(spx_5d, 2)}%"
          f"  -> regime: {reg}")
    mkt = daily_returns(spx)
    print(f"   {'CCY':4s} {'3m mom %':>9s} {'mom':>4s} {'beta':>7s} {'beta pt':>8s} {'QUANT':>6s}")
    for c in SCORED + ("CHF", "CNH", "SGD"):
        if c not in moves:
            print(f"   {c:4s} no ECB data")
            continue
        mom = momentum_pct(moves[c])
        by_day = dict(zip(days, moves[c]))
        b = beta(by_day, mkt)
        ms, bs = momentum_score(mom), beta_score(b, reg)
        tag = "" if c in SCORED else "  (not scored)"
        print(f"   {c:4s} {'-' if mom is None else f'{mom:+.2f}':>9s} {ms:+4d} "
              f"{'-' if b is None else f'{b:+.3f}':>7s} {bs:+8d} {ms + bs:+6d}{tag}")
    print("=" * 78)


def main() -> int:
    try:
        report(datetime.now(UTC))
    except Exception as exc:                                # noqa: BLE001
        print(f"PROBE CRASHED: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
