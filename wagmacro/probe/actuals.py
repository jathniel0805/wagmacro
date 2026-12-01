"""Probe: can biquote.io supply the ACTUAL results our calendar lacks?

PHASE 2, STEP 1 — A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

The ForexFactory feed gives forecast and previous but never the actual,
so the board cannot say whether a release beat or missed. biquote.io
publishes a free, keyless calendar that claims to carry actuals. Before
anything is wired to it, this answers four questions from GitHub's own
servers — the only place that matters, since FRED looked fine from
everywhere except there:

  1. REACH     Does biquote answer a GitHub runner at all?
  2. COVERAGE  Does it carry high/medium events for all seven currencies?
  3. ACTUALS   For releases already out this week, is the actual filled?
               (Run it again the next day: anything still empty a day
               after its release is a source too slow to use.)
  4. MATCHING  Can each ForexFactory event be paired with a biquote one?
               Names differ between feeds, so pairing is by currency and
               release minute first, and name only to choose between
               releases sharing a minute (CPI m/m and y/y at 08:30).

The forecasts of each matched pair are printed side by side. Two feeds
disagreeing on the forecast for the same release would mean the match
is wrong, or one feed is — either way, worth knowing before trusting it.

Run:  python -m wagmacro.probe.actuals
It always exits 0: a failed probe is a finding, not a broken build.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..core.config import SOURCE_URLS
from ..core.types import Currency
from ..ingest import calendar as cal
from ..ingest import transport

BASE = "https://biquote.io/api/calendar"
_UA = {"User-Agent": "Mozilla/5.0 (compatible; wagmacro/1.1; research)",
       "Accept": "application/json"}
_TIMEOUT = 30

#: Two releases more than this far apart are not the same release.
MATCH_WINDOW = timedelta(minutes=2)
#: A release is only expected to carry its actual this long after the
#: scheduled time. Anything younger is not counted against the source.
GRACE = timedelta(minutes=30)

OURS = {c.value for c in Currency.all()}


# --------------------------------------------------------------------------
# Fetch
# --------------------------------------------------------------------------

@dataclass
class Fetched:
    url: str
    status: int
    seconds: float
    body: bytes
    note: str = ""


def get(url: str) -> Fetched:
    """Never raises; every failure comes back as a status and a note."""
    start = time.monotonic()
    try:
        req = urllib.request.Request(url, headers=_UA)
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            body = resp.read()
            return Fetched(url, resp.status, time.monotonic() - start, body,
                           resp.headers.get("Content-Type", ""))
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read()[:400]
        except Exception:                                   # noqa: BLE001
            pass
        return Fetched(url, exc.code, time.monotonic() - start, body,
                       f"HTTP error {exc.code}")
    except Exception as exc:                                # noqa: BLE001
        return Fetched(url, 0, time.monotonic() - start, b"",
                       f"{type(exc).__name__}: {exc}")


def as_list(fetched: Fetched) -> list[dict] | None:
    """The JSON array, or None. Accepts a bare list or {"data": [...]}."""
    try:
        data = json.loads(fetched.body.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(data, dict):
        for key in ("data", "events", "items", "results"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    return data if isinstance(data, list) else None


# --------------------------------------------------------------------------
# Pure analysis — tested offline in tests/test_probe.py
# --------------------------------------------------------------------------

def parse_time(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


_UNIT = [(r"m/m", " mom "), (r"y/y", " yoy "), (r"q/q", " qoq "),
         (r"3m/y", " 3my ")]
_STOP = {"the", "of", "and", "s", "a", "index", "rate", "change"}


def tokens(name: str) -> set[str]:
    low = name.lower()
    for pat, rep in _UNIT:
        low = low.replace(pat, rep)
    low = (low.replace("month-over-month", " mom ")
              .replace("year-over-year", " yoy ")
              .replace("quarter-over-quarter", " qoq ")
              .replace("non-farm", "nonfarm"))
    return {t for t in re.split(r"[^a-z0-9]+", low) if t and t not in _STOP}


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


@dataclass
class Match:
    ff: cal.EventReading
    bq: dict | None
    candidates: int          # biquote events in the same currency and minute
    score: float             # name similarity of the chosen candidate


def match(ff_events: list[cal.EventReading], bq_events: list[dict]) -> list[Match]:
    """Pair each FF event with the biquote event of the same currency and
    minute; among several, the closest name. A biquote event is used once."""
    pool: list[tuple[datetime, dict]] = []
    for e in bq_events:
        when = parse_time(e.get("time"))
        if when is not None:
            pool.append((when, e))
    used: set[int] = set()
    out: list[Match] = []
    for f in sorted(ff_events, key=lambda x: x.when):
        fw = f.when if f.when.tzinfo else f.when.replace(tzinfo=timezone.utc)
        near = [(i, e) for i, (w, e) in enumerate(pool)
                if i not in used
                and str(e.get("currency", "")).upper() == f.currency.value
                and abs(w - fw) <= MATCH_WINDOW]
        if not near:
            out.append(Match(f, None, 0, 0.0))
            continue
        scored = sorted(((similarity(f.title, str(e.get("name", ""))), i, e)
                         for i, e in near), key=lambda t: -t[0])
        best_score, best_i, best = scored[0]
        used.add(best_i)
        out.append(Match(f, best, len(near), best_score))
    return out


def has_actual(e: dict | None) -> bool:
    return e is not None and e.get("actual") not in (None, "")


def importance(e: dict) -> str:
    return str(e.get("importance", "")).lower()


def has_figures(e: cal.EventReading) -> bool:
    """Speeches, statements and minutes have no number, so no actual can
    ever exist for them — they must not count against a source."""
    return bool(e.forecast_text or e.previous_text)


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def _line(char: str = "-") -> None:
    print(char * 74)


def report(now: datetime) -> None:
    _line("=")
    print("ACTUALS PROBE — biquote.io, seen from this GitHub runner")
    print(f"run at {now:%Y-%m-%d %H:%M} UTC "
          f"({(now + timedelta(hours=8)):%a %d %b %H:%M} Manila)")
    _line("=")

    # 1. REACH --------------------------------------------------------------
    print("\n1. REACH")
    main = get(BASE)
    print(f"   GET {main.url}")
    print(f"   status {main.status}  {len(main.body):,} bytes  "
          f"{main.seconds:.1f}s  {main.note}")
    events = as_list(main)
    if events is None:
        print("   NOT A JSON LIST. First 400 bytes:")
        print("   " + main.body[:400].decode("utf-8", errors="replace"))
        print("\nRESULT: FAIL — biquote did not return usable data to GitHub.")
        return
    print(f"   {len(events)} events")
    if events:
        print(f"   fields on first event: {sorted(events[0].keys())}")
        times = [t for t in (parse_time(e.get("time")) for e in events) if t]
        if times:
            print(f"   window {min(times):%a %d %b %H:%M} → "
                  f"{max(times):%a %d %b %H:%M} UTC")

    for extra in (f"{BASE}/countries",
                  f"{BASE}?countries=US,EU,GB,JP,AU,CA,NZ&importance=high"):
        f = get(extra)
        lst = as_list(f)
        print(f"   GET {extra.replace(BASE, '…')}  → status {f.status}, "
              f"{len(lst) if lst is not None else 'not a list'}"
              f"{'' if lst is not None else ' — ' + f.body[:120].decode('utf-8', 'replace')}")

    # 2. COVERAGE -----------------------------------------------------------
    print("\n2. COVERAGE — high / medium events per currency in biquote's window")
    by_cur: dict[str, list[dict]] = {}
    for e in events:
        by_cur.setdefault(str(e.get("currency", "")).upper(), []).append(e)
    print(f"   {'':5}{'high':>6}{'medium':>8}{'released':>10}{'with actual':>13}")
    total_rel = total_act = 0
    for cur in sorted(OURS):
        evs = [e for e in by_cur.get(cur, []) if importance(e) in ("high", "medium")]
        rel = [e for e in evs if (parse_time(e.get("time")) or now) <= now - GRACE]
        act = [e for e in rel if has_actual(e)]
        total_rel += len(rel)
        total_act += len(act)
        hi = sum(importance(e) == "high" for e in evs)
        print(f"   {cur:5}{hi:>6}{len(evs) - hi:>8}{len(rel):>10}{len(act):>13}")
    others = sorted(k for k in by_cur if k not in OURS)
    print(f"   other currencies present: {', '.join(others) or 'none'}")

    # 3. ACTUALS ------------------------------------------------------------
    print("\n3. ACTUALS — high/medium events released 30+ minutes ago, ours only")
    if total_rel:
        print(f"   actual filled on {total_act} of {total_rel} "
              f"({total_act / total_rel:.0%})")
    else:
        print("   nothing released yet in the window")
    missing = [e for cur in OURS for e in by_cur.get(cur, [])
               if importance(e) in ("high", "medium")
               and (parse_time(e.get("time")) or now) <= now - GRACE
               and not has_actual(e)]
    for e in sorted(missing, key=lambda e: str(e.get("time")))[:15]:
        t = parse_time(e.get("time"))
        age = (now - t).total_seconds() / 3600 if t else 0
        print(f"   still empty: {e.get('currency')} {e.get('name')}  "
              f"({age:.0f}h after release)")

    # 4. MATCHING -----------------------------------------------------------
    print("\n4. MATCHING — this week's ForexFactory high/medium events")
    ff_raw = transport.fetch("calendar", SOURCE_URLS["calendar"])
    ff = [e for e in cal.parse(ff_raw) if e.impact >= 2]
    print(f"   ForexFactory feed: {len(ff)} high/medium events "
          f"(stamp ok={ff_raw.stamp.ok})")
    pairs = match(ff, events)
    matched = [m for m in pairs if m.bq is not None]
    data = [m for m in pairs if has_figures(m.ff)]
    data_matched = [m for m in data if m.bq is not None]
    released = [m for m in data
                if (m.ff.when if m.ff.when.tzinfo
                    else m.ff.when.replace(tzinfo=timezone.utc)) <= now - GRACE]
    rel_with = [m for m in released if has_actual(m.bq)]
    print(f"   matched {len(matched)} of {len(pairs)} overall; "
          f"{len(data_matched)} of {len(data)} that carry figures "
          f"(speeches and statements have none)")
    print(f"   released 30+ min ago with figures: {len(released)}, "
          f"of which {len(rel_with)} have an actual in biquote")
    shared = sum(1 for m in matched if m.candidates > 1)
    weak = [m for m in matched if m.score < 0.25]
    print(f"   {shared} shared a minute with another release; "
          f"{len(weak)} matched on a weak name score (<0.25) — check below")

    print("\n   when (UTC)   cur  ForexFactory title           → biquote name"
          "                     ff fcst | bq fcst | bq actual")
    for m in pairs:
        w = m.ff.when if m.ff.when.tzinfo else m.ff.when.replace(tzinfo=timezone.utc)
        w = w.astimezone(timezone.utc)
        if m.bq is None:
            print(f"   {w:%a %H:%M}  {m.ff.currency.value}  {m.ff.title[:28]:28} "
                  f"→ (NO MATCH)")
            continue
        flag = " ?" if m.score < 0.25 else ""
        print(f"   {w:%a %H:%M}  {m.ff.currency.value}  {m.ff.title[:28]:28} "
              f"→ {str(m.bq.get('name', ''))[:32]:32}{flag} "
              f"{m.ff.forecast_text or '—':>7} | "
              f"{str(m.bq.get('forecast')) if m.bq.get('forecast') is not None else '—':>7} | "
              f"{str(m.bq.get('actual')) if has_actual(m.bq) else '—'}")

    # 5. HISTORY (for validating the calendar score later) -------------------
    print("\n5. HISTORY — one series' past prints, for later back-testing")
    hist_target = next((m.bq for m in matched
                        if m.ff.currency is Currency.USD and "cpi" in m.ff.title.lower()),
                       matched[0].bq if matched else None)
    if hist_target and hist_target.get("eventId"):
        url = f"{BASE}/{hist_target['eventId']}/history"
        h = get(url)
        lst = as_list(h)
        print(f"   GET …/{hist_target['eventId']}/history  ({hist_target.get('name')})"
              f"  → status {h.status}, "
              f"{len(lst) if lst is not None else 'not a list'}")
        if lst:
            for row in lst[:3]:
                print(f"   {json.dumps(row)[:160]}")
    else:
        print("   no matched event with an eventId to try")

    # Raw samples, so the field formats can be read directly.
    print("\n6. RAW SAMPLES")
    sample = [e for e in events if str(e.get("currency", "")).upper() in OURS
              and importance(e) == "high"][:2]
    for e in sample or events[:2]:
        print("   " + json.dumps(e)[:400])

    # Verdict ------------------------------------------------------------------
    _line()
    ok_reach = main.status == 200
    ok_cov = all(by_cur.get(c) for c in OURS)
    ok_act = total_rel == 0 or total_act / total_rel >= 0.8
    ok_match = len(data) == 0 or len(data_matched) / len(data) >= 0.8
    print(f"REACH {'PASS' if ok_reach else 'FAIL'}  ·  "
          f"COVERAGE {'PASS' if ok_cov else 'FAIL'}  ·  "
          f"ACTUALS {'PASS' if ok_act else 'CHECK'}  ·  "
          f"MATCHING {'PASS' if ok_match else 'CHECK'}")
    _line()


def main() -> int:
    try:
        report(datetime.now(timezone.utc))
    except Exception as exc:                                 # noqa: BLE001
        print(f"\nPROBE CRASHED: {type(exc).__name__}: {exc}")
        import traceback
        traceback.print_exc()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
