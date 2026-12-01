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

V2 (after the first run on 1 Dec 2026). The first run found:
  * The default reply stops at exactly 200 events — Monday to Wednesday
    morning — so late-week releases never arrived. V2 asks for our
    countries only, one day at a time, after testing which date format
    the API honours.
  * Matching by currency alone paired the EUROZONE CPI with ITALY's,
    released the same minute. V2 matches by country too: ForexFactory
    names national releases ("German Prelim CPI"), everything else in
    EUR is the eurozone.
  * biquote's forecasts are not the market consensus (eurozone CPI:
    biquote 3.6%, consensus and ForexFactory 3.8%). Only the ACTUAL is
    wanted from it, so v2 ends with a check-list of released actuals to
    verify against the official publishers by hand.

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

#: The countries whose releases move our seven currencies. EUR needs the
#: big four members as well as the eurozone itself.
COUNTRIES = "US,EU,DE,FR,IT,ES,GB,JP,AU,CA,NZ"

HOME = {Currency.USD: "US", Currency.EUR: "EU", Currency.GBP: "GB",
        Currency.JPY: "JP", Currency.AUD: "AU", Currency.CAD: "CA",
        Currency.NZD: "NZ"}
#: ForexFactory names a national euro-area release by its country.
EU_MEMBER = {"german": "DE", "french": "FR", "italian": "IT", "spanish": "ES"}


def ff_country(e: cal.EventReading) -> str:
    """The country a ForexFactory event belongs to, biquote-style."""
    if e.currency is Currency.EUR:
        first = e.title.split(" ", 1)[0].lower()
        return EU_MEMBER.get(first, "EU")
    return HOME[e.currency]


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
    """Pair each FF event with the biquote event of the same COUNTRY and
    minute; among several, the closest name. A biquote event is used once.

    Country, not just currency: the eurozone and Italy both publish CPI
    at 10:00 UTC on flash day, and currency alone cannot tell them apart.
    An event without a countryCode falls back to its currency."""
    pool: list[tuple[datetime, dict]] = []
    for e in bq_events:
        when = parse_time(e.get("time"))
        if when is not None:
            pool.append((when, e))
    used: set[int] = set()
    out: list[Match] = []
    for f in sorted(ff_events, key=lambda x: x.when):
        fw = f.when if f.when.tzinfo else f.when.replace(tzinfo=timezone.utc)
        want = ff_country(f)

        def same_place(e: dict) -> bool:
            cc = str(e.get("countryCode") or "").upper()
            if cc:
                return cc == want
            return str(e.get("currency", "")).upper() == f.currency.value

        near = [(i, e) for i, (w, e) in enumerate(pool)
                if i not in used and same_place(e)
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
# Gathering past the 200-event cap
# --------------------------------------------------------------------------

def _within(lst: list[dict], start: datetime, end: datetime) -> bool:
    times = [parse_time(e.get("time")) for e in lst]
    times = [t for t in times if t is not None]
    return bool(times) and all(start <= t < end for t in times)


def _date_params(fmt: str, start: datetime, end: datetime) -> str:
    if fmt == "date":
        return f"from={start:%Y-%m-%d}&to={end:%Y-%m-%d}"
    if fmt == "iso":
        return (f"from={start:%Y-%m-%dT%H:%M:%SZ}"
                f"&to={end:%Y-%m-%dT%H:%M:%SZ}")
    return f"from={int(start.timestamp())}&to={int(end.timestamp())}"


PAGING_OK = {"value": False}


def gather(now: datetime, fallback: list[dict]) -> list[dict]:
    """Our countries, one day per request, across this whole week.

    The date format is not documented, so three are tried on tomorrow's
    window first and the first one the API visibly honours — every event
    returned falls inside the asked-for day — is used. If none is
    honoured, the countries filter alone is used and the report says so.
    """
    print("\n1b. PAGING — getting past the 200-event cap")
    probe = get(f"{BASE}?limit=1000")
    lst = as_list(probe)
    print(f"   ?limit=1000 → {len(lst) if lst is not None else 'not a list'}"
          f" events (more than 200 means a limit parameter exists)")

    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day1, day2 = today + timedelta(days=1), today + timedelta(days=2)
    chosen = None
    for fmt in ("date", "iso", "unix"):
        url = f"{BASE}?countries={COUNTRIES}&{_date_params(fmt, day1, day2)}"
        got = get(url)
        lst = as_list(got)
        ok = lst is not None and _within(lst, day1 - timedelta(minutes=1),
                                         day2 + timedelta(hours=24))
        print(f"   date format {fmt:5} → status {got.status}, "
              f"{len(lst) if lst is not None else 'not a list'} events, "
              f"{'HONOURED' if ok else 'not honoured'}")
        if ok and chosen is None:
            chosen = fmt

    if chosen is None:
        url = f"{BASE}?countries={COUNTRIES}"
        lst = as_list(get(url)) or []
        print(f"   no date format honoured — countries filter only: "
              f"{len(lst)} events{' (STILL CAPPED)' if len(lst) == 200 else ''}")
        PAGING_OK["value"] = len(lst) < 200
        return lst or fallback

    # Monday of this week (UTC) back two days, through Saturday.
    monday = today - timedelta(days=today.weekday())
    start, stop = monday - timedelta(days=2), monday + timedelta(days=6)
    merged: dict[str, dict] = {}
    capped = False
    day = start
    print(f"   using '{chosen}', one day at a time, "
          f"{start:%a %d %b} → {stop - timedelta(days=1):%a %d %b}:")
    while day < stop:
        nxt = day + timedelta(days=1)
        lst = as_list(get(f"{BASE}?countries={COUNTRIES}&"
                          f"{_date_params(chosen, day, nxt)}")) or []
        capped |= len(lst) >= 200
        for e in lst:
            key = str(e.get("id") or f"{e.get('eventId')}@{e.get('time')}")
            merged[key] = e
        print(f"     {day:%a %d %b}: {len(lst):>3}"
              f"{'  CAPPED' if len(lst) >= 200 else ''}")
        day = nxt
    print(f"   {len(merged)} distinct events gathered")
    PAGING_OK["value"] = not capped
    return list(merged.values())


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

    if len(events) == 200:
        print("   exactly 200 — the reply is capped; see section 1b")

    # 1b. PAGING -------------------------------------------------------------
    events = gather(now, events)

    # 2. COVERAGE -----------------------------------------------------------
    print("\n2. COVERAGE — high / medium DATA releases per currency "
          "(speeches excluded: they never have an actual)")
    by_cur: dict[str, list[dict]] = {}
    for e in events:
        by_cur.setdefault(str(e.get("currency", "")).upper(), []).append(e)
    print(f"   {'':5}{'high':>6}{'medium':>8}{'released':>10}{'with actual':>13}")
    total_rel = total_act = 0
    for cur in sorted(OURS):
        evs = [e for e in by_cur.get(cur, []) if importance(e) in ("high", "medium")
               and str(e.get("type", "")).lower() != "event"]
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
               and str(e.get("type", "")).lower() != "event"
               and (parse_time(e.get("time")) or now) <= now - GRACE
               and not has_actual(e)]
    for e in sorted(missing, key=lambda e: str(e.get("time")))[:15]:
        t = parse_time(e.get("time"))
        age = (now - t).total_seconds() / 3600 if t else 0
        print(f"   still empty: {e.get('countryCode')} {e.get('name')}  "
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

    print("\n   when (UTC)  where  ForexFactory title           → where biquote name"
          "                ff fcst | bq fcst | bq actual")
    for m in pairs:
        w = m.ff.when if m.ff.when.tzinfo else m.ff.when.replace(tzinfo=timezone.utc)
        w = w.astimezone(timezone.utc)
        if m.bq is None:
            print(f"   {w:%a %H:%M}  {ff_country(m.ff):5}  {m.ff.title[:28]:28} "
                  f"→ (NO MATCH)")
            continue
        flag = " ?" if m.score < 0.25 else ""
        print(f"   {w:%a %H:%M}  {ff_country(m.ff):5}  {m.ff.title[:28]:28} "
              f"→ {str(m.bq.get('countryCode') or '?'):5} "
              f"{str(m.bq.get('name', ''))[:26]:26}{flag} "
              f"{m.ff.forecast_text or '—':>7} | "
              f"{str(m.bq.get('forecast')) if m.bq.get('forecast') is not None else '—':>7} | "
              f"{str(m.bq.get('actual')) if has_actual(m.bq) else '—'}")

    # 4b. CHECK LIST — every released actual, to verify by hand -------------
    print("\n4b. CHECK LIST — released and matched: biquote's actual beside "
          "ForexFactory's forecast and previous")
    for m in rel_with:
        print(f"   {ff_country(m.ff):3} {m.ff.title[:36]:36} actual "
              f"{m.bq.get('actual')!s:>8}   (ff fcst {m.ff.forecast_text or '—'}, "
              f"prev {m.ff.previous_text or '—'})  {m.bq.get('unit') or ''}")
    if not rel_with:
        print("   none yet")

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
          f"PAGING {'PASS' if PAGING_OK['value'] else 'CHECK'}  ·  "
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
