"""The quant probe's helpers, offline."""

from __future__ import annotations

import json
import math
import unittest
from datetime import date, timedelta

from wagmacro.probe import quant as Q


class Parsers(unittest.TestCase):

    def test_yahoo_daily(self):
        body = json.dumps({"chart": {"result": [{"timestamp": [1797300000, 1797386400],
                           "indicators": {"quote": [{"close": [6000.5, None]}]}}]}})
        got = Q.parse_yahoo_daily(body)
        self.assertEqual(list(got.values()), [6000.5])
        self.assertEqual(Q.parse_yahoo_daily("nope"), {})

    def test_fred(self):
        got = Q.parse_fred("observation_date,SP500\n2026-12-15,6012.3\n2026-12-16,.\n")
        self.assertEqual(got, {date(2026, 12, 15): 6012.3})


class Momentum(unittest.TestCase):

    def test_pct_and_score(self):
        moves = [math.log(1.0005)] * 63           # +0.05% a day
        pct = Q.momentum_pct(moves)
        self.assertAlmostEqual(pct, (1.0005 ** 63 - 1) * 100)
        self.assertEqual(Q.momentum_score(pct), 2)  # about +3.2%
        self.assertIsNone(Q.momentum_pct(moves[:10]))
        self.assertEqual([Q.momentum_score(x) for x in (2.0, 1.5, 0.9, -1.0, -2.5, None)],
                         [2, 1, 0, -1, -2, 0])


class Beta(unittest.TestCase):

    def test_slope(self):
        d0 = date(2026, 9, 1)
        mkt = {d0 + timedelta(days=i): 0.01 * ((i * 7) % 5 - 2) for i in range(70)}
        haven = {d: -0.2 * v for d, v in mkt.items()}
        self.assertAlmostEqual(Q.beta(haven, mkt), -0.2)
        self.assertIsNone(Q.beta(haven, {}))

    def test_regime_and_score(self):
        self.assertEqual(Q.regime(22, 0.5), "risk-off")
        self.assertEqual(Q.regime(16, -2.5), "risk-off")
        self.assertEqual(Q.regime(14, 1.2), "risk-on")
        self.assertEqual(Q.regime(17, 0.3), "neutral")
        self.assertEqual(Q.regime(None, 1.0), "neutral")
        self.assertEqual(Q.beta_score(-0.2, "risk-off"), 1)    # haven in a scare
        self.assertEqual(Q.beta_score(0.3, "risk-off"), -1)
        self.assertEqual(Q.beta_score(0.3, "risk-on"), 1)
        self.assertEqual(Q.beta_score(-0.2, "risk-on"), -1)
        self.assertEqual(Q.beta_score(0.01, "risk-off"), 0)    # too small to call
        self.assertEqual(Q.beta_score(0.3, "neutral"), 0)

    def test_daily_returns(self):
        r = Q.daily_returns({date(2026, 1, 1): 100.0, date(2026, 1, 2): 110.0})
        self.assertAlmostEqual(r[date(2026, 1, 2)], math.log(1.1))


if __name__ == "__main__":
    unittest.main()
