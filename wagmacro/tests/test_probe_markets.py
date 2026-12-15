"""The markets probe's parsers and verdicts, offline."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timedelta, timezone

from wagmacro.probe import markets as M

UTC = timezone.utc
NOW = datetime(2026, 12, 16, 2, 0, tzinfo=UTC)

TRADED = {   # Jath's 21 crosses of the seven majors, plus the CHF seven
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NZDUSD", "USDCAD", "EURGBP",
    "EURJPY", "EURAUD", "EURNZD", "EURCAD", "GBPJPY", "GBPAUD", "GBPNZD",
    "GBPCAD", "AUDJPY", "AUDNZD", "AUDCAD", "NZDJPY", "NZDCAD", "CADJPY",
    "USDCHF", "EURCHF", "GBPCHF", "AUDCHF", "NZDCHF", "CADCHF", "CHFJPY",
}

ECB_CSV = (
    "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE,"
    "OBS_STATUS,TITLE\n"
    "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-12-15,1.0900,A,\"US dollar, euro\"\n"
    "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-12-14,1.0800,A,x\n"
    "EXR.D.CHF.EUR.SP00.A,D,CHF,EUR,SP00,A,2026-12-14,0.9300,A,x\n"
    "EXR.D.CHF.EUR.SP00.A,D,CHF,EUR,SP00,A,2026-12-15,0.9400,A,x\n"
    "EXR.D.CHF.EUR.SP00.A,D,CHF,EUR,SP00,A,2026-12-12,,A,x\n"
)


class Lists(unittest.TestCase):

    def test_pairs_are_the_28_traded(self):
        self.assertEqual(set(M.pairs()), TRADED)
        self.assertEqual(len(M.pairs()), 28)

    def test_every_instrument(self):
        codes = [i.code for i in M.instruments()]
        self.assertEqual(len(codes), 39)
        self.assertEqual(len(set(codes)), 39)
        for want in ("XAUUSD", "XAGUSD", "WTI", "BRENT", "SPX", "NIKKEI",
                     "DAX", "VIX", "US10Y", "COPPER", "BTCUSD"):
            self.assertIn(want, codes)
        for i in M.instruments():
            self.assertIn(i.kind, M.TOLERANCE)


class Parsers(unittest.TestCase):

    def test_ecb_by_column_name(self):
        s = M.parse_ecb(ECB_CSV)
        self.assertEqual(s["USD"], [(date(2026, 12, 14), 1.08),
                                    (date(2026, 12, 15), 1.09)])
        self.assertEqual(len(s["CHF"]), 2)          # blank value skipped
        self.assertEqual(M.parse_ecb("garbage"), {})
        self.assertEqual(M.parse_ecb(""), {})

    def test_usd_per(self):
        s = M.parse_ecb(ECB_CSV)
        chf = M.usd_per(s, "CHF")
        self.assertAlmostEqual(chf[date(2026, 12, 15)], 1.09 / 0.94)
        self.assertEqual(M.usd_per(s, "EUR")[date(2026, 12, 14)], 1.08)

    def test_correlation(self):
        d0 = date(2026, 1, 1)
        a = {d0 + timedelta(days=i): 1 + 0.01 * ((i * 7) % 5) for i in range(30)}
        b = {k: v * 2 for k, v in a.items()}
        c = {k: 1 / v for k, v in a.items()}
        self.assertAlmostEqual(M.correlation(a, b), 1.0)
        self.assertAlmostEqual(M.correlation(a, c), -1.0)
        self.assertIsNone(M.correlation(a, b, days=40))   # too few days

    def test_yahoo(self):
        body = json.dumps({"chart": {"result": [{
            "timestamp": [1797300000, 1797303600, 1797307200],
            "indicators": {"quote": [{"close": [1.08, 1.09, None]}]}}]}})
        q = M.parse_yahoo(body)
        self.assertEqual(q.price, 1.09)
        self.assertEqual(q.bars, 2)
        self.assertEqual(q.when, datetime.fromtimestamp(1797303600, UTC))
        self.assertIsNone(M.parse_yahoo('{"chart":{"result":null}}'))
        self.assertIsNone(M.parse_yahoo("<html>"))

    def test_stooq_warsaw_time(self):
        body = ("Symbol,Date,Time,Open,High,Low,Close,Volume\n"
                "EURUSD,2026-12-15,22:00:12,1.08,1.09,1.07,1.0874,0\n")
        q = M.parse_stooq(body)
        self.assertEqual(q.price, 1.0874)
        self.assertEqual(q.when, datetime(2026, 12, 15, 21, 0, 12, tzinfo=UTC))
        self.assertIsNone(M.parse_stooq(
            "Symbol,Date,Time,Open,High,Low,Close,Volume\n"
            "XXX,N/D,N/D,N/D,N/D,N/D,N/D,N/D\n"))

    def test_coingecko(self):
        q = M.parse_coingecko('{"bitcoin":{"usd":97000.5,"last_updated_at":1797300000}}')
        self.assertEqual(q.price, 97000.5)
        self.assertIsNone(M.parse_coingecko("{}"))


class Verdicts(unittest.TestCase):

    def test_freshness(self):
        q = lambda h: M.Quote(1.0, NOW - timedelta(hours=h))   # noqa: E731
        self.assertEqual(M.freshness(q(1), NOW), "live")
        self.assertEqual(M.freshness(q(10), NOW), "today")
        self.assertEqual(M.freshness(q(30), NOW), "old")
        self.assertEqual(M.freshness(None, NOW), "none")

    def test_agree(self):
        self.assertTrue(M.agree("fx", 1.0874, 1.0880))
        self.assertFalse(M.agree("fx", 1.0874, 1.0974))
        self.assertTrue(M.agree("spot", 2684.0, 2700.0))    # future vs spot

    def test_verdict(self):
        self.assertEqual(M.verdict(39, 39, 39), "PASS")
        self.assertEqual(M.verdict(36, 39, 30), "PASS")
        self.assertEqual(M.verdict(20, 39, 20), "PARTIAL")
        self.assertEqual(M.verdict(39, 39, 5), "PARTIAL")
        self.assertEqual(M.verdict(0, 39, 0), "FAIL")


if __name__ == "__main__":
    unittest.main()
