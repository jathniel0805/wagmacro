"""Pairs monitor and risk mood: the trading day, the moves, the board's
expectation, the risk signals, the fallbacks, and the page."""

from __future__ import annotations

import json
import re
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from wagmacro.explain import markets as mk
from wagmacro.ingest import prices as P
from wagmacro.render import html, viewmodel

UTC = timezone.utc
H = timedelta(hours=1)


def bars(start: datetime, end: datetime, price, spread=0.0005):
    """Hourly bars from start (inclusive) to end (exclusive); price(t)."""
    out, t = [], start
    while t < end:
        c = price(t)
        out.append(P.Bar(t, c * (1 + spread), c * (1 - spread), c))
        t += H
    return tuple(out)


# Tue 15 Dec 2026, 08:30 UTC = 16:30 Manila. The trading day began
# Mon 14 Dec 22:00 UTC (17:00 New York, EST).
NOW = datetime(2026, 12, 15, 8, 30, tzinfo=UTC)
DAY = datetime(2026, 12, 14, 22, 0, tzinfo=UTC)
LONDON = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)


def step(before: float, after: float, at: datetime = DAY):
    return lambda t: before if t < at else after


def prices(code, before, after, start=NOW - timedelta(days=30), end=NOW):
    return P.Prices(code, bars(start, end, step(before, after)), "yahoo")


class TradingDay(unittest.TestCase):

    def test_winter_and_summer(self):
        self.assertEqual(mk.day_start(NOW), DAY)
        summer = datetime(2027, 7, 14, 3, 0, tzinfo=UTC)
        self.assertEqual(mk.day_start(summer),
                         datetime(2027, 7, 13, 21, 0, tzinfo=UTC))   # 17:00 EDT

    def test_weekend_belongs_to_friday(self):
        fri_close = datetime(2026, 12, 18, 22, 0, tzinfo=UTC)
        for t in (datetime(2026, 12, 19, 3, 0, tzinfo=UTC),          # Sat
                  datetime(2026, 12, 20, 15, 0, tzinfo=UTC)):        # Sun, before open
            self.assertEqual(mk.day_start(t), fri_close)
        self.assertEqual(mk.day_start(datetime(2026, 12, 20, 23, 0, tzinfo=UTC)),
                         datetime(2026, 12, 20, 22, 0, tzinfo=UTC))  # Sun open


class Moves(unittest.TestCase):

    def test_today_since_the_new_york_close(self):
        m = mk.move(prices("EURUSD", 1.1000, 1.1110), NOW, LONDON)
        self.assertAlmostEqual(m.pct, 1.0, places=6)
        self.assertAlmostEqual(m.change, 0.0110, places=9)
        self.assertTrue(m.live)
        self.assertAlmostEqual(m.session_pct, 0.0)          # flat since London
        self.assertAlmostEqual(m.usual, 1.1000 * 0.001, places=9)

    def test_session_move(self):
        # On-the-hour bars as Yahoo sends them; the last is the hour in
        # progress (08:00-09:00), which started at the London open.
        p = P.Prices("EURUSD", bars(datetime(2026, 11, 15, 8, 0, tzinfo=UTC),
                                    datetime(2026, 12, 15, 9, 0, tzinfo=UTC),
                                    step(1.10, 1.111, LONDON)), "yahoo")
        m = mk.move(p, NOW, LONDON)
        self.assertAlmostEqual(m.session_pct, 1.0, places=6)
        self.assertAlmostEqual(m.pct, 1.0, places=6)

    def test_index_that_has_not_opened_shows_last_session(self):
        # S&P bars stop at Mon 21:00 UTC; the Monday session rose 2%.
        mon_open = datetime(2026, 12, 14, 14, 0, tzinfo=UTC)
        p = P.Prices("SPX", bars(NOW - timedelta(days=30),
                                 datetime(2026, 12, 14, 21, 0, tzinfo=UTC),
                                 step(100.0, 102.0, mon_open)), "yahoo")
        m = mk.move(p, NOW, LONDON)
        self.assertFalse(m.live)
        self.assertAlmostEqual(m.pct, 2.0, places=6)
        self.assertIsNone(m.session_pct)

    def test_flat_is_a_quarter_of_the_usual_range(self):
        # Usual range = 0.1% of price; 0.02% move is flat, 0.05% is not.
        self.assertTrue(mk.move(prices("EURUSD", 1.1, 1.1 * 1.0002), NOW, None).flat)
        self.assertFalse(mk.move(prices("EURUSD", 1.1, 1.1 * 1.0005), NOW, None).flat)

    def test_day_position(self):
        p = P.Prices("EURUSD", bars(NOW - timedelta(days=3), NOW,
                                    lambda t: 1.0 + (t - DAY) / H * 0.001 if t >= DAY else 1.0,
                                    spread=0), "yahoo")
        self.assertAlmostEqual(mk.move(p, NOW, None).day_pos, 1.0)

    def test_fallbacks(self):
        ecb = P.Prices("EURUSD", (), "ecb", "ECB daily fix",
                       ((date(2026, 12, 11), 1.07), (date(2026, 12, 14), 1.0754)))
        m = mk.move(ecb, NOW, LONDON)
        self.assertAlmostEqual(m.price, 1.0754)
        self.assertAlmostEqual(m.pct, (1.0754 / 1.07 - 1) * 100)
        self.assertFalse(m.live)
        cg = P.Prices("BTCUSD", (P.Bar(NOW, 1, 1, 44000.0),), "coingecko", "CoinGecko")
        m = mk.move(cg, NOW, LONDON)
        self.assertEqual((m.price, m.pct), (44000.0, None))
        none = mk.move(P.Prices("DAX", (), "", "Yahoo HTTP 404"), NOW, LONDON)
        self.assertIsNone(none.price)


SCORES = {"USD": -2, "EUR": 3, "GBP": -4, "JPY": 1, "AUD": 0, "CAD": -1, "NZD": 2}


class Expectation(unittest.TestCase):

    def test_pairs(self):
        self.assertEqual(mk.expectation("EURUSD", SCORES), (1, "EUR +3 vs USD -2"))
        self.assertEqual(mk.expectation("GBPJPY", SCORES)[0], -1)
        exp, why = mk.expectation("AUDCAD", SCORES)
        self.assertEqual(exp, 0)
        self.assertIn("too close", why)

    def test_chf_has_no_view(self):
        for p in ("EURCHF", "USDCHF", "CHFJPY", "CADCHF"):
            self.assertEqual(mk.expectation(p, SCORES), (0, "CHF not scored yet"))

    def test_metals_and_oil(self):
        self.assertEqual(mk.expectation("XAUUSD", SCORES)[0], 1)     # USD −2
        self.assertEqual(mk.expectation("XAUUSD", {**SCORES, "USD": 3})[0], -1)
        self.assertEqual(mk.expectation("XAGUSD", {**SCORES, "USD": 1})[0], 0)
        self.assertEqual(mk.expectation("WTI", SCORES)[0], 0)

    def test_status(self):
        up = mk.move(prices("EURUSD", 1.1, 1.111), NOW, None)
        down = mk.move(prices("EURUSD", 1.1, 1.089), NOW, None)
        flat = mk.move(prices("EURUSD", 1.1, 1.1001), NOW, None)
        self.assertEqual(mk.row(up, SCORES).status, "in line")
        self.assertEqual(mk.row(down, SCORES).status, "against")
        self.assertEqual(mk.row(flat, SCORES).status, "flat")
        self.assertEqual(mk.row(up, {**SCORES, "EUR": -1}).status, "no view")
        none = mk.move(P.Prices("EURUSD", (), "", "x"), NOW, None)
        self.assertEqual(mk.row(none, SCORES).status, "no data")
        self.assertAlmostEqual(mk.row(down, SCORES).stretch, 0.011 / 0.0011, places=6)


def fx_moves(pct: dict[str, float]):
    """Moves for every pair from a per-currency % move (USD-relative)."""
    out = {}
    for code in P.pairs():
        b, q = code[:3], code[3:]
        chg = pct.get(b, 0.0) - pct.get(q, 0.0)
        out[code] = mk.Move(code, 1.0, chg / 100, chg, True, None, 0.01, 0.5, "yahoo")
    return out


def other(code, pct=None, change=None, price=1.0):
    return mk.Move(code, price, change, pct, True, None, None, 0.5, "yahoo")


class Strength(unittest.TestCase):

    def test_averages_across_pairs(self):
        s = mk.strength(fx_moves({"JPY": 0.8}))
        self.assertAlmostEqual(s["JPY"], 0.8)
        self.assertAlmostEqual(s["EUR"], -0.8 / 7)
        self.assertEqual(set(s), {"USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"})

    def test_ecb_rows_left_out(self):
        moves = fx_moves({"JPY": 0.8})
        moves["USDJPY"] = mk.Move("USDJPY", 1.0, 0.5, 50.0, False, None, None, None, "ecb")
        s = mk.strength(moves)
        self.assertAlmostEqual(s["USD"], 0.0)        # its JPY leg was left out
        self.assertAlmostEqual(s["JPY"], 0.8)


def risk_off():
    moves = fx_moves({"JPY": 0.6, "CHF": 0.4, "AUD": -0.6, "NZD": -0.5})
    moves.update({
        "SPX": other("SPX", -1.2), "NIKKEI": other("NIKKEI", -0.8),
        "DAX": other("DAX", -0.6), "VIX": other("VIX", change=3.1, price=24.6),
        "US10Y": other("US10Y", change=-0.07, price=4.86),
        "XAUUSD": other("XAUUSD", 0.8), "XAGUSD": other("XAGUSD", 0.1),
        "COPPER": other("COPPER", 0.4),
        "BTCUSD": other("BTCUSD", 0.1), "WTI": other("WTI", -1.1),
        "BRENT": other("BRENT", -0.9)})
    return moves


class Mood(unittest.TestCase):

    def test_risk_off(self):
        moves = risk_off()
        md = mk.mood(moves, mk.strength(moves))
        self.assertEqual(md.label, "Risk-off")
        self.assertEqual((md.off, md.on), (5, 0))
        self.assertIn("favours JPY and CHF", md.sentence)
        self.assertTrue(md.sentence.startswith("Stocks down, fear rising"))

    def test_four_is_only_mixed(self):
        moves = risk_off()
        moves["XAUUSD"] = other("XAUUSD", 0.1)
        md = mk.mood(moves, mk.strength(moves))
        self.assertEqual((md.label, md.off), ("Mixed", 4))
        self.assertIn("4 risk-off", md.sentence)

    def test_risk_on_and_copper_note(self):
        moves = fx_moves({"AUD": 0.6, "NZD": 0.5, "JPY": -0.5})
        moves.update({"SPX": other("SPX", 1.0), "VIX": other("VIX", change=-1.5),
                      "US10Y": other("US10Y", change=0.06), "XAUUSD": other("XAUUSD", -1.0),
                      "COPPER": other("COPPER", 1.0), "BTCUSD": other("BTCUSD", 3.0)})
        md = mk.mood(moves, mk.strength(moves))
        self.assertEqual((md.label, md.on), ("Risk-on", 7))
        self.assertIn("favours AUD, NZD and CAD", md.sentence)
        self.assertNotIn("scare", md.sentence)

    def test_missing_data_is_not_a_vote(self):
        md = mk.mood({}, {})
        self.assertEqual((md.label, md.on, md.off), ("Mixed", 0, 0))
        self.assertTrue(all(s.reading == "no data" for s in md.signals))

    def test_weekend_line(self):
        moves = risk_off()
        self.assertIn("Markets are shut",
                      mk.mood(moves, mk.strength(moves), weekend=True).sentence)

    def test_thresholds_are_the_documented_ones(self):
        self.assertEqual((mk.STOCKS_PCT, mk.VIX_POINTS, mk.YIELD_POINTS, mk.GOLD_PCT,
                          mk.COPPER_PCT, mk.BTC_PCT, mk.HAVEN_PCT, mk.MOOD_AT,
                          mk.FLAT_SHARE, mk.VIEW_GAP),
                         (0.4, 1.0, 0.05, 0.7, 0.7, 2.0, 0.3, 5, 0.25, 2))


class Ingest(unittest.TestCase):

    def test_instruments(self):
        self.assertEqual(len(P.pairs()), 28)
        self.assertEqual(len(P.INSTRUMENTS), 39)
        self.assertEqual(sum(i.kind == "fx" for i in P.INSTRUMENTS), 28)
        self.assertEqual(P.BY_CODE["USDJPY"].decimals, 3)

    def test_parse_yahoo_skips_bad_bars(self):
        body = json.dumps({"chart": {"result": [{
            "timestamp": [1797300000, 1797303600, 1797307200, 1797310800],
            "indicators": {"quote": [{"high": [1.2, None, 1.3, 1.0],
                                      "low": [1.1, 1.1, 1.2, 1.1],
                                      "close": [1.15, 1.2, 1.25, 1.05]}]}}]}})
        b = P.parse_yahoo(body)
        self.assertEqual([x.close for x in b], [1.15, 1.25])   # None and high<low dropped
        self.assertEqual(P.parse_yahoo("nope"), ())

    def test_ecb_pair(self):
        fx = {"USD": [(date(2026, 12, 14), 1.0754)],
              "JPY": [(date(2026, 12, 14), 174.07)],
              "CHF": [(date(2026, 12, 14), 0.9306)]}
        self.assertAlmostEqual(P._ecb_pair("EURUSD", fx)[0][1], 1.0754)
        self.assertAlmostEqual(P._ecb_pair("USDJPY", fx)[0][1], 174.07 / 1.0754)
        self.assertAlmostEqual(P._ecb_pair("CHFJPY", fx)[0][1], 174.07 / 0.9306)
        self.assertEqual(P._ecb_pair("GBPUSD", fx), ())

    def test_fetch_and_fallbacks(self):
        ok = json.dumps({"chart": {"result": [{"timestamp": [1797300000],
              "indicators": {"quote": [{"high": [2.0], "low": [1.0], "close": [1.5]}]}}]}})
        fx = {"USD": [(date(2026, 12, 11), 1.07), (date(2026, 12, 14), 1.0754)]}

        def get(url):
            if "coingecko" in url:
                return 200, '{"bitcoin":{"usd":44112,"last_updated_at":1797300000}}'
            if "EURUSD" in url or "BTC" in url or "%5EGDAXI" in url:
                return 404, ""
            return 200, ok
        got = P.fetch(fx, get=get)
        self.assertEqual(len(got), 39)
        self.assertEqual(got["GBPUSD"].source, "yahoo")
        self.assertEqual(got["EURUSD"].source, "ecb")
        self.assertIn("ECB", got["EURUSD"].note)
        self.assertEqual(got["BTCUSD"].source, "coingecko")
        self.assertEqual(got["DAX"].source, "")
        self.assertIn("404", got["DAX"].note)


class Page(unittest.TestCase):

    def view(self):
        moves = risk_off()
        moves["EURUSD"] = mk.Move("EURUSD", 1.0741, -0.005, -0.5, True, -0.1,
                                  0.006, 0.2, "yahoo")
        moves["DAX"] = mk.Move("DAX", None, None, None, False, None, None, None,
                               "", "Yahoo HTTP 404")
        return viewmodel.markets_view(moves, SCORES, NOW, "LONDON", False)

    def test_groups_and_counts(self):
        mv = self.view()
        titles = [t for t, _ in mv.monitor.groups]
        self.assertEqual(titles[0], "AGAINST THE BOARD")
        self.assertEqual(titles[-1], "METALS AND OIL · FUTURES")
        self.assertEqual(mv.monitor.session_title, "SINCE LONDON OPEN")
        against = dict(mv.monitor.groups)["AGAINST THE BOARD"]
        self.assertEqual(against[0].code, "EURUSD")
        self.assertEqual(mv.monitor.biggest, "Biggest divergence: EURUSD")
        self.assertIn("DAX", mv.monitor.missing)
        total = sum(n for _, n, _ in mv.monitor.counts)
        self.assertEqual(total, 32)
        nv = dict((r.code, r) for _, rows in mv.monitor.groups for r in rows)
        self.assertEqual(nv["EURCHF"].status, "No view")
        self.assertEqual(nv["XAUUSD"].expects[:1], "▲")

    def test_rendered(self):
        out = html._markets(self.view())
        self.assertIn("RISK MOOD", out)
        self.assertIn("PAIRS MONITOR", out)
        self.assertIn("Yahoo Finance, unofficial", out)
        self.assertEqual(out.count("<tr class=\"grp\">"), len(self.view().monitor.groups))
        self.assertIn("Strength today:", out)
        self.assertNotIn("<script", out)
        self.assertEqual(html._markets(None), "")

    def test_no_negative_zero(self):
        self.assertEqual(viewmodel._signed(-0.001), "0.00%")
        self.assertEqual(viewmodel._signed(0.004, "{:+.2f}"), "0.00")
        self.assertEqual(viewmodel._signed(-0.5), "−0.50%")
        self.assertEqual(mk._pct(-0.04), "0.0%")
        self.assertEqual(mk._pct(1.25), "+1.2%")

    def test_never_scored(self):
        for mod in (mk, P):
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"^\s*from \.\.(model|store)", src, re.M))


if __name__ == "__main__":
    unittest.main()
