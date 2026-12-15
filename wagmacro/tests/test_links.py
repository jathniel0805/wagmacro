"""Linked currencies: the ECB parser, the strength maths, the reasons
table, the page — and the promise that none of it reaches a score."""

from __future__ import annotations

import math
import random
import re
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from wagmacro.explain import links as L
from wagmacro.ingest import fx_rates as F
from wagmacro.core.types import SourceStamp
from wagmacro.render import html, viewmodel

UTC = timezone.utc


def synthetic(days=90, flip_last=0, seed=5):
    """Per-EUR ECB-style series where AUD/NZD share a driver, EUR/CHF
    share one, and USD/JPY share one (optionally reversed early on)."""
    rnd = random.Random(seed)
    d0 = date(2026, 8, 3)
    cal = [d0 + timedelta(days=i) for i in range(days * 2)
           if (d0 + timedelta(days=i)).weekday() < 5][:days]
    lvl = {c: 0.0 for c in L.LINKED}
    out: dict[str, list] = {}
    for i, d in enumerate(cal):
        f1, f2, f3 = rnd.gauss(0, 1), rnd.gauss(0, 1), rnd.gauss(0, 1)
        k = {c: rnd.gauss(0, .5) for c in L.LINKED}
        k["AUD"] += f1; k["NZD"] += f1
        k["EUR"] += f2; k["CHF"] += f2
        k["USD"] += f3
        k["JPY"] += f3 if (flip_last == 0 or i >= days - flip_last) else -f3
        for c in L.LINKED:
            lvl[c] += k[c] * 0.003
        usd = {c: math.exp(lvl[c] - lvl["USD"]) for c in L.LINKED}
        for code, ecb in F.ECB_CODE.items():
            v = usd["EUR"] if code == "USD" else usd["EUR"] / usd[code]
            out.setdefault(ecb, []).append((d, v))
    return out


class Parser(unittest.TestCase):

    CSV = ("KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,"
           "OBS_VALUE,TITLE\n"
           "a,D,USD,EUR,SP00,A,2026-12-14,1.0754,\"US dollar, euro\"\n"
           "a,D,USD,EUR,SP00,A,2026-12-11,1.0700,x\n"
           "a,D,CNY,EUR,SP00,A,2026-12-14,7.1966,x\n"
           "a,D,CNY,EUR,SP00,A,2026-12-12,,x\n"
           "a,D,SGD,EUR,SP00,A,2026-12-14,0,x\n")

    def test_by_name_sorted_and_cleaned(self):
        s = F.parse(self.CSV)
        self.assertEqual(s["USD"], [(date(2026, 12, 11), 1.07),
                                    (date(2026, 12, 14), 1.0754)])
        self.assertEqual(s["CNY"], [(date(2026, 12, 14), 7.1966)])
        self.assertNotIn("SGD", s)                 # zero rate dropped
        self.assertEqual(F.parse(""), {})
        self.assertEqual(F.parse("<html>blocked</html>"), {})

    def test_url_asks_for_all_nine(self):
        u = F.url(date(2026, 12, 15))
        for code in ("USD", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY", "SGD"):
            self.assertIn(code, u)
        self.assertIn("startPeriod=2026-08-07", u)

    def test_fetch_never_raises_and_reports(self):
        from wagmacro.core.types import RawPayload
        bad = RawPayload(stamp=SourceStamp("fx_rates", "u", None, None,
                                           "unavailable", False, "HTTP 503"),
                         body="")
        with mock.patch.object(F.transport, "fetch", return_value=bad):
            series, stamp = F.fetch(datetime(2026, 12, 15, tzinfo=UTC))
        self.assertEqual(series, {})
        self.assertFalse(stamp.ok)
        self.assertIn("503", stamp.detail)


class Maths(unittest.TestCase):

    def test_strength_moves_sum_to_zero(self):
        days, moves = L.strength(L.usd_values(synthetic(30), F.ECB_CODE))
        self.assertEqual(len(days), 29)
        for i in range(len(days)):
            self.assertAlmostEqual(sum(moves[c][i] for c in L.LINKED), 0.0)

    def test_usd_values(self):
        s = {"USD": [(date(2026, 1, 1), 1.10)], "CNY": [(date(2026, 1, 1), 7.7)]}
        v = L.usd_values(s, {"USD": "USD", "CNH": "CNY"})
        self.assertEqual(v["USD"][date(2026, 1, 1)], 1.0)
        self.assertEqual(v["EUR"][date(2026, 1, 1)], 1.10)
        self.assertAlmostEqual(v["CNH"][date(2026, 1, 1)], 1.10 / 7.7)

    def test_corr(self):
        a = [0.1, -0.2, 0.3, 0.0, 0.5]
        self.assertAlmostEqual(L.corr(a, [2 * x for x in a], 5), 1.0)
        self.assertAlmostEqual(L.corr(a, [-x for x in a], 5), -1.0)
        self.assertIsNone(L.corr(a, a, 6))
        self.assertIsNone(L.corr([1, 1, 1], [1, 2, 3], 3))

    def test_finds_the_planted_links(self):
        r = L.build(synthetic(90), F.ECB_CODE)
        self.assertEqual(r.cards["AUD"].with_[0].code, "NZD")
        self.assertEqual(r.cards["EUR"].with_[0].code, "CHF")
        self.assertEqual(r.cards["USD"].with_[0].code, "JPY")
        self.assertGreaterEqual(r.cards["AUD"].with_[0].short, L.WITH_AT)
        self.assertEqual(r.cards["AUD"].with_[0].reason,
                         L.LINK_REASONS[("AUD", "NZD")])

    def test_flags_a_link_that_flipped(self):
        # USD and JPY moved opposite for 70 days, together for the last 20.
        r = L.build(synthetic(90, flip_last=20), F.ECB_CODE)
        usd = r.cards["USD"]
        jpy = [x for x in usd.with_ + usd.changed if x.code == "JPY"]
        self.assertTrue(jpy and jpy[0].shifted, usd)

    def test_lists_are_capped_and_never_repeat(self):
        r = L.build(synthetic(90, flip_last=20), F.ECB_CODE)
        for card in r.cards.values():
            self.assertLessEqual(len(card.with_), L.MAX_WITH)
            self.assertLessEqual(len(card.against), L.MAX_AGAINST)
            self.assertLessEqual(len(card.changed), L.MAX_CHANGED)
            codes = [x.code for x in card.with_ + card.against + card.changed]
            self.assertEqual(len(codes), len(set(codes)))
            self.assertNotIn(card.code, codes)
            for x in card.with_:
                self.assertGreaterEqual(x.short, L.WITH_AT)
            for x in card.against:
                self.assertLessEqual(x.short, L.AGAINST_AT)

    def test_thresholds_are_the_documented_ones(self):
        self.assertEqual((L.WITH_AT, L.AGAINST_AT, L.CHANGED_BY, L.SHORT, L.LONG),
                         (0.40, -0.40, 0.45, 20, 60))
        r = L.build(synthetic(90, flip_last=20), F.ECB_CODE)
        for card in r.cards.values():
            self.assertTrue(all(x.short >= 0.40 for x in card.with_))
            self.assertTrue(all(x.short <= -0.40 for x in card.against))

    def test_too_little_history(self):
        self.assertIsNone(L.build(synthetic(15), F.ECB_CODE))
        r = L.build(synthetic(30), F.ECB_CODE)
        self.assertIsNotNone(r)
        for card in r.cards.values():           # no 60-day, so nothing "changed"
            self.assertEqual(card.changed, ())

    def test_missing_currency_means_no_links(self):
        s = synthetic(60)
        del s["SGD"]
        self.assertIsNone(L.build(s, F.ECB_CODE))


class Tables(unittest.TestCase):

    def test_reason_keys_are_sorted_known_pairs(self):
        for a, b in L.LINK_REASONS:
            self.assertLess(a, b)
            self.assertIn(a, L.LINKED)
            self.assertIn(b, L.LINKED)

    def test_reason_lookup_either_way(self):
        self.assertEqual(L.reason("NZD", "AUD"), L.reason("AUD", "NZD"))
        self.assertEqual(L.reason("USD", "SGD"), L.LINK_REASONS[("SGD", "USD")])
        self.assertEqual(L.reason("GBP", "NZD"), "")

    def test_every_currency_has_a_spillover_line(self):
        self.assertEqual(set(L.SPILLOVER), set(L.LINKED))
        self.assertEqual(set(L.WATCH_NAME), set(L.WATCH_ONLY))
        self.assertEqual(set(F.ECB_CODE) | {"EUR"}, set(L.LINKED))


class Page(unittest.TestCase):

    def test_links_section(self):
        links = L.build(synthetic(90, flip_last=20), F.ECB_CODE)
        lv = viewmodel.links_view("USD", links)
        self.assertTrue(lv.available)
        out = html._links(lv)
        self.assertIn("LINKED CURRENCIES", out)
        self.assertIn("MOVES WITH", out)
        self.assertIn("Source: ECB", out)
        self.assertIn("CNY", out)
        self.assertIn("was ", out)                  # the flipped USD–JPY link
        self.assertRegex(out, r'lk-n mono (up|down)">[+-]\d\.\d\d<')

    def test_unavailable_section_still_has_spillover(self):
        lv = viewmodel.links_view("AUD", None)
        self.assertFalse(lv.available)
        out = html._links(lv)
        self.assertIn("unavailable", out)
        self.assertIn(L.SPILLOVER["AUD"], out)

    def test_watch_cards_and_anchors(self):
        links = L.build(synthetic(90), F.ECB_CODE)
        card = viewmodel.WatchCardView("CNH", L.WATCH_NAME["CNH"],
                                       viewmodel.links_view("CNH", links))
        out = html._watch_card(card)
        self.assertIn('id="cnh"', out)
        self.assertIn("WATCH ONLY", out)
        self.assertNotIn('class="gauge"', out)       # no score, no gauge
        self.assertNotIn('class="total', out)
        chip = viewmodel._session_chip("CHF", {}, {"CHF"})
        self.assertEqual(chip.href, "#chf")
        self.assertEqual(viewmodel._session_chip("CHF", {}).href, "")

    def test_reason_text_is_escaped(self):
        lv = viewmodel.LinksView(True, with_=(viewmodel.LinkItem(
            "AUD", "+0.80", "up", "<script>x</script>", ""),), spillover="s",
            basis="b")
        self.assertNotIn("<script>x", html._links(lv))

    def test_never_scored(self):
        for mod in (L, F):
            from pathlib import Path
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"^\s*from \.\.(model|store)", src, re.M))


if __name__ == "__main__":
    unittest.main()
