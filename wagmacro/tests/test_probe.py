"""Offline tests for the actuals probe's matching logic.

The probe's verdict on biquote is only as good as its pairing of events
across the two feeds. A wrong pairing would print a forecast mismatch
and blame the source for our own bug — so the pairing is tested here
against hand-built events shaped like each feed.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from wagmacro.core.types import Currency
from wagmacro.ingest.calendar import EventReading
from wagmacro.probe.actuals import (Fetched, as_list, ff_country, has_actual,
                                    match, parse_time, similarity, tokens)

ET = timezone(timedelta(hours=-5))


def ff(cur, title, when, impact=3):
    return EventReading(cur, title, when, impact, None, None)


def bq(cur, name, iso, actual=None, forecast=None, cc=None):
    e = {"currency": cur, "name": name, "time": iso,
         "actual": actual, "forecast": forecast, "importance": "high"}
    if cc:
        e["countryCode"] = cc
    return e


class Names(unittest.TestCase):

    def test_unit_suffixes_normalise(self):
        self.assertIn("mom", tokens("CPI m/m"))
        self.assertIn("mom", tokens("CPI Month-over-Month"))
        self.assertIn("yoy", tokens("Core CPI y/y"))

    def test_similarity_prefers_the_right_cpi(self):
        mm = similarity("CPI m/m", "CPI MoM")
        yy = similarity("CPI m/m", "CPI YoY")
        self.assertGreater(mm, yy)


class Matching(unittest.TestCase):

    def test_same_minute_pairs_by_name(self):
        t = datetime(2026, 12, 10, 8, 30, tzinfo=ET)          # 13:30 UTC
        ffs = [ff(Currency.USD, "CPI m/m", t),
               ff(Currency.USD, "CPI y/y", t),
               ff(Currency.USD, "Core CPI m/m", t)]
        bqs = [bq("USD", "Core CPI MoM", "2026-12-10T13:30:00Z", 0.3),
               bq("USD", "CPI YoY", "2026-12-10T13:30:00Z", 3.1),
               bq("USD", "CPI MoM", "2026-12-10T13:30:00Z", 0.2)]
        pairs = {m.ff.title: m.bq["name"] for m in match(ffs, bqs)}
        self.assertEqual(pairs, {"CPI m/m": "CPI MoM",
                                 "CPI y/y": "CPI YoY",
                                 "Core CPI m/m": "Core CPI MoM"})

    def test_currency_and_time_must_both_agree(self):
        t = datetime(2026, 12, 10, 8, 30, tzinfo=ET)
        ffs = [ff(Currency.CAD, "Employment Change", t)]
        bqs = [bq("USD", "Employment Change", "2026-12-10T13:30:00Z"),
               bq("CAD", "Employment Change", "2026-12-10T14:30:00Z")]
        self.assertIsNone(match(ffs, bqs)[0].bq)

    def test_one_minute_skew_still_matches(self):
        t = datetime(2026, 12, 10, 8, 30, tzinfo=ET)
        m = match([ff(Currency.USD, "Unemployment Claims", t)],
                  [bq("USD", "Initial Jobless Claims", "2026-12-10T13:31:00Z")])
        self.assertIsNotNone(m[0].bq)

    def test_each_biquote_event_used_once(self):
        t = datetime(2026, 12, 10, 8, 30, tzinfo=ET)
        ffs = [ff(Currency.USD, "CPI m/m", t), ff(Currency.USD, "CPI y/y", t)]
        bqs = [bq("USD", "CPI MoM", "2026-12-10T13:30:00Z")]
        got = [m.bq for m in match(ffs, bqs)]
        self.assertEqual(sum(g is not None for g in got), 1)


class Countries(unittest.TestCase):

    def test_ff_country(self):
        t = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(ff_country(ff(Currency.EUR, "CPI Flash Estimate y/y", t)), "EU")
        self.assertEqual(ff_country(ff(Currency.EUR, "German Prelim CPI m/m", t)), "DE")
        self.assertEqual(ff_country(ff(Currency.EUR, "Italian Prelim CPI m/m", t)), "IT")
        self.assertEqual(ff_country(ff(Currency.USD, "CPI y/y", t)), "US")

    def test_eurozone_cpi_not_paired_with_italy(self):
        # 1 Dec 2026: both published at 10:00 UTC. v1 paired them wrongly.
        t = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        ffs = [ff(Currency.EUR, "CPI Flash Estimate y/y", t),
               ff(Currency.EUR, "Italian Prelim CPI y/y", t)]
        bqs = [bq("EUR", "CPI y/y", "2026-12-01T10:00:00Z", 1.9, cc="IT"),
               bq("EUR", "CPI y/y", "2026-12-01T10:00:00Z", 3.7, cc="EU")]
        got = {m.ff.title: (m.bq["countryCode"], m.bq["actual"])
               for m in match(ffs, bqs)}
        self.assertEqual(got["CPI Flash Estimate y/y"], ("EU", 3.7))
        self.assertEqual(got["Italian Prelim CPI y/y"], ("IT", 1.9))

    def test_wrong_country_is_no_match(self):
        t = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        m = match([ff(Currency.EUR, "CPI Flash Estimate y/y", t)],
                  [bq("EUR", "CPI y/y", "2026-12-01T10:00:00Z", 1.9, cc="IT")])
        self.assertIsNone(m[0].bq)


class Parsing(unittest.TestCase):

    def test_times(self):
        self.assertEqual(parse_time("2026-12-10T13:30:00Z"),
                         datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc))
        self.assertIsNone(parse_time("not a time"))
        self.assertIsNone(parse_time(None))

    def test_actual_zero_counts_as_filled(self):
        self.assertTrue(has_actual({"actual": 0}))
        self.assertTrue(has_actual({"actual": 0.0}))
        self.assertFalse(has_actual({"actual": None}))
        self.assertFalse(has_actual(None))

    def test_json_shapes(self):
        f = lambda body: Fetched("u", 200, 0.0, body)       # noqa: E731
        self.assertEqual(as_list(f(b'[{"a":1}]')), [{"a": 1}])
        self.assertEqual(as_list(f(b'{"data":[{"a":1}]}')), [{"a": 1}])
        self.assertIsNone(as_list(f(b"<html>blocked</html>")))
        self.assertIsNone(as_list(f(b'{"error":"x"}')))


if __name__ == "__main__":
    unittest.main()
