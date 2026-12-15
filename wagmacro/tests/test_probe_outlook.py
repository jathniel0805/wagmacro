"""The outlook probe's helpers, offline."""

from __future__ import annotations

import json
import unittest

from wagmacro.probe import outlook as O


class Mentions(unittest.TestCase):

    def test_each_currency(self):
        got = O.mentions([
            "SNB keeps rates at zero, warns on franc strength",
            "PBOC sets yuan fixing at 7.18, stronger than expected",
            "MAS keeps Singapore dollar policy band unchanged",
            "China's exports beat forecasts",
            "Fed's Waller says cuts can wait",
        ])
        self.assertEqual(len(got["CHF"]), 1)
        self.assertEqual(len(got["CNH"]), 2)
        self.assertEqual(len(got["SGD"]), 1)

    def test_no_false_hits_on_lookalikes(self):
        got = O.mentions(["Massive selloff in tech", "Chinatown parade",
                          "Swissair history"])
        self.assertEqual(got["SGD"], [])        # "Massive" is not MAS
        self.assertEqual(got["CNH"], [])        # "Chinatown" is not China
        self.assertEqual(got["CHF"], [])        # "Swissair" is not Swiss


class Calendar(unittest.TestCase):

    def test_counts_by_country(self):
        body = json.dumps([
            {"title": "SNB Policy Rate", "country": "CHF", "impact": "High"},
            {"title": "CPI m/m", "country": "CHF", "impact": "Medium"},
            {"title": "Trade Balance", "country": "CHF", "impact": "Low"},
            {"title": "Caixin Manufacturing PMI", "country": "CNY", "impact": "Medium"},
            {"title": "CPI y/y", "country": "USD", "impact": "High"},
        ])
        c = O.calendar_counts(body)
        self.assertEqual((c["CHF"].high, c["CHF"].medium, c["CHF"].low), (1, 1, 1))
        self.assertEqual(c["CHF"].titles, ("H SNB Policy Rate", "M CPI m/m"))
        self.assertEqual(c["CNH"].medium, 1)
        self.assertEqual((c["SGD"].high, c["SGD"].medium), (0, 0))
        self.assertEqual(O.calendar_counts("<html>"), {})
        self.assertEqual(O.calendar_counts('{"a":1}'), {})


class Verdict(unittest.TestCase):

    def test_verdicts(self):
        self.assertEqual(O.verdict(1, 0, 2), "READY")
        self.assertEqual(O.verdict(0, 5, 1), "READY")
        self.assertEqual(O.verdict(0, 9, 0), "NEWS ONLY")
        self.assertEqual(O.verdict(0, 4, 3), "THIN")
        self.assertEqual(O.verdict(1, 0, None), "READY")

    def test_every_candidate_is_http_and_known_currency(self):
        for who, ccy, url in O.CANDIDATES + O.INDEX_PAGES:
            self.assertIn(ccy, O.MENTIONS)
            self.assertRegex(url, r"^https?://")


if __name__ == "__main__":
    unittest.main()
