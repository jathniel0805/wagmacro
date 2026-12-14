"""Tests for actual results: attaching, formatting, and the surprise call.

The two things these protect above all:

  1. Actuals are DISPLAY ONLY. Attaching them must never change a score
     — tested end to end through cli.run with the network replaced.
  2. A small error in the unofficial feed cannot flip a verdict. The
     1 Dec 2026 eurozone CPI case (feed 3.8, Eurostat 3.7, forecast 3.8)
     must read "in line" either way.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from wagmacro.core.types import Currency
from wagmacro.explain.surprise import threshold, verdict
from wagmacro.explain.week import lines_for
from wagmacro.ingest.actuals import (attach, days_spanned, format_like,
                                     plausible, style)
from wagmacro.ingest.calendar import EventReading

UTC = timezone.utc


def ev(cur, title, when, forecast=None, previous=None, ftext="", ptext=""):
    return EventReading(cur, title, when, 3, forecast, previous,
                        forecast_text=ftext, previous_text=ptext)


def bq(cc, cur, name, iso, actual):
    return {"countryCode": cc, "currency": cur, "name": name, "time": iso,
            "actual": actual, "importance": "high"}



def _no_news(now):
    """The news feeds replaced too: these tests are about other things."""
    from wagmacro.core.types import SourceStamp
    return [], SourceStamp(name="news", url="u", retrieved_at=now, data_dated=None,
                           transport="http", ok=True, detail="none in test")

class Formatting(unittest.TestCase):

    def test_written_like_the_forecast(self):
        self.assertEqual(format_like(0.3, "0.5%"), "0.3%")
        self.assertEqual(format_like(150, "92K"), "150K")
        self.assertEqual(format_like(7.739, "7.44M"), "7.74M")
        self.assertEqual(format_like(55.4, "55.0"), "55.4")
        self.assertEqual(format_like(3.25, ""), "3.25")

    def test_style(self):
        self.assertEqual(style("2.4%"), (1, "%"))
        self.assertEqual(style("-12.4B"), (1, "B"))
        self.assertEqual(style("92K"), (0, "K"))
        self.assertEqual(style(""), (0, ""))

    def test_scale_check(self):
        self.assertTrue(plausible(7.739, 7.44))
        self.assertFalse(plausible(7739.0, 7.44))       # a units mix-up
        self.assertFalse(plausible(0.0074, 7.44))
        self.assertTrue(plausible(-0.3, 0.0))           # nothing to compare
        self.assertTrue(plausible(0.3, None))


class Attaching(unittest.TestCase):

    def test_copy_gets_actual_originals_untouched(self):
        t = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
        ff = [ev(Currency.EUR, "CPI Flash Estimate y/y", t, 3.8, 4.0, "3.8%", "4.0%"),
              ev(Currency.EUR, "Italian Prelim CPI y/y", t, 1.8, 2.0, "1.8%", "2.0%")]
        feed = [bq("IT", "EUR", "CPI y/y", "2026-12-01T10:00:00Z", 1.9),
                bq("EU", "EUR", "CPI y/y", "2026-12-01T10:00:00Z", 3.7)]
        shown, added = attach(ff, feed)
        self.assertEqual(added, 2)
        self.assertIsNone(ff[0].actual)                  # original untouched
        self.assertFalse(ff[0].actual_unofficial)
        by_title = {e.title: e for e in shown}
        self.assertEqual(by_title["CPI Flash Estimate y/y"].actual_text, "3.7%")
        self.assertEqual(by_title["Italian Prelim CPI y/y"].actual_text, "1.9%")
        self.assertTrue(by_title["CPI Flash Estimate y/y"].actual_unofficial)

    def test_wrong_scale_is_dropped(self):
        t = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
        ff = [ev(Currency.USD, "JOLTS Job Openings", t, 7.44, 7.52, "7.44M", "7.52M")]
        shown, added = attach(ff, [bq("US", "USD", "JOLTS Job Openings",
                                      "2026-12-01T15:00:00Z", 7739000.0)])
        self.assertEqual(added, 0)
        self.assertIsNone(shown[0].actual)

    def test_no_actual_yet(self):
        t = datetime(2026, 12, 4, 13, 30, tzinfo=UTC)
        ff = [ev(Currency.USD, "Non-Farm Employment Change", t, 92, 119, "92K", "119K")]
        shown, added = attach(ff, [bq("US", "USD", "Nonfarm Payrolls",
                                      "2026-12-04T13:30:00Z", None)])
        self.assertEqual(added, 0)
        self.assertIsNone(shown[0].actual)

    def test_days_spanned_stops_today(self):
        evs = [ev(Currency.USD, "x", datetime(2026, 11, 29, 23, 0, tzinfo=UTC))]
        now = datetime(2026, 12, 2, 1, 0, tzinfo=UTC)
        days = days_spanned(evs, now)
        self.assertEqual([d.day for d in days], [29, 30, 1, 2])


class Verdicts(unittest.TestCase):

    def test_eurozone_cpi_reads_in_line_whichever_number_is_right(self):
        feed_says = verdict("CPI Flash Estimate y/y", Currency.EUR, 3.8, 3.8, 1, "%")
        truth_says = verdict("CPI Flash Estimate y/y", Currency.EUR, 3.7, 3.8, 1, "%")
        self.assertTrue(feed_says.startswith("In line"))
        self.assertTrue(truth_says.startswith("In line"))
        self.assertIn("0.1% below forecast", truth_says)

    def test_clear_miss_and_direction(self):
        v = verdict("GDP q/q", Currency.AUD, 0.3, 0.5, 1, "%")
        self.assertEqual(v, "Missed by 0.2% — worse than forecast → usually AUD ▼")

    def test_inverted_indicator(self):
        # A HIGHER unemployment rate is the bad side.
        v = verdict("Unemployment Rate", Currency.USD, 4.3, 4.1, 1, "%")
        self.assertTrue(v.startswith("Missed by 0.2%"))
        self.assertIn("USD ▼", v)
        v = verdict("Unemployment Rate", Currency.USD, 3.9, 4.1, 1, "%")
        self.assertIn("USD ▲", v)

    def test_nfp_beat(self):
        v = verdict("Non-Farm Employment Change", Currency.USD, 150, 92, 0, "K")
        self.assertEqual(v, "Beat by 58K — better than forecast → usually USD ▲")

    def test_pmi_small_gap_is_in_line(self):
        v = verdict("ISM Manufacturing PMI", Currency.USD, 55.4, 55.0, 1, "")
        self.assertEqual(v, "In line — 0.4 above forecast, under the 1.0 surprise mark")

    def test_units_mixup_says_nothing(self):
        self.assertEqual(verdict("ISM Services PMI", Currency.USD, 5520.0, 54.6, 1, ""),
                         "Released")

    def test_unlisted_type_and_missing_forecast(self):
        self.assertEqual(verdict("Trade Balance", Currency.AUD, 5.1, 4.0, 1, "B"),
                         "Released")
        self.assertIn("no forecast", verdict("CPI y/y", Currency.GBP, 2.0, None))
        self.assertEqual(verdict("CPI y/y", Currency.GBP, None, 2.0), "")

    def test_thresholds_specific_first(self):
        self.assertEqual(threshold("Unemployment Rate"), 0.2)
        self.assertEqual(threshold("Tokyo Core CPI y/y"), 0.2)
        self.assertEqual(threshold("ADP Non-Farm Employment Change"), 50.0)
        self.assertIsNone(threshold("Unemployment Claims"))

    def test_line_carries_verdict_and_mark(self):
        t = datetime(2026, 12, 2, 0, 30, tzinfo=UTC)
        ff = [ev(Currency.AUD, "GDP q/q", t, 0.5, 0.4, "0.5%", "0.4%")]
        shown, _ = attach(ff, [bq("AU", "AUD", "GDP q/q", "2026-12-02T00:30:00Z", 0.3)])
        line = lines_for(Currency.AUD, shown, t + timedelta(hours=1))[0]
        self.assertTrue(line.done and line.unofficial)
        self.assertEqual(line.actual, "0.3%")
        self.assertIn("Missed by 0.2%", line.verdict)


class FlagLabel(unittest.TestCase):

    def _reading(self, conf_by_kind):
        from wagmacro.core.types import (Band, ComponentKind, ComponentScore,
                                         CurrencyReading)
        comps = tuple(ComponentScore(k, 0, "", c) for k, c in conf_by_kind.items())
        return CurrencyReading(Currency.GBP, comps, 0, Band.NEUTRAL)

    def test_calendar_only_gap_gets_the_plain_label(self):
        from wagmacro.core.types import ComponentKind as K, Confidence as C
        from wagmacro.render.viewmodel import _flag_label
        r = self._reading({K.RATES: C.OK, K.POSITIONING: C.OK, K.CALENDAR: C.PARTIAL})
        self.assertEqual(_flag_label(r), "CALENDAR: FORECASTS ONLY")

    def test_a_real_gap_still_says_degraded(self):
        from wagmacro.core.types import ComponentKind as K, Confidence as C
        from wagmacro.render.viewmodel import _flag_label
        r = self._reading({K.RATES: C.STALE, K.POSITIONING: C.OK, K.CALENDAR: C.PARTIAL})
        self.assertEqual(_flag_label(r), "DEGRADED")
        r = self._reading({K.RATES: C.UNAVAILABLE, K.POSITIONING: C.OK, K.CALENDAR: C.OK})
        self.assertEqual(_flag_label(r), "DEGRADED")


class ScoresNeverMove(unittest.TestCase):
    """cli.run end to end, network replaced: the same board must come out
    whether the actuals feed returns results or nothing at all."""

    FF = json.dumps([
        {"title": "GDP q/q", "country": "AUD", "date": "2026-12-02T11:30:00+11:00",
         "impact": "High", "forecast": "0.5%", "previous": "0.4%"},
        {"title": "CPI Flash Estimate y/y", "country": "EUR",
         "date": "2026-12-01T10:00:00+00:00", "impact": "High",
         "forecast": "3.8%", "previous": "4.0%"},
    ])

    def _run(self, feed):
        from wagmacro import cli
        from wagmacro.core.types import RawPayload, SourceStamp
        from wagmacro.ingest import yields as ymod
        now = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)

        def fake_fetch(name, url, *, allow_cache=True):
            body = {"calendar": self.FF}.get(name, "")
            return RawPayload(stamp=SourceStamp(name=name, url=url, retrieved_at=now,
                                                data_dated=None, transport="http",
                                                ok=bool(body)), body=body)

        def fake_actuals(days, when):
            return feed, SourceStamp(name="actuals", url="u", retrieved_at=when,
                                     data_dated=None, transport="http", ok=True)

        empty = ymod.YieldSet(as_of=now.date(), points={}, verified_source=True)
        with mock.patch.object(cli.transport, "fetch", fake_fetch), \
             mock.patch.object(cli.transport, "host_reachable", lambda h: True), \
             mock.patch.object(cli.yields_mod, "fetch_all", lambda a: (empty, {})), \
             mock.patch.object(cli.actuals_mod, "fetch", fake_actuals), \
             mock.patch.object(cli.news_mod, "fetch", _no_news):
            return cli.run(now.date(), sample=False, now=now)

    def test_actuals_change_the_cards_not_the_scores(self):
        feed = [bq("AU", "AUD", "GDP q/q", "2026-12-02T00:30:00Z", 0.3),
                bq("EU", "EUR", "CPI y/y", "2026-12-01T10:00:00Z", 3.7)]
        with_board, _, _, with_disp = self._run(feed)
        without_board, _, _, without_disp = self._run([])

        def scores(b):
            return [(r.currency, r.total, r.band,
                     [(c.kind, c.value, c.confidence) for c in r.components])
                    for r in b.readings]

        self.assertEqual(scores(with_board), scores(without_board))
        self.assertEqual(sum(e.actual is not None for e in with_disp.events), 2)
        self.assertEqual(sum(e.actual is not None for e in without_disp.events), 0)
        self.assertIn("2 results attached", with_board.sources["actuals"].detail)


if __name__ == "__main__":
    unittest.main()
