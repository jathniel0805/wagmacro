"""Daily pipeline: fetch -> parse -> score -> store -> render.

Run live:
    python -m wagmacro.cli --out board.html

Run on the bundled sample set (no network, clearly labelled as sample):
    python -m wagmacro.cli --sample --out board.html

The pipeline NEVER raises on a data problem. A source that cannot be
reached produces an UNAVAILABLE component and a loud banner, because a
dashboard that fails silently is worse than one that fails visibly.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from urllib.parse import urlparse

from .core.config import SOURCE_URLS
from .core.types import ComponentKind, Currency, SourceStamp
from .explain import events as events_mod
from .explain.story import build_story
from .explain.week import lines_for, shows_next_week, to_manila
from .ingest import actuals as actuals_mod
from .ingest import calendar as cal
from .ingest import cot as cot_mod
from .ingest import cot_history
from .ingest import news as news_mod
from .ingest import transport
from .ingest import yields as yields_mod
from .model.aggregate import build_board, build_reading
from .model.scorers import score_calendar, score_positioning, score_rates
from .render import html, viewmodel
from .store.repository import DEFAULT_DIR, BoardRepository


@dataclass(frozen=True)
class Display:
    """What the cards show, as opposed to what is scored.

    Kept apart from the Board on purpose: the weekend board shows NEXT
    week's events, but the calendar score still reads this week's feed.
    Display choices must never leak into a score.
    """

    events: list                 # EventReading, the whole week shown
    next_week: bool              # True on Saturday and Sunday, Manila
    note: str = ""               # shown above the cards when non-empty
    inplay: dict | None = None   # Currency -> CardEvents; None = not run
    headlines: tuple = ()        # every news Item read, for the outlooks
    calendar_raw: str = ""       # the displayed week's raw feed, for CHF/CNY
    #: A freshly downloaded positioning history, for main() to save beside
    #: the board — only ever on a run that archives it. Not shown.
    positioning_history: dict | None = None


#: The two feeds a board cannot be called live without.
REQUIRED_FEEDS = {"cot": "CFTC positioning", "calendar": "news calendar"}


def _failed_feeds(sources: dict[str, SourceStamp]) -> list[str]:
    """Required feeds whose REAL download did not arrive.

    Until 2 Dec 2026 this was a separate preflight that loaded each
    site's FRONT PAGE and treated any error there as "unreachable". On
    2 Dec ForexFactory's front page started refusing GitHub while the
    calendar file itself still downloaded fine — and the build declared
    NO LIVE DATA and refused to save a perfectly good board. A front
    page says nothing about the file we need, so the verdict now comes
    from the file: downloaded live over http, or not. A replay from the
    local cache does not count as live.
    """
    out = []
    for key, label in REQUIRED_FEEDS.items():
        stamp = sources.get(key)
        if stamp is None or not stamp.ok or stamp.transport != "http":
            out.append(f"{label} ({urlparse(SOURCE_URLS[key]).hostname})")
    return out


def run(as_of: date, *, sample: bool,
        now: datetime | None = None, history_dir: Path | None = None,
        positioning_history: bool = False,
        download_history: bool = False) -> tuple[object, bool, str, Display]:
    """Build a board. Returns (board, live, banner, display).

    `positioning_history`: score positioning by percentile against the
    CFTC history (main() always asks for it; tests that do not are not
    sent to the network for it). `download_history`: read the CFTC
    yearly files afresh (the morning build) rather than the saved file
    (the hourly refresh). See ingest/cot_history.py.
    """
    now = now or datetime.now(timezone.utc)
    sources: dict[str, SourceStamp] = {}

    if sample:
        from .sample import SAMPLE
        cot_readings = SAMPLE["cot"]
        events = SAMPLE["events"]
        yield_set = SAMPLE["yields"]
        has_actuals = SAMPLE["has_actuals"]
        for name in ("cot", "calendar", "yields"):
            sources[name] = SourceStamp(
                name=name, url=SOURCE_URLS.get(name, ""), retrieved_at=None,
                data_dated=None, transport="sample", ok=True,
                detail="illustrative sample — not market data",
            )
        banner = ("SAMPLE DATA — these numbers are illustrative and are NOT "
                  "real market readings. Do not trade from this board.")
        return (build(as_of, cot_readings, events, yield_set, has_actuals,
                      sources), False, banner,
                Display(events=list(events), next_week=False))

    cot_payload = transport.fetch("cot", SOURCE_URLS["cot"])
    sources["cot"] = cot_payload.stamp
    try:
        cot_readings = cot_mod.parse(cot_payload)
    except cot_mod.CotParseError as exc:
        cot_readings = {}
        sources["cot"] = SourceStamp(
            name="cot", url=SOURCE_URLS["cot"], retrieved_at=None,
            data_dated=None, transport="unavailable", ok=False,
            detail=f"parse failed: {exc}",
        )

    cal_payload = transport.fetch("calendar", SOURCE_URLS["calendar"])
    sources["calendar"] = cal_payload.stamp
    week_events = cal.parse(cal_payload)
    events = cal.in_window(week_events, as_of)
    has_actuals = cal.feed_has_actuals(events)

    blocked = _failed_feeds(sources)

    # What the cards show. Saturday and Sunday (Manila) switch to next
    # week. That feed is fetched WITHOUT the cache fallback: replaying an
    # old "next week" would show a week that has already happened.
    display = Display(events=week_events, next_week=False)
    if shows_next_week(now):
        nxt = transport.fetch("calendar_next", SOURCE_URLS["calendar_next"],
                              allow_cache=False)
        sources["calendar_next"] = nxt.stamp
        nxt_events = cal.parse(nxt)
        display = Display(
            events=nxt_events, next_week=True,
            note="" if nxt_events else
                 "Next week's calendar isn't published yet — event lists "
                 "will fill in on a later run.",
            calendar_raw=nxt.body if nxt.ok else "")
    else:
        # Actual results for releases already out — DISPLAY ONLY. They go
        # onto a COPY of the displayed events; `events` above, which the
        # calendar score reads, is never touched. See ingest/actuals.py.
        days = actuals_mod.days_spanned(week_events, now)
        bq_events, stamp = actuals_mod.fetch(days, now)
        shown, added = actuals_mod.attach(week_events, bq_events)
        sources["actuals"] = SourceStamp(
            name=stamp.name, url=stamp.url, retrieved_at=stamp.retrieved_at,
            data_dated=stamp.data_dated, transport=stamp.transport, ok=stamp.ok,
            detail=f"{added} results attached; {stamp.detail}")
        display = Display(events=shown, next_week=False,
                          calendar_raw=cal_payload.body if cal_payload.ok else "")

    # Events in play — headlines matched to the rule book. DISPLAY ONLY:
    # nothing below reads them, and a dead feed only means fewer
    # headlines. See ingest/news.py and explain/events.py.
    headlines, news_stamp = news_mod.fetch(now)
    inplay = events_mod.match(headlines, now)
    lit = sum(len(card.themes) + card.more for card in inplay.values())
    sources["news"] = SourceStamp(
        name=news_stamp.name, url=news_stamp.url,
        retrieved_at=news_stamp.retrieved_at, data_dated=news_stamp.data_dated,
        transport=news_stamp.transport, ok=news_stamp.ok,
        detail=f"{lit} themes lit across the cards; {news_stamp.detail}")
    display = Display(events=display.events, next_week=display.next_week,
                      note=display.note, inplay=inplay,
                      headlines=tuple(headlines),
                      calendar_raw=display.calendar_raw)

    # Six publishers, one per currency, fetched in parallel. NZD has no
    # reachable publisher and is absent by design — see ingest/yields/.
    yield_set, provider_results = yields_mod.fetch_all(as_of)
    got = [c.value for c, r in sorted(provider_results.items(),
                                      key=lambda kv: kv[0].value) if r.ok]
    missed = [f"{c.value} ({r.detail})"
              for c, r in sorted(provider_results.items(),
                                 key=lambda kv: kv[0].value) if not r.ok]
    sources["yields"] = SourceStamp(
        name="yields", url=SOURCE_URLS["yields"],
        retrieved_at=datetime.now(timezone.utc),
        data_dated=yield_set.as_of if yield_set.points else None,
        transport="http" if got else "unavailable", ok=bool(got),
        detail=("2y from " + ", ".join(got) if got else "no publisher returned "
                "a usable series") + ("; failed: " + "; ".join(missed)
                                      if missed else ""),
    )
    if not yield_set.points:
        yield_set = None

    notices: list[str] = []
    if blocked:
        notices.append(
            "NO LIVE DATA — these feeds could not be downloaded: " +
            ", ".join(blocked) + ". This board is shown but not saved.")
    if yield_set is None:
        notices.append(
            "Rates is scoring 0 for every currency: no yield publisher "
            "returned a usable series, so this board is running on "
            "Positioning and Calendar only.")
    else:
        # NZD has no publisher at all, so it never appears in
        # provider_results; compare against the full currency list.
        absent = [c.value for c in Currency.all() if c not in yield_set.points]
        if absent:
            notices.append(
                "Rates is unavailable for " + ", ".join(absent) +
                ", so those score on two components out of three and "
                "cannot reach the same extremes as the rest. Their totals "
                "are reported as measured, never scaled up.")
    banner = " ".join(notices)

    # Positioning history for the percentile (3 years of CFTC reports).
    # Without it the scorer falls back to the level bands and says so.
    pos_history = None
    if positioning_history:
        pos_history, sources["positioning_history"], to_save = cot_history.obtain(
            (history_dir or DEFAULT_DIR) / cot_history.FILE_NAME, now,
            refresh=download_history)
        display = replace(display, positioning_history=to_save)

    board = build(as_of, cot_readings, events, yield_set, has_actuals, sources,
                  pos_history)
    return board, not blocked, banner, display


def build(as_of, cot_readings, events, yield_set, has_actuals, sources,
          positioning_history=None):
    derived_usd = cot_mod.derive_usd(cot_readings) if cot_readings else None
    # USD is derived from whichever contracts reported; its "week" is the
    # newest of their report dates.
    usd_week = max((r.report_date for r in cot_readings.values()),
                   default=None) if cot_readings else None

    readings = []
    for currency in Currency.all():
        is_usd = currency is Currency.USD
        reading = None if is_usd else cot_readings.get(currency)
        week = usd_week if is_usd else (reading.report_date if reading else None)
        history = (cot_history.before(positioning_history.get(currency), week)
                   if positioning_history and week else None)
        components = [
            score_rates(currency, yield_set, as_of),
            score_positioning(
                currency,
                reading,
                as_of,
                history=history,
                derived_net_share=derived_usd if is_usd else None,
            ),
            score_calendar(currency, events, as_of, feed_has_actuals=has_actuals),
        ]
        readings.append(build_reading(currency, components, derived=is_usd))

    return build_board(as_of, readings, sources)


def diagnose() -> int:
    """Fetch every yield publisher and print exactly what came back.

    This exists because six adapters were written against formats that
    had been verified by eye but never parsed in anger. Rather than ship
    them and hope, one run of this prints the series each adapter
    extracted — so a parser reading the wrong column shows up as an
    obviously wrong number, today, instead of as a plausible one that
    quietly skews the heaviest component for months.
    """
    print("=" * 70)
    print("YIELD ADAPTER DIAGNOSTIC — what each publisher actually returned")
    print("=" * 70)

    yield_set, results = yields_mod.fetch_all()

    for currency in Currency.all():
        result = results.get(currency)
        if result is None:
            print(f"\n{currency.value}  — no adapter (see ingest/yields/)")
            continue
        mark = "OK  " if result.ok else "FAIL"
        print(f"\n{currency.value}  [{mark}]  {result.detail}")
        print(f"     {result.url[:100]}")
        if result.series:
            tail = result.series[-5:]
            print("     last observations: "
                  + ", ".join(f"{d} = {v}" for d, v in tail))

    print("\n" + "-" * 70)
    print("ASSEMBLED YIELD SET")
    print("-" * 70)
    if not yield_set.points:
        print("  empty — no publisher produced a usable series")
    for currency in Currency.all():
        point = yield_set.points.get(currency)
        if point is None:
            print(f"  {currency.value}  —  no 2y yield; Rates will score 0")
            continue
        change = point.change_bps
        diff = yield_set.differential(currency)
        print(f"  {currency.value}  {point.yield_pct:6.3f}%  as of {point.as_of}"
              f"   20-obs change: "
              f"{'n/a' if change is None else f'{change:+.1f}bp'}"
              f"   differential: "
              f"{'n/a' if diff is None else f'{diff:+.2f}pp'}")

    if yield_set.notes:
        print("\nNOTES")
        for note in yield_set.notes:
            print(f"  - {note}")

    print("\nSanity check these by eye before trusting the board: a 2-year "
          "yield that looks like a 10-year, or a date that is not recent, "
          "means a parser is reading the wrong column or file.")
    return 0


def _links(now: datetime):
    """ECB rates -> linked currencies. A failure costs the links, never
    the board: the cards then say the links are unavailable."""
    from .explain import links as links_mod
    from .ingest import fx_rates
    try:
        series, stamp = fx_rates.fetch(now)
        built = links_mod.build(series, fx_rates.ECB_CODE) if series else None
        if series and built is None:
            print("links: not enough exchange-rate history yet")
        return built, (stamp,), series
    except Exception as exc:                              # noqa: BLE001
        print(f"links: left off ({type(exc).__name__}: {exc})")
        return None, (), {}


def _markets(now: datetime, board, fx_series: dict):
    """Prices -> risk mood and pairs monitor. A failure costs the two
    panels, never the board."""
    from .explain import markets as mk
    from .explain import sessions as sess
    from .ingest import prices as prices_mod
    try:
        got = prices_mod.fetch(fx_series)
        wins = sess.windows(now)
        open_now = [w for w in wins if w.start <= now < w.end]
        session_start = max((w.start for w in open_now), default=None)
        name = None
        if open_now:
            key = max(open_now, key=lambda w: w.start).key
            name = next(s.name for s in sess.SESSIONS if s.key == key)
        weekend = any(c.start <= now < c.end for c in sess.closed_periods(now))
        moves = {code: mk.move(p, now, session_start) for code, p in got.items()}
        scores = {r.currency.value: r.total for r in board.readings}
        ok = sum(1 for p in got.values() if p.source == "yahoo")
        fell = sorted(c for c, p in got.items() if p.source != "yahoo")
        stamp = SourceStamp(
            name="prices", url=prices_mod.yahoo_url("EURUSD=X"),
            retrieved_at=datetime.now(timezone.utc), data_dated=now.date(),
            transport="http" if ok else "unavailable", ok=ok == len(got),
            detail=f"Yahoo {ok}/{len(got)} instruments (unofficial, testing)"
                   + (f"; fallback or missing: {' '.join(fell)}" if fell else ""))
        view = viewmodel.markets_view(moves, scores, now, name, weekend)
        return view, (stamp,)
    except Exception as exc:                              # noqa: BLE001
        print(f"markets: left off ({type(exc).__name__}: {exc})")
        return None, ()


def _outlooks(now: datetime, board, display, markets_view, fx_series: dict,
              history_dir, save: bool):
    """Outlooks for all ten cards, plus the watch-only Events in play.
    DISPLAY ONLY: read after the board is scored and archived. A failure
    costs the outlooks, never the board."""
    import json as _json
    from .explain import links as links_mod
    from .explain import outlook as ol
    from .ingest import fx_rates
    from .explain.guide import impact_for
    try:
        watch_items, watch_stamp = news_mod.fetch(now, feeds=ol.WATCH_FEEDS)
        items = list(display.headlines) + list(watch_items)
        watch_lit = ol.watch_match(items, now)
        scored_lit = ol.scored_news(list(display.headlines), now)
        risk = markets_view.mood.label if markets_view is not None else None
        missing = bool(display.next_week and not display.events)
        archives = []
        for f in sorted(history_dir.glob("outlooks-*.json"))[-120:]:
            try:
                archives.append(_json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        days, moves = ([], {})
        if fx_series:
            days, moves = links_mod.strength(
                links_mod.usd_values(fx_series, fx_rates.ECB_CODE))
        records = ol.grade(archives, days, moves)

        out = {}
        for r in board.readings:
            code = r.currency.value
            cands = [e for e in display.events
                     if e.currency is r.currency and e.impact >= 2]
            nxt = ol.next_release(cands, now)
            release = ifs = None
            if nxt is not None:
                release = (nxt.title, nxt.when, nxt.forecast, nxt.previous,
                           nxt.forecast_text, nxt.previous_text)
                imp = impact_for(nxt.title, r.currency)
                ifs = (imp.up, imp.down) if imp else None
            out[code] = ol.build(code, now, scored_lit.get(code, []),
                                 release=release, ifs=ifs, score=r.total,
                                 risk_label=risk, calendar_missing=missing)
        watch_rel = ol.watch_releases(display.calendar_raw)
        for code in ol.WATCH:
            nxt = ol.next_release([x for x in watch_rel if x.code == code], now)
            release = ifs = None
            if nxt is not None:
                release = (nxt.title, nxt.when, nxt.forecast, nxt.previous,
                           nxt.forecast_text, nxt.previous_text)
                ifs = ol.watch_ifs(nxt.title, code)
            out[code] = ol.build(code, now, watch_lit.get(code, []),
                                 release=release, ifs=ifs, score=None,
                                 risk_label=risk,
                                 calendar_missing=missing and code != "SGD")
        out = {code: ol.Outlook(**{**o.__dict__, "record": ol.record_line(code, records)})
               for code, o in out.items()}
        if save:
            BoardRepository(history_dir).save_outlooks(
                to_manila(now).date(), ol.archive(out, now))
        leans = sum(1 for o in out.values() if o.lean)
        stamp = SourceStamp(
            name="outlooks", url="rule book: Outlooks", retrieved_at=now,
            data_dated=now.date(), transport="computed", ok=True,
            detail=f"{leans} of {len(out)} cards lean; {watch_stamp.detail}")
        return out, watch_lit, (stamp,)
    except Exception as exc:                              # noqa: BLE001
        print(f"outlooks: left off ({type(exc).__name__}: {exc})")
        return None, None, ()


def main() -> int:
    parser = argparse.ArgumentParser(description="wagmacro daily board")
    parser.add_argument("--diagnose", action="store_true",
                        help="fetch every yield publisher and print what "
                             "each adapter extracted, then exit")
    parser.add_argument("--sample", action="store_true",
                        help="run on the bundled illustrative dataset")
    parser.add_argument("--out", type=Path, default=Path("board.html"))
    parser.add_argument("--history-dir", type=Path, default=None,
                        help="where to archive the daily board JSON "
                             "(default: the package's own history/ folder)")
    parser.add_argument("--no-save", action="store_true",
                        help="skip writing to the history store")
    args = parser.parse_args()

    if args.diagnose:
        return diagnose()

    now = datetime.now(timezone.utc)
    if args.sample:
        # The sample events sit in mid-October 2026; pin the clock there
        # so the sample board shows a realistic mix of done and upcoming.
        from .sample import SAMPLE_NOW
        now = SAMPLE_NOW
    # The board is dated by MANILA's calendar, not UTC's. The early run
    # starts at 07:47 Manila, which is still the previous day in UTC —
    # dated by UTC it would label Tuesday's board as Monday's, the same
    # day-behind bug the October schedule had.
    as_of = to_manila(now).date()
    board, live, banner, display = run(
        as_of, sample=args.sample, now=now, history_dir=args.history_dir,
        positioning_history=True, download_history=not args.no_save)

    repo = BoardRepository(args.history_dir)
    stories, weeks = {}, {}
    for reading in board.readings:
        lines = lines_for(reading.currency, display.events, now)
        previous = None
        pos = reading.component(ComponentKind.POSITIONING)
        report = pos.inputs.get("report_date") if pos else None
        if not args.sample and isinstance(report, str):
            previous = repo.previous_positioning(
                reading.currency, date.fromisoformat(report))
        weeks[reading.currency] = lines
        stories[reading.currency] = build_story(
            reading, lines, previous, as_of, display.next_week)

    weekend = display.next_week
    if not args.no_save and live and not weekend:
        # Never archive sample data — see sample.py. Never archive the
        # weekend rebuild either: nothing scored has changed since
        # Friday, and a duplicate weekend board would put extra weight on
        # Fridays when the bands are refitted against this archive.
        repo.save(board)
        if display.positioning_history:
            # Beside the board, refreshed each archiving morning; the
            # hourly refresh scores from it without downloading.
            (repo.directory / cot_history.FILE_NAME).write_text(
                cot_history.dumps(display.positioning_history, now),
                encoding="utf-8")
        if display.inplay is not None:
            # Beside the board, never inside it: which themes were lit
            # this morning, for checking later whether they lined up
            # with how the pairs moved. Not read back into any score.
            repo.save_events(board.as_of, events_mod.archive(display.inplay, now))
    elif weekend and live:
        print("weekend build — board shown but not archived")

    # Linked currencies — DISPLAY ONLY, read after the board is scored
    # and archived, so nothing here can reach a score or the history.
    links, fx_stamps, markets_view = None, (), None
    outlooks, watch_lit = None, None
    if not args.sample:
        links, fx_stamps, fx_series = _links(now)
        markets_view, price_stamps = _markets(now, board, fx_series)
        fx_stamps = fx_stamps + price_stamps
        save_ol = not args.no_save and live and not display.next_week
        outlooks, watch_lit, ol_stamps = _outlooks(
            now, board, display, markets_view, fx_series, repo.directory, save_ol)
        fx_stamps = fx_stamps + ol_stamps

    view = viewmodel.build(board, live=live, banner=banner,
                           stories=stories, weeks=weeks,
                           next_week=display.next_week,
                           week_note=display.note,
                           inplay=display.inplay, now=now,
                           sessions=True,
                           links=links, links_run=not args.sample,
                           extra_sources=fx_stamps,
                           markets=markets_view,
                           outlooks=outlooks, watch_lit=watch_lit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html.render(view), encoding="utf-8")

    print(f"as of {board.as_of}  methodology {board.methodology_version}")
    for r in board.ranked():
        flag = " (derived)" if r.derived else ""
        print(f"  {r.currency.value}  {r.total:+d}  {r.band.value}{flag}")
    if banner:
        print(f"\n{banner}")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
