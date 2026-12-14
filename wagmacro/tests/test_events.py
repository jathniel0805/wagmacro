"""Events in play: the rule book, the matcher, the page — and the promise
that no headline ever reaches a score.

The headlines below are REAL ones, from the news probe run on GitHub's
servers on 14 Dec 2026 — the hits it found and the misfires it exposed.
"""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from wagmacro.core.types import Currency as C
from wagmacro.explain import events as ev
from wagmacro.explain.rulebook import (BY_KEY, THAT, THEMES, card_lines,
                                       countries_in, tone)
from wagmacro.ingest import news
from wagmacro.ingest.news import FEEDS, Item

UTC = timezone.utc
NOW = datetime(2026, 12, 14, 4, 39, tzinfo=UTC)          # Mon 12:39 Manila
WED = datetime(2026, 12, 16, 4, 0, tzinfo=UTC)           # Wed 12:00 Manila


def feed(part: str) -> news.Feed:
    return next(f for f in FEEDS if part in f.url)


CNBC_WORLD, CNBC_ECON = feed("100727362"), feed("20910258")
IL_CB, IL_NEWS, INVESTING = feed("feed/centralbank"), feed("feed/news"), feed("news_1")
BOJ, BOC_SPEECH, RNZ = feed("boj.or.jp"), feed("speeches/feed"), feed("rnz.co.nz")


def item(title, hours_ago, f=CNBC_WORLD, summary="", now=NOW, link="https://example.com/a"):
    when = None if hours_ago is None else now - timedelta(hours=hours_ago)
    return Item(title, link, when, summary, f)


def lit(cards, ccy):
    return {lt.theme.key: lt for lt in cards[ccy].themes}


PROBE = [
    item("'Finish it all up': Trump says U.S. could go on the 'offensive' against Iran", 0.2),
    item("U.S. disputes Iran's claim that five oil tankers hit mines and caught fire", 7),
    item("Fed's Kashkari says inflation is 'still way too high' after two hikes, more seen", 6, IL_CB),
    item("BoJ Tankan preview: three things to watch before Friday's expected hike to 1.5%", 7, IL_CB),
    item("NAB now sees four RBA rate cuts in 2027 starting in May, taking the cash rate to 3.85%",
         1, IL_CB, summary="…while Fed hikes are priced…"),
    item("PBOC sets USD/ CNY reference rate for today at 6.7057 (vs. estimate at 6.6842)", 3, IL_CB),
    item("Bank of Japan Accounts (December 10)", 4, BOJ),
    item("India releases a million litres of Scotch whisky as tariff dispute resolved", 12, INVESTING),
    item("From sports combos to election contracts, here's where Kalshi's big block trades", 36),
    item("Fed's Warsh may not be able to avoid the Cook case much longer", 6, CNBC_ECON),
    item("Speech: Greater Vancouver Board of Trade", -34, BOC_SPEECH),
]


class RealHeadlines(unittest.TestCase):

    def setUp(self):
        self.cards = ev.match(PROBE, NOW)

    def test_war_lights_the_haven_and_risk_cards(self):
        for ccy in (C.USD, C.JPY, C.AUD, C.NZD):
            self.assertIn("war", lit(self.cards, ccy), ccy)
        self.assertEqual(lit(self.cards, C.JPY)["war"].count, 2)   # Iran + tankers
        self.assertNotIn("war", lit(self.cards, C.GBP))            # no war line for GBP

    def test_tanker_story_is_oil_too(self):
        self.assertIn("oil", lit(self.cards, C.CAD))

    def test_bank_tone_from_the_headline(self):
        self.assertEqual(lit(self.cards, C.USD)["bank_usd"].tone, "hawkish")    # Kashkari
        self.assertEqual(lit(self.cards, C.JPY)["bank_jpy"].tone, "hawkish")    # expected hike
        self.assertEqual(lit(self.cards, C.AUD)["bank_aud"].tone, "dovish")     # NAB sees cuts

    def test_summary_never_starts_a_match(self):
        # The NAB/RBA story's summary names the Fed: it is RBA news only.
        usd = lit(self.cards, C.USD)["bank_usd"]
        titles = [h.title for h in usd.headlines]
        self.assertFalse(any("NAB" in t for t in titles))

    def test_routine_items_light_nothing(self):
        jpy = lit(self.cards, C.JPY)["bank_jpy"]
        self.assertEqual(jpy.count, 1)                     # Tankan preview, not "Accounts"
        self.assertTrue(all("china" not in lit(self.cards, c) for c in C.all()))  # fixing

    def test_irrelevant_and_off_topic_stay_dark(self):
        for ccy in C.all():
            self.assertNotIn("tariffs", lit(self.cards, ccy))     # whisky, India
            self.assertNotIn("politics", lit(self.cards, ccy))    # Kalshi

    def test_future_speech_is_coming_up_not_in_play(self):
        cad = self.cards[C.CAD]
        self.assertEqual([i.title for i in cad.coming_up],
                         ["Speech: Greater Vancouver Board of Trade"])
        self.assertNotIn("bank_cad", lit(self.cards, C.CAD))

    def test_cook_case_is_fed_independence(self):
        warsh = next(i for i in PROBE if "Cook case" in i.title)
        self.assertIn(("fed_independence", C.USD),
                      {(t.key, c) for t, c in ev._themes_for(warsh)})


class Guards(unittest.TestCase):
    """Ambiguous trigger words, narrowed in the rule book."""

    def keys(self, title, f=CNBC_WORLD):
        return {(t.key, c) for t, c in ev._themes_for(item(title, 1, f))}

    def test_trade_war_is_tariffs_not_war(self):
        got = {k for k, _c in self.keys("Trade war fears hit Asian stocks as US tariffs loom")}
        self.assertIn("tariffs", got)
        self.assertNotIn("war", got)

    def test_labour_strike_and_mining_are_not_war(self):
        self.assertEqual(self.keys("Workers strike at Ford plant in Canada"), set())
        self.assertNotIn("war", {k for k, _ in self.keys("BHP mines record copper in Australia")})

    def test_plane_crash_is_not_market_stress(self):
        self.assertNotIn("riskoff", {k for k, _ in self.keys("Plane crash in US kills 12")})
        self.assertIn("riskoff", {k for k, _ in self.keys("US stocks crash as tech sells off")})

    def test_common_surnames_need_the_bank(self):
        self.assertEqual(self.keys("Tim Cook unveils Apple's new US factory"), set())
        self.assertIn(("bank_usd", C.USD), self.keys("Fed's Cook says policy is in a good place"))
        self.assertEqual(self.keys("Investors fed up with slow returns"), set())

    def test_goldman_is_not_gold(self):
        self.assertNotIn("gold", {k for k, _ in self.keys("Goldman raises US growth forecast")})
        self.assertIn("gold", {k for k, _ in self.keys("Gold hits record as dollar slides")})

    def test_intervention_needs_japan(self):
        self.assertIn(("intervention", C.JPY),
                      self.keys("Japan's Mimura warns of intervention as yen slides"))
        self.assertEqual(self.keys("Swiss central bank intervention eyed"), set())

    def test_country_themes_go_to_the_named_country(self):
        self.assertEqual(self.keys("UK government collapses after budget vote"),
                         {("politics", C.GBP), ("debt", C.GBP)})
        self.assertEqual(self.keys("Australian house prices fall for a third month"),
                         {("housing", C.AUD)})

    def test_rnz_stories_are_new_zealand(self):
        self.assertEqual(self.keys("Mortgage stress rises as rates bite", RNZ),
                         {("housing", C.NZD)})

    def test_bank_feed_lights_only_its_bank(self):
        got = self.keys("Speech: Inflation and the outlook for oil prices", BOC_SPEECH)
        self.assertEqual(got, {("bank_cad", C.CAD)})

    def test_countries(self):
        self.assertEqual(countries_in("Canadian dollar slips as oil falls"), {C.CAD})
        self.assertEqual(countries_in("Dollar firms; euro and yen ease"), {C.USD, C.EUR, C.JPY})
        self.assertEqual(countries_in("Stocks discuss us and them"), set())   # "us" is not the US

    def test_tone(self):
        self.assertEqual(tone("Bank of Canada raises the policy rate by 25 basis points"), "hawkish")
        self.assertEqual(tone("OCR increased by 25 basis points to 3%"), "hawkish")
        self.assertEqual(tone("Fed hikes are priced, late-2027 cuts"), None)   # both: no guess
        self.assertEqual(tone("Payments: building connections"), None)


class Rules(unittest.TestCase):

    def test_one_story_one_count(self):
        a = item("US weighs new tariffs on imports!", 1, CNBC_WORLD)
        b = item("US weighs new tariffs on imports", 2, INVESTING)
        self.assertEqual(lit(ev.match([a, b], NOW), C.JPY)["tariffs"].count, 1)

    def test_fade_48h_midweek_72h_over_weekend(self):
        def jpy_lit(hours, now):
            return "war" in lit(ev.match([item("US strikes on Iran", hours, now=now)], now), C.JPY)
        self.assertTrue(jpy_lit(47, WED))
        self.assertFalse(jpy_lit(49, WED))
        self.assertTrue(jpy_lit(70, NOW))              # Monday: Friday still counts
        self.assertFalse(jpy_lit(73, NOW))

    def test_unknown_age_and_market_future_never_light(self):
        cards = ev.match([item("US strikes on Iran", None),
                          item("US strikes on Iran tomorrow", -5)], NOW)
        self.assertEqual(lit(cards, C.JPY), {})
        self.assertEqual(cards[C.JPY].coming_up, ())   # only banks list the future

    def test_top_three_newest_first_and_the_rest_counted(self):
        heads = [item("US strikes on Iran", 1), item("Oil jumps 5% as Brent spikes", 2),
                 item("Gold hits record", 3), item("Japan inflation stays sticky", 4),
                 item("BoJ's Ueda signals hike", 5)]
        card = ev.match(heads, NOW)[C.JPY]
        self.assertEqual([lt.theme.key for lt in card.themes], ["war", "oil", "gold"])
        self.assertEqual(card.more, 2)

    def test_mixed_tone(self):
        cards = ev.match([item("BoJ's Ueda signals hike", 1),
                          item("BoJ seen easing next year", 2)], NOW)
        self.assertEqual(lit(cards, C.JPY)["bank_jpy"].tone, "mixed")


class RuleBook(unittest.TestCase):

    def test_every_theme_has_lines_for_every_card_it_lights(self):
        for t in THEMES:
            self.assertGreaterEqual(len(t.lines), 2, t.key)
            if t.scope == "country":
                self.assertTrue(all(c is THAT for ln in t.lines for c, _ in ln.moves), t.key)
                for ccy in C.all():
                    self.assertEqual(len(card_lines(t, ccy)), len(t.lines), t.key)
            else:
                for ccy in t.currencies():
                    self.assertTrue(card_lines(t, ccy), (t.key, ccy))
            if t.scope == "bank":
                self.assertEqual(t.currencies(), {t.bank}, t.key)

    def test_reviewed_decisions(self):
        usd = card_lines(BY_KEY["tariffs"], C.USD)
        self.assertEqual(usd[0][0], "If new or higher US tariffs are announced → USD ▼")
        text = " ".join(ln.cond for t in THEMES for ln in t.lines)
        self.assertNotIn("strongly", text)            # arrows only
        self.assertNotIn("mildly", text)
        self.assertIn("gold", BY_KEY)
        self.assertIn("housing", BY_KEY)
        self.assertEqual(len({t.key for t in THEMES if t.key.startswith("bank_")}), 7)

    def test_card_lines_name_only_that_card(self):
        lines = card_lines(BY_KEY["oil"], C.CAD)
        self.assertEqual([x for x, _ in lines], ["If oil jumps → CAD ▲",
                                                 "If oil falls sharply → CAD ▼"])
        self.assertEqual([x for x, _ in card_lines(BY_KEY["inflation"], C.GBP)][0],
                         "If inflation is rising or sticky → GBP ▲")


class Reader(unittest.TestCase):

    def test_safe_link(self):
        self.assertEqual(news.safe_link("https://x.com/a"), "https://x.com/a")
        self.assertEqual(news.safe_link("javascript:alert(1)"), "")
        self.assertEqual(news.safe_link("  "), "")

    def test_refusal_is_not_retried_hiccup_is(self):
        calls = []

        def urlopen(req, timeout=0):
            calls.append(req.full_url)
            code = 403 if "refuse" in req.full_url else 503
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)

        feeds = (news.Feed("market news", "A", None, "https://e.invalid/refuse"),
                 news.Feed("market news", "B", None, "https://e.invalid/busy"))
        with mock.patch.object(news.urllib.request, "urlopen", urlopen), \
             mock.patch.object(news.time, "sleep", lambda s: None):
            items, stamp = news.fetch(NOW, feeds)
        self.assertEqual(calls.count("https://e.invalid/refuse"), 1)
        self.assertEqual(calls.count("https://e.invalid/busy"), 2)
        self.assertEqual(items, [])
        self.assertFalse(stamp.ok)
        self.assertIn("0 of 2 feeds", stamp.detail)

    def test_bad_links_are_dropped_on_read(self):
        body = (b'<rss><channel><item><title>US strikes on Iran</title>'
                b'<link>javascript:alert(1)</link>'
                b'<pubDate>Mon, 14 Dec 2026 04:00:00 GMT</pubDate></item></channel></rss>')

        class Resp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def read(self): return body

        with mock.patch.object(news.urllib.request, "urlopen", lambda r, timeout=0: Resp()):
            items, stamp = news.fetch(NOW, (FEEDS[-2],))
        self.assertEqual(items[0].link, "")
        self.assertTrue(stamp.ok)


def _no_news(now):
    from wagmacro.core.types import SourceStamp
    return [], SourceStamp(name="news", url="u", retrieved_at=now, data_dated=None,
                           transport="http", ok=True, detail="none")


def _probe_news(now):
    from wagmacro.core.types import SourceStamp
    return PROBE, SourceStamp(name="news", url="u", retrieved_at=now, data_dated=None,
                              transport="http", ok=True, detail="probe headlines")


class NeverScored(unittest.TestCase):
    """The promise: headlines decorate the cards and nothing else."""

    FF = json.dumps([{"title": "CPI y/y", "country": "USD",
                      "date": "2026-12-15T08:30:00-05:00", "impact": "High",
                      "forecast": "3.0%", "previous": "3.1%"}])

    def _run(self, news_fetch):
        from wagmacro import cli
        from wagmacro.core.types import RawPayload, SourceStamp
        from wagmacro.ingest import yields as ymod

        def fake_fetch(name, url, *, allow_cache=True):
            body = {"cot": "x", "calendar": self.FF}.get(name, "")
            return RawPayload(stamp=SourceStamp(
                name=name, url=url, retrieved_at=NOW, data_dated=None,
                transport="http" if body else "unavailable", ok=bool(body)), body=body)

        empty = ymod.YieldSet(as_of=NOW.date(), points={}, verified_source=True)
        actuals = SourceStamp(name="actuals", url="u", retrieved_at=NOW, data_dated=None,
                              transport="http", ok=True)
        with mock.patch.object(cli.transport, "fetch", fake_fetch), \
             mock.patch.object(cli.cot_mod, "parse", lambda p: {}), \
             mock.patch.object(cli.yields_mod, "fetch_all", lambda a: (empty, {})), \
             mock.patch.object(cli.actuals_mod, "fetch", lambda d, n: ([], actuals)), \
             mock.patch.object(cli.news_mod, "fetch", news_fetch):
            return cli.run(NOW.date(), sample=False, now=NOW)

    @staticmethod
    def _scores(board):
        return [(r.currency, r.total, r.band,
                 [(c.kind, c.value, c.reason) for c in r.components])
                for r in board.readings]

    def test_scores_identical_with_and_without_news(self):
        quiet, live_q, _b, disp_q = self._run(_no_news)
        busy, live_b, _b2, disp_b = self._run(_probe_news)
        self.assertEqual(self._scores(quiet), self._scores(busy))
        self.assertEqual(live_q, live_b)
        self.assertTrue(any(c.themes for c in disp_b.inplay.values()))   # news did arrive
        self.assertFalse(any(c.themes for c in disp_q.inplay.values()))

    def test_page_and_archive(self):
        from wagmacro.render import html, viewmodel
        from wagmacro.store.repository import BoardRepository
        board, live, banner, disp = self._run(_probe_news)
        page = html.render(viewmodel.build(board, live=live, banner=banner,
                                           inplay=disp.inplay, now=NOW))
        self.assertIn("EVENTS IN PLAY", page)
        self.assertIn("War and geopolitics", page)
        self.assertIn("leaning hawkish", page)
        self.assertIn("COMING UP", page)
        self.assertIn('rel="noopener noreferrer"', page)
        self.assertIn("&#x27;offensive&#x27;", page)      # headline text escaped
        self.assertIn("never scored", page)

        with tempfile.TemporaryDirectory() as tmp:
            repo = BoardRepository(Path(tmp))
            repo.save(board)
            path = repo.save_events(board.as_of, ev.archive(disp.inplay, NOW))
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(path.name, "events-2026-12-14.json")
            self.assertIn("war", [t["theme"] for t in saved["cards"]["JPY"]["themes"]])
            # The scored archive is untouched by the events file.
            self.assertEqual(len(repo.history(C.USD)), 1)

    def test_sample_board_has_no_news_section(self):
        from wagmacro import cli
        from wagmacro.render import html, viewmodel
        board, live, banner, disp = cli.run(datetime(2026, 10, 13).date(), sample=True)
        self.assertIsNone(disp.inplay)
        page = html.render(viewmodel.build(board, live=live, banner=banner))
        self.assertNotIn("EVENTS IN PLAY", page)


if __name__ == "__main__":
    unittest.main()
