"""Probe: can GitHub's servers read the market prices the next parts need?

A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

Part 2 (linked currencies) and Part 3 (pairs monitor, risk mood) need
prices the board has never read before. Before any of it is built, this
asks each candidate source, from GitHub's own runners:

  1. ECB       Daily euro reference rates for the ten currencies (the
               Chinese yuan as CNY). Feeds the linked-currency numbers
               and the next-day grading. Same host as the EUR yield.
  2. YAHOO     Hourly bars for all 39 instruments — 28 pairs, gold,
               silver, WTI, Brent, S&P 500, Nikkei, DAX, VIX, US
               10-year, copper and Bitcoin.
  3. STOOQ     The same 39 as latest quotes — a second source, both as
               a backup and to cross-check Yahoo's numbers.
  4. COINGECKO Bitcoin, which trades through the weekend.

For each: did it answer, did the parser read a price, how fresh is it,
and do two sources agree on the same instrument? Free sources only —
fine for testing; none of them licenses use on a paid website.

Run:  python -m wagmacro.probe.markets
It always exits 0: a failed probe is a finding, not a broken build.
"""

from __future__ import annotations

import csv
import io
import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

UTC = timezone.utc
_UA = "Mozilla/5.0 (compatible; wagmacro/1.1; research)"
_TIMEOUT = 25
_PAUSE = 0.4

MAJORS = ("USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD")

# The usual market quoting order: the first currency in this list is
# the base. Gives EURUSD, GBPJPY, AUDNZD, NZDCAD, CADJPY, CHFJPY ...
_ORDER = ("EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY")


def pairs() -> tuple[str, ...]:
    """Every cross of the seven majors (21) plus the seven CHF pairs."""
    out = []
    ccys = MAJORS + ("CHF",)
    for i, a in enumerate(ccys):
        for b in ccys[i + 1:]:
            base, quote = sorted((a, b), key=_ORDER.index)
            out.append(base + quote)
    return tuple(sorted(out))


@dataclass(frozen=True)
class Instrument:
    code: str          # what the board will call it
    yahoo: str
    stooq: str
    kind: str          # "fx" | "spot" | "future" | "index" | "yield" | "crypto"


def instruments() -> tuple[Instrument, ...]:
    fx = tuple(Instrument(p, f"{p}=X", p.lower(), "fx") for p in pairs())
    other = (
        Instrument("XAUUSD", "GC=F", "xauusd", "spot"),
        Instrument("XAGUSD", "SI=F", "xagusd", "spot"),
        Instrument("WTI", "CL=F", "cl.f", "future"),
        Instrument("BRENT", "BZ=F", "cb.f", "future"),
        Instrument("SPX", "^GSPC", "^spx", "index"),
        Instrument("NIKKEI", "^N225", "^nkx", "index"),
        Instrument("DAX", "^GDAXI", "^dax", "index"),
        Instrument("VIX", "^VIX", "vi.f", "index"),
        Instrument("US10Y", "^TNX", "10usy.b", "yield"),
        Instrument("COPPER", "HG=F", "hg.f", "future"),
        Instrument("BTCUSD", "BTC-USD", "btcusd", "crypto"),
    )
    return fx + other


ECB_CCYS = ("USD", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY", "SGD")


def ecb_url(today: date, days: int = 130) -> str:
    start = (today - timedelta(days=days)).isoformat()
    return ("https://data-api.ecb.europa.eu/service/data/EXR/D."
            f"{'+'.join(ECB_CCYS)}.EUR.SP00.A?startPeriod={start}&format=csvdata")


def yahoo_url(sym: str) -> str:
    from urllib.parse import quote
    return (f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym)}"
            "?range=5d&interval=60m")


def stooq_url(sym: str) -> str:
    from urllib.parse import quote
    return f"https://stooq.com/q/l/?s={quote(sym)}&f=sd2t2ohlcv&h&e=csv"


COINGECKO = ("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin"
             "&vs_currencies=usd&include_24hr_change=true"
             "&include_last_updated_at=true")


# --------------------------------------------------------------------------
# Pure parsers — tested offline in tests/test_probe_markets.py
# --------------------------------------------------------------------------

def parse_ecb(text: str) -> dict[str, list[tuple[date, float]]]:
    """{currency: [(day, units per 1 EUR), ...]} oldest first, by column NAME."""
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
        i_c, i_d, i_v = (header.index("CURRENCY"), header.index("TIME_PERIOD"),
                         header.index("OBS_VALUE"))
    except (StopIteration, ValueError):
        return {}
    out: dict[str, list[tuple[date, float]]] = {}
    for row in reader:
        if len(row) <= max(i_c, i_d, i_v):
            continue
        try:
            day, value = date.fromisoformat(row[i_d].strip()), float(row[i_v])
        except ValueError:
            continue
        out.setdefault(row[i_c].strip(), []).append((day, value))
    for series in out.values():
        series.sort()
    return out


def usd_per(series: dict[str, list[tuple[date, float]]],
            ccy: str) -> dict[date, float]:
    """USD value of one unit of `ccy` per day, from the per-EUR rates."""
    usd = dict(series.get("USD", ()))
    if ccy == "EUR":
        return usd
    other = dict(series.get(ccy, ()))
    return {d: usd[d] / v for d, v in other.items() if d in usd and v}


def correlation(a: dict[date, float], b: dict[date, float],
                days: int = 20) -> float | None:
    """Correlation of daily log changes over the last `days` common days."""
    common = sorted(set(a) & set(b))[-(days + 1):]
    if len(common) < days + 1:
        return None
    ra = [math.log(a[y] / a[x]) for x, y in zip(common, common[1:])]
    rb = [math.log(b[y] / b[x]) for x, y in zip(common, common[1:])]
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra)
    vb = sum((y - mb) ** 2 for y in rb)
    if va <= 0 or vb <= 0:
        return None
    return cov / math.sqrt(va * vb)


@dataclass(frozen=True)
class Quote:
    price: float
    when: datetime        # UTC
    bars: int = 0


def parse_yahoo(text: str) -> Quote | None:
    try:
        res = json.loads(text)["chart"]["result"][0]
        stamps = res.get("timestamp") or []
        closes = res["indicators"]["quote"][0].get("close") or []
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    good = [(t, c) for t, c in zip(stamps, closes) if c is not None]
    if not good:
        return None
    t, c = good[-1]
    return Quote(float(c), datetime.fromtimestamp(t, UTC), len(good))


def parse_stooq(text: str) -> Quote | None:
    """Stooq's time is Warsaw local; converted with the zone database."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return None
    r = rows[0]
    try:
        price = float(r["Close"])
        stamp = datetime.fromisoformat(f"{r['Date']}T{r['Time']}")
    except (KeyError, ValueError, TypeError):
        return None
    try:
        from zoneinfo import ZoneInfo
        stamp = stamp.replace(tzinfo=ZoneInfo("Europe/Warsaw")).astimezone(UTC)
    except Exception:                                       # noqa: BLE001
        stamp = stamp.replace(tzinfo=UTC) - timedelta(hours=1)
    return Quote(price, stamp)


def parse_coingecko(text: str) -> Quote | None:
    try:
        b = json.loads(text)["bitcoin"]
        return Quote(float(b["usd"]),
                     datetime.fromtimestamp(int(b["last_updated_at"]), UTC))
    except (ValueError, KeyError, TypeError):
        return None


def freshness(q: Quote | None, now: datetime) -> str:
    if q is None:
        return "none"
    hours = (now - q.when).total_seconds() / 3600
    return "live" if hours <= 3 else "today" if hours <= 24 else "old"


#: How far two sources may differ before they "disagree". Yahoo's gold,
#: silver and copper are futures, so a spot quote sits a little apart.
TOLERANCE = {"fx": 0.003, "spot": 0.02, "future": 0.02, "index": 0.01,
             "yield": 0.03, "crypto": 0.01}


def agree(kind: str, a: float, b: float) -> bool:
    return abs(a - b) / max(abs(a), abs(b)) <= TOLERANCE[kind]


def verdict(found: int, total: int, fresh: int) -> str:
    """PASS: nearly everything read and mostly current. Else PARTIAL/FAIL."""
    if total == 0 or found == 0:
        return "FAIL"
    if found >= 0.9 * total and fresh >= 0.8 * found:
        return "PASS"
    return "PARTIAL"


# --------------------------------------------------------------------------
# Fetch and report
# --------------------------------------------------------------------------

def get(url: str) -> tuple[int, str, str]:
    """(status, body, note). Never raises."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA,
                                                   "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), ""
    except urllib.error.HTTPError as exc:
        return exc.code, "", f"HTTP {exc.code}"
    except Exception as exc:                                # noqa: BLE001
        return 0, "", f"{type(exc).__name__}: {exc}"


def _line(char: str = "-") -> None:
    print(char * 78)


def report(now: datetime) -> None:
    _line("=")
    print(f"MARKETS PROBE — {now:%Y-%m-%d %H:%M} UTC  (from this runner)")
    _line("=")

    # 1. ECB ---------------------------------------------------------------
    print("\n1. ECB daily reference rates")
    status, body, note = get(ecb_url(now.date()))
    series = parse_ecb(body) if status == 200 else {}
    print(f"   status {status} {note}  {len(body):,} bytes")
    for ccy in ECB_CCYS:
        s = series.get(ccy, [])
        tail = f"newest {s[-1][0]} = {s[-1][1]}" if s else "NOTHING READ"
        print(f"   {ccy}: {len(s):3d} days  {tail}")
    ok_days = [len(series.get(c, [])) for c in ECB_CCYS]
    newest = max((s[-1][0] for s in series.values() if s), default=None)
    ecb_ok = bool(series) and min(ok_days) >= 60 and newest is not None \
        and (now.date() - newest).days <= 4
    if series:
        print("   Sanity — 20-day correlations from these rates "
              "(expect AUD/NZD high +, EUR/CHF +, EUR vs USDJPY weak):")
        for a, b in (("AUD", "NZD"), ("EUR", "CHF"), ("EUR", "GBP"),
                     ("AUD", "CNY"), ("SGD", "CNY"), ("JPY", "CHF")):
            c = correlation(usd_per(series, a), usd_per(series, b))
            print(f"     {a}USD vs {b}USD: "
                  f"{'n/a' if c is None else f'{c:+.2f}'}")
    print(f"   ECB VERDICT: {'PASS' if ecb_ok else 'FAIL'}")

    # 2 and 3. Yahoo and Stooq ------------------------------------------------
    results: dict[str, dict[str, Quote | None]] = {"yahoo": {}, "stooq": {}}
    notes: dict[str, dict[str, str]] = {"yahoo": {}, "stooq": {}}
    insts = instruments()
    for src, url_of, parse in (("yahoo", yahoo_url, parse_yahoo),
                               ("stooq", stooq_url, parse_stooq)):
        print(f"\n{'2' if src == 'yahoo' else '3'}. {src.upper()} — "
              f"{len(insts)} instruments")
        for inst in insts:
            sym = inst.yahoo if src == "yahoo" else inst.stooq
            status, body, note = get(url_of(sym))
            q = parse(body) if status == 200 else None
            results[src][inst.code] = q
            notes[src][inst.code] = note or ("" if q else "answered, nothing parsed")
            fr = freshness(q, now)
            shown = (f"{q.price:<12.6g} {fr:5s} {q.when:%a %H:%M} UTC"
                     + (f"  {q.bars} bars" if q.bars else "")) if q else \
                f"--  {notes[src][inst.code][:60]}"
            print(f"   {inst.code:8s} {sym:10s} {status:3d}  {shown}")
            time.sleep(_PAUSE)

    # 4. CoinGecko --------------------------------------------------------------
    print("\n4. COINGECKO — Bitcoin")
    status, body, note = get(COINGECKO)
    cg = parse_coingecko(body) if status == 200 else None
    print(f"   status {status} {note}  "
          + (f"{cg.price:.2f}  {freshness(cg, now)}  {cg.when:%a %H:%M} UTC"
             if cg else "nothing parsed"))

    # Cross-check ---------------------------------------------------------------
    print("\nCROSS-CHECK — Yahoo vs Stooq on the same instrument")
    agreed = disagreed = 0
    for inst in insts:
        a, b = results["yahoo"][inst.code], results["stooq"][inst.code]
        if a and b:
            ok = agree(inst.kind, a.price, b.price)
            agreed += ok
            disagreed += not ok
            if not ok:
                print(f"   DISAGREE {inst.code}: yahoo {a.price:g} "
                      f"vs stooq {b.price:g}")
    print(f"   agree {agreed}, disagree {disagreed}")

    # Verdicts ---------------------------------------------------------------
    _line("=")
    print("SUMMARY")
    print(f"   ECB rates      : {'PASS' if ecb_ok else 'FAIL'}")
    for src in ("yahoo", "stooq"):
        qs = results[src]
        found = sum(1 for q in qs.values() if q)
        fresh = sum(1 for q in qs.values() if freshness(q, now) in ("live", "today"))
        missing = [c for c, q in qs.items() if not q]
        print(f"   {src:14s} : {verdict(found, len(qs), fresh)}  "
              f"read {found}/{len(qs)}, current {fresh}"
              + (f"  missing: {' '.join(missing)}" if missing else ""))
    print(f"   coingecko      : {'PASS' if cg else 'FAIL'}")
    _line("=")


def main() -> int:
    try:
        report(datetime.now(UTC))
    except Exception as exc:                                # noqa: BLE001
        print(f"PROBE CRASHED: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
