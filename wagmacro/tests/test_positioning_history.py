"""Positioning scored by percentile against 3 years of CFTC history (1.1.0)."""

from __future__ import annotations

import inspect
import json
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from wagmacro.core import config
from wagmacro.core.types import ComponentKind, Confidence, Currency, SourceStamp
from wagmacro.ingest import cot as cot_mod
from wagmacro.ingest import cot_history as H
from wagmacro.model.scorers import percentile_phrase, score_positioning

UTC = timezone.utc
CODES = {ccy.value: code for ccy, code in config.COT_CONTRACT_CODES.items()}


def row(d: str, ccy: str, oi: int, lng: int, sht: int, code: str | None = None) -> str:
    return ",".join(['"X"', "261216", d, code or CODES[ccy], "", "", "", str(oi),
                     "0", "0", "0", "0", "0", "0", str(lng), str(sht),
                     "0", "0", "0", "0"])


HEADER = ",".join(f"h{i}" for i in range(20))


def reading(ccy: Currency, d: date, share: float, oi: int = 100000) -> cot_mod.CotReading:
    net = round(share * oi)
    return cot_mod.CotReading(currency=ccy, report_date=d, open_interest=oi,
                              leveraged_long=max(net, 0) + 10000,
                              leveraged_short=max(-net, 0) + 10000)


# --------------------------------------------------------------------------
# Parsing the yearly file
# --------------------------------------------------------------------------

class ParseYear(unittest.TestCase):

    TEXT = "\n".join([
        HEADER,
        row("2026-12-08", "EUR", 1000, 400, 100),
        row("2026-12-15", "EUR", 1000, 300, 100),
        row("2026-12-15", "JPY", 3000, 100, 700),
        row("2026-12-15", "NZD", 1000, 100, 200),
        row("2026-12-15", "AUD", 0, 0, 0),                       # no open interest
        row("2026-12-15", "EUR", 1000, 900, 0, code="999999"),   # not a board contract
        "too,short",
    ])

    def test_keeps_every_week_of_board_contracts_only(self):
        got = H.parse_year(self.TEXT)
        self.assertEqual(set(got), {Currency.EUR, Currency.JPY, Currency.NZD})
        self.assertEqual(sorted(got[Currency.EUR]), [date(2026, 12, 8), date(2026, 12, 15)])
        self.assertAlmostEqual(got[Currency.EUR][date(2026, 12, 8)].net_share_of_oi, 0.30)

    def test_usd_is_derived_week_by_week_and_oi_weighted(self):
        series = H.to_series(H.parse_year(self.TEXT))
        # 15 Dec: nets +200, -600, -100 over 5000 OI -> USD +0.10 (an
        # unweighted mean of the shares would give +0.033).
        self.assertAlmostEqual(series[Currency.USD][date(2026, 12, 15)], 0.10)
        week = {c: w[date(2026, 12, 15)] for c, w in H.parse_year(self.TEXT).items()}
        self.assertAlmostEqual(series[Currency.USD][date(2026, 12, 15)],
                               cot_mod.derive_usd(week), places=6)
        # 8 Dec has one contract only: too little to derive USD from.
        self.assertNotIn(date(2026, 12, 8), series[Currency.USD])


# --------------------------------------------------------------------------
# Choosing the history window
# --------------------------------------------------------------------------

class Before(unittest.TestCase):

    def test_last_n_reports_before_the_current_one(self):
        pts = {date(2026, 12, 15) - timedelta(weeks=k): float(k) for k in range(0, 200)}
        hist = H.before(pts, date(2026, 12, 15))
        self.assertEqual(len(hist), 156)
        self.assertNotIn(0.0, hist)            # the current week
        self.assertEqual(hist[-1], 1.0)        # the week before it
        self.assertEqual(hist[0], 156.0)
        self.assertEqual(config.POSITIONING_LOOKBACK_WEEKS, 156)

    def test_counts_reports_not_days(self):
        # Mondays, then Tuesdays: a 3-year calendar window would hold one
        # report fewer. Counted in reports it is still 156.
        pts = {date(2025, 12, 29) - timedelta(weeks=k): 1.0 for k in range(200)}
        for k in range(49):
            pts[date(2026, 1, 6) + timedelta(weeks=k)] = 1.0
        hist = H.before(pts, date(2026, 12, 15))
        self.assertEqual(len(hist), 156)

    def test_stale_history_is_not_used(self):
        pts = {date(2026, 10, 1) - timedelta(weeks=k): 1.0 for k in range(200)}
        self.assertEqual(H.before(pts, date(2026, 12, 15)), [])
        pts[date(2026, 11, 17)] = 1.0          # 28 days before: still usable
        self.assertEqual(len(H.before(pts, date(2026, 12, 15))), 156)

    def test_nothing_in_nothing_out(self):
        self.assertEqual(H.before(None, date(2026, 12, 15)), [])
        self.assertEqual(H.before({}, date(2026, 12, 15)), [])


# --------------------------------------------------------------------------
# The saved file and how a run obtains its history
# --------------------------------------------------------------------------

def year_text(year: int) -> str:
    lines = [HEADER]
    d = date(year, 1, 6)
    while d.year == year:
        for k, ccy in enumerate(("EUR", "JPY", "GBP", "AUD", "CAD", "NZD")):
            lines.append(row(d.isoformat(), ccy, 100000, 40000 + 1000 * k + d.timetuple().tm_yday * 10, 40000))
        d += timedelta(days=7)
    return "\n".join(lines)


NOW = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)


class Obtain(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / H.FILE_NAME
        self.calls: list[str] = []

    def tearDown(self):
        self.tmp.cleanup()

    def fetch_ok(self, url):
        self.calls.append(url)
        return year_text(int(url[-8:-4]))

    def fetch_none(self, url):
        self.calls.append(url)
        raise urllib.error.URLError("blocked")

    def test_dumps_loads_round_trip_and_junk_is_skipped(self):
        series, failed = H.download(NOW, self.fetch_ok)
        self.assertEqual(failed, [])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual({u[-8:-4] for u in self.calls}, {"2023", "2024", "2025", "2026"})
        back = H.loads(H.dumps(series, NOW))
        self.assertEqual(back, series)
        raw = json.loads(H.dumps(series, NOW))
        raw["series"]["XXX"] = {"2026-01-06": 0.1}
        raw["series"]["EUR"]["not-a-date"] = 0.1
        raw["series"]["EUR"]["2026-01-07"] = "0.1"
        self.assertEqual(H.loads(json.dumps(raw)), series)

    def test_morning_downloads_and_offers_to_save(self):
        series, stamp, to_save = H.obtain(self.path, NOW, refresh=True, fetch=self.fetch_ok)
        self.assertTrue(stamp.ok)
        self.assertEqual(stamp.transport, "http")
        self.assertIs(to_save, series)
        self.assertIn(Currency.USD, series)
        self.assertFalse(self.path.exists())   # obtain never writes; main() does

    def test_refresh_reads_the_saved_file_and_downloads_nothing(self):
        saved, _ = H.download(NOW, self.fetch_ok)
        self.path.write_text(H.dumps(saved, NOW), encoding="utf-8")
        self.calls.clear()
        series, stamp, to_save = H.obtain(self.path, NOW, refresh=False, fetch=self.fetch_none)
        self.assertEqual(self.calls, [])
        self.assertEqual(series, saved)
        self.assertEqual(stamp.transport, "cache")
        self.assertIsNone(to_save)

    def test_refresh_without_a_saved_file_downloads(self):
        series, stamp, _ = H.obtain(self.path, NOW, refresh=False, fetch=self.fetch_ok)
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(series)

    def test_partial_download_tops_up_the_saved_file_and_is_not_saved(self):
        saved, _ = H.download(NOW, self.fetch_ok)
        self.path.write_text(H.dumps(saved, NOW), encoding="utf-8")

        def only_2026_fails(url):
            if "2026" in url:
                raise urllib.error.URLError("blocked")
            return year_text(int(url[-8:-4]))
        series, stamp, to_save = H.obtain(self.path, NOW, refresh=True, fetch=only_2026_fails)
        self.assertEqual(series, saved)
        self.assertTrue(stamp.ok)
        self.assertIn("2026 (URLError)", stamp.detail)
        self.assertIsNone(to_save)

    def test_nothing_anywhere_means_level_bands(self):
        series, stamp, to_save = H.obtain(self.path, NOW, refresh=True, fetch=self.fetch_none)
        self.assertEqual(series, {})
        self.assertFalse(stamp.ok)
        self.assertIn("level bands", stamp.detail)
        self.assertIsNone(to_save)

    def test_a_corrupt_saved_file_is_ignored(self):
        self.path.write_text("{not json", encoding="utf-8")
        series, stamp, _ = H.obtain(self.path, NOW, refresh=False, fetch=self.fetch_ok)
        self.assertTrue(series)
        self.assertEqual(stamp.transport, "http")


# --------------------------------------------------------------------------
# The scorer
# --------------------------------------------------------------------------

def hist(n: int = 156) -> list[float]:
    """n values evenly spread over -0.20 .. +0.20."""
    return [-0.20 + 0.40 * i / (n - 1) for i in range(n)]


class Scorer(unittest.TestCase):
    D = date(2026, 12, 15)

    def score(self, share, history, ccy=Currency.GBP):
        return score_positioning(ccy, reading(ccy, self.D, share), self.D, history=history)

    def test_band_edges(self):
        # 100 history values 0..99; `share` with k values below it -> pct k/100.
        h = [float(i) for i in range(100)]
        for k, want in ((100, 3), (90, 3), (89, 2), (75, 2), (74, 1), (60, 1),
                        (59, 0), (41, 0), (40, -1), (26, -1), (25, -2),
                        (11, -2), (10, -3), (0, -3)):
            comp = score_positioning(
                Currency.USD, None, self.D, history=h,
                derived_net_share=k - 0.5 if k else -1.0)
            self.assertEqual(comp.value, want, k)

    def test_reason_states_the_position_and_the_rank(self):
        comp = self.score(0.021, [0.03 + i / 1000 for i in range(147)] + [0.0] * 9)
        self.assertEqual(comp.value, -3)
        self.assertIn("+2.1% of open interest, 6th percentile of the last 3 years", comp.reason)
        self.assertIn("near the bottom of its range", comp.reason)
        self.assertNotIn("crowded", comp.reason)
        self.assertEqual(comp.inputs["history_weeks"], 156)
        self.assertAlmostEqual(comp.inputs["percentile"], 9 / 156, places=3)

    def test_crowded_only_on_the_side_funds_are_on(self):
        self.assertIn("crowded short", self.score(-0.25, hist()).reason)
        self.assertIn("crowded long", self.score(0.25, hist()).reason)
        self.assertIn("near the top of its range",
                      self.score(-0.01, [x - 0.30 for x in hist()]).reason)
        self.assertNotIn("crowded", self.score(-0.01, [x - 0.30 for x in hist()]).reason)

    def test_extremes_are_named(self):
        self.assertIn("the lowest of the last 3 years", self.score(-0.5, hist()).reason)
        self.assertIn("the highest of the last 3 years", self.score(0.5, hist()).reason)
        self.assertEqual(percentile_phrase(78, 156), "50th percentile of the last 3 years")

    def test_short_history_is_counted_honestly(self):
        comp = self.score(0.0, hist(60))
        self.assertIn("of the last 60 weeks", comp.reason)
        self.assertEqual(comp.inputs["history_weeks"], 60)

    def test_under_52_weeks_falls_back_to_level_bands(self):
        comp = self.score(0.20, hist(51))
        self.assertEqual(comp.value, 2)          # level band: >= 0.18
        self.assertIn("level bands", comp.reason)
        self.assertNotIn("percentile", comp.inputs)
        comp = self.score(0.20, None)
        self.assertIn("0w history", comp.reason)


# --------------------------------------------------------------------------
# The build: every currency gets its own history, USD included
# --------------------------------------------------------------------------

class Build(unittest.TestCase):

    def setUp(self):
        from wagmacro import cli
        self.cli = cli
        self.week = date(2026, 12, 16)
        self.series, _ = H.download(NOW, lambda u: year_text(int(u[-8:-4])))
        self.cot = {}
        for ccy in (Currency.EUR, Currency.JPY, Currency.GBP, Currency.AUD,
                    Currency.CAD):                     # NZD did not report
            self.cot[ccy] = reading(ccy, self.week, 0.05)

    def build(self, history):
        return self.cli.build(self.week, self.cot, [], None, True, {}, history)

    def test_each_currency_is_ranked_against_its_own_history(self):
        board = self.build(self.series)
        for r in board.readings:
            comp = r.component(ComponentKind.POSITIONING)
            if r.currency is Currency.NZD:
                self.assertIs(comp.confidence, Confidence.UNAVAILABLE)
                continue
            self.assertEqual(comp.inputs.get("history_weeks"), 156, r.currency)
            want = score_positioning(
                r.currency, self.cot.get(r.currency), self.week,
                history=H.before(self.series[r.currency], self.week),
                derived_net_share=(cot_mod.derive_usd(self.cot)
                                   if r.currency is Currency.USD else None))
            self.assertEqual(comp.value, want.value, r.currency)
            self.assertEqual(comp.reason, want.reason)

    def test_the_current_week_is_never_in_its_own_history(self):
        def eur(board):
            return next(r for r in board.readings if r.currency is Currency.EUR
                        ).component(ComponentKind.POSITIONING)
        plain = eur(self.build(self.series))
        series = {c: dict(p) for c, p in self.series.items()}
        series[Currency.EUR][self.week] = 99.0       # the yearly file's copy
        later = {c: dict(p) for c, p in self.series.items()}
        later[Currency.EUR][self.week + timedelta(days=7)] = 99.0
        for s in (series, later):
            comp = eur(self.build(s))
            self.assertEqual(comp.inputs["history_weeks"], 156)
            self.assertEqual(comp.inputs["percentile"], plain.inputs["percentile"])

    def test_no_history_is_the_old_board(self):
        new = self.build(None)
        for r in new.readings:
            comp = r.component(ComponentKind.POSITIONING)
            self.assertNotIn("percentile", comp.inputs)


class Run(unittest.TestCase):
    """run() asks for history only when told to, and hands a fresh
    download to main() for saving."""

    def _run(self, **kw):
        from wagmacro import cli
        from wagmacro.core.types import RawPayload
        from wagmacro.ingest import yields as ymod
        weekly = "\n".join(row("2026-12-16", c, 100000, 45000, 40000)
                           for c in ("EUR", "JPY", "GBP", "AUD", "CAD", "NZD"))

        def fake_fetch(name, url, *, allow_cache=True):
            body = {"cot": weekly, "calendar": "[]"}.get(name, "")
            return RawPayload(stamp=SourceStamp(
                name=name, url=url, retrieved_at=NOW, data_dated=None,
                transport="http", ok=True), body=body)

        def st(name):
            return SourceStamp(name=name, url="", retrieved_at=NOW, data_dated=None,
                               transport="http", ok=True)
        empty = ymod.YieldSet(as_of=NOW.date(), points={}, verified_source=True)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(cli.transport, "fetch", fake_fetch), \
             mock.patch.object(cli.yields_mod, "fetch_all", lambda a: (empty, {})), \
             mock.patch.object(cli.actuals_mod, "fetch", lambda d, n: ([], st("actuals"))), \
             mock.patch.object(cli.news_mod, "fetch", lambda n: ([], st("news"))), \
             mock.patch.object(H, "_get_zip_text", self.zip_text):
            return cli.run(NOW.date(), sample=False, now=NOW,
                           history_dir=Path(tmp), **kw)

    def zip_text(self, url):
        self.calls.append(url)
        return year_text(int(url[-8:-4]))

    def setUp(self):
        self.calls = []

    def test_without_the_flag_no_history_is_fetched(self):
        board, _, _, display = self._run()
        self.assertEqual(self.calls, [])
        self.assertNotIn("positioning_history", board.sources)
        self.assertIsNone(display.positioning_history)

    def test_morning_run_scores_by_percentile_and_offers_the_file(self):
        board, live, _, display = self._run(positioning_history=True, download_history=True)
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(board.sources["positioning_history"].ok)
        self.assertTrue(display.positioning_history)
        weeks = {r.currency: r.component(ComponentKind.POSITIONING).inputs.get("history_weeks")
                 for r in board.readings}
        self.assertEqual(set(weeks.values()), {156})

    def test_main_saves_the_file_only_with_an_archived_board(self):
        from wagmacro import cli
        src = inspect.getsource(cli.main)
        guard = src.index("if not args.no_save and live and not weekend:")
        save = src.index("repo.save(board)")
        write = src.index("cot_history.FILE_NAME).write_text(")
        self.assertLess(guard, save)
        self.assertLess(save, write)
        # same block: nothing dedented back to the guard's level in between
        between = src[guard:write].splitlines()[1:]
        guard_line = [ln for ln in src.splitlines()
                      if "if not args.no_save and live and not weekend:" in ln][0]
        g = len(guard_line) - len(guard_line.lstrip())
        for ln in between:
            if ln.strip():
                self.assertGreater(len(ln) - len(ln.lstrip()), g, ln)
        self.assertIn("download_history=not args.no_save", src)
        self.assertIn("positioning_history=True", src)


# --------------------------------------------------------------------------
# What the card says
# --------------------------------------------------------------------------

class Story(unittest.TestCase):

    def why(self, share, history, previous=None):
        from wagmacro.explain.story import why_positioning
        from wagmacro.model.aggregate import build_reading
        d = date(2026, 12, 16)
        comp = score_positioning(Currency.GBP, reading(Currency.GBP, d, share), d,
                                 history=history)
        r = build_reading(Currency.GBP, [comp], derived=False)
        return comp, why_positioning(r, previous)

    def test_net_long_but_low_leans_against_and_says_both(self):
        comp, w = self.why(0.021, [0.03 + i / 1000 for i in range(147)] + [0.0] * 9)
        self.assertEqual(comp.value, -3)
        self.assertIn("long (betting up) 2%", w.detail)
        self.assertIn("That is the 6th percentile of the last 3 years.", w.detail)
        self.assertIn("leans against GBP", w.effect)
        self.assertIn("less GBP than usual for the last 3 years", w.effect)

    def test_mid_range_and_high(self):
        _, w = self.why(0.0, hist())
        self.assertIn("no push either way", w.effect)
        _, w = self.why(0.15, hist())
        self.assertIn("leans in GBP's favour", w.effect)
        _, w = self.why(-0.5, hist())
        self.assertIn("That is the lowest of the last 3 years.", w.detail)

    def test_week_move_is_kept(self):
        _, w = self.why(0.15, hist(), previous=(date(2026, 12, 9), 0.05))
        self.assertIn("This week they bought GBP.", w.effect)
        _, w = self.why(0.15, hist(), previous=(date(2026, 12, 9), 0.25))
        self.assertIn("This week they sold GBP.", w.effect)

    def test_level_fallback_keeps_the_old_wording(self):
        _, w = self.why(-0.10, None)
        self.assertNotIn("percentile", w.detail)
        self.assertEqual(w.effect, "This leans against GBP.")


class Version(unittest.TestCase):

    def test_methodology_bumped(self):
        self.assertEqual(config.METHODOLOGY_VERSION, "1.1.0")


if __name__ == "__main__":
    unittest.main()
