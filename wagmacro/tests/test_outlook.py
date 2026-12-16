"""Outlooks: window, headline direction, watch-only news, expectation,
the lean, grading, the page, and the build wiring."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from wagmacro.core.types import Currency as C, SourceStamp
from wagmacro.explain import outlook as O
from wagmacro.explain.rulebook import BY_KEY
from wagmacro.ingest.news import Feed, Item
from wagmacro.render import html, viewmodel

UTC = timezone.utc


def mnl(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=UTC) - timedelta(hours=8)


NOW = mnl(2026, 12, 16, 10)          # Wed 10:00 Manila
MARKET = Feed("market news", "Wire", None, "https://x")
SNB = O.WATCH_FEEDS[0]
SCMP = O.WATCH_FEEDS[3]
ST = O.WATCH_FEEDS[4]


def item(title, hours_ago=2, feed=MARKET):
    return Item(title, "https://example.com/a", NOW - timedelta(hours=hours_ago),
                feed=feed)


class Window(unittest.TestCase):

    def test_weekdays_24_hours(self):
        self.assertEqual(O.window_end(NOW), NOW + timedelta(hours=24))

    def test_friday_to_sunday_run_to_the_end_of_monday(self):
        end = mnl(2026, 12, 22, 0)                 # Tue 00:00 Manila
        for t in (mnl(2026, 12, 18, 9), mnl(2026, 12, 19, 23), mnl(2026, 12, 20, 15)):
            self.assertEqual(O.window_end(t), end)
        self.assertEqual(O.window_end(mnl(2026, 12, 21, 9)),
                         mnl(2026, 12, 22, 9))     # Monday itself: 24h


class HeadlineDirection(unittest.TestCase):

    def d(self, key, code, title):
        return O.headline_direction(BY_KEY[key], code, title)

    def test_tariffs(self):
        t = "US slaps new tariffs on Chinese goods"
        self.assertEqual(self.d("tariffs", "AUD", t), -1)
        self.assertEqual(self.d("tariffs", "JPY", t), 1)
        deal = "US and China sign trade deal, tariffs paused"
        self.assertEqual(self.d("tariffs", "AUD", deal), 1)
        canada = "Trump threatens new tariffs on Canada"
        self.assertEqual(self.d("tariffs", "CAD", canada), -1)

    def test_war_oil_gold_riskoff(self):
        self.assertEqual(self.d("war", "AUD", "Ceasefire agreed in Gaza"), 1)
        self.assertEqual(self.d("war", "JPY", "Missile strikes on Kyiv"), 1)
        self.assertEqual(self.d("oil", "CAD", "Oil prices jump on supply fears"), 1)
        self.assertEqual(self.d("oil", "CAD", "Crude slumps as OPEC adds output"), -1)
        self.assertEqual(self.d("gold", "USD", "Gold hits record high"), -1)
        self.assertEqual(self.d("riskoff", "JPY", "Global stocks sell-off deepens"), 1)
        self.assertEqual(self.d("riskoff", "AUD", "Markets rebound after sell-off"), 1)

    def test_bank_and_country(self):
        self.assertEqual(self.d("bank_eur", "EUR", "ECB's Lagarde signals more rate cuts"), -1)
        self.assertEqual(self.d("bank_jpy", "JPY", "BoJ set to hike rates on Friday"), 1)
        self.assertEqual(self.d("inflation", "GBP", "UK inflation rises to 3.9%"), 1)
        self.assertEqual(self.d("inflation", "GBP", "UK inflation cools to 3.1%"), -1)
        self.assertEqual(self.d("intervention", "JPY", "Japan warns on yen intervention"), 1)

    def test_conflicting_words_give_nothing(self):
        self.assertEqual(self.d("oil", "CAD", "Oil jumps then falls back"), 0)
        self.assertEqual(self.d("housing", "AUD", "Australian housing market update"), 0)


class Econ(unittest.TestCase):

    def test_beat_miss_and_jobless(self):
        self.assertEqual(O.econ_direction("Swiss GDP beats forecasts"), 1)
        self.assertEqual(O.econ_direction("China retail sales miss"), -1)
        self.assertEqual(O.econ_direction("Singapore unemployment rises"), -1)
        self.assertEqual(O.econ_direction("Swiss unemployment falls"), 1)
        self.assertEqual(O.econ_direction("Swiss CPI due today"), 0)


class WatchNews(unittest.TestCase):

    def lits(self, items):
        return {c: {lt.key: lt for lt in v} for c, v in O.watch_match(items, NOW).items()}

    def test_snb_feed_and_routine(self):
        got = self.lits([item("SNB cuts policy rate to zero", feed=SNB),
                         item("Management takeover of Landqart AG", feed=SNB),
                         item("SNB adjusts remuneration of sight deposits", feed=SNB, hours_ago=3)])
        snb = got["CHF"]["snb"]
        self.assertEqual(snb.count, 2)              # Landqart is housekeeping
        self.assertEqual(snb.direction, -1)         # the cut decides it

    def test_negative_rates_are_dovish(self):
        got = self.lits([item("SNB does not rule out negative rates", feed=SNB)])
        self.assertEqual(got["CHF"]["snb"].direction, -1)

    def test_china(self):
        got = self.lits([item("China's November retail sales miss forecasts", feed=SCMP),
                         item("PBOC sets yuan fixing stronger than expected"),
                         item("PBOC sets USD/CNY reference rate at 7.1800")])
        cnh = got["CNH"]
        self.assertEqual(cnh["china_economy"].direction, -1)
        self.assertEqual(cnh["yuan_fix"].direction, 1)
        self.assertEqual(cnh["yuan_fix"].count, 1)  # the ordinary fixing stays out
        self.assertNotIn("pboc", cnh)               # a fixing is not policy news
        # The global China theme also reads the fixing: "stronger" picks
        # its stimulus-or-beats line, which the extension maps to CNH ▲.
        self.assertEqual(cnh["china"].direction, 1)

    def test_singapore(self):
        got = self.lits([item("MAS steepens slope of S$NEER policy band", feed=ST),
                         item("Singapore Q3 GDP beats forecasts", feed=ST),
                         item("Memory chip prices could fall from 2028", feed=ST)])
        self.assertEqual(got["SGD"]["mas"].direction, 1)
        self.assertEqual(got["SGD"]["sg_economy"].direction, 1)
        self.assertEqual(len(got["SGD"]), 2)        # a global chip story lights nothing

    def test_riskoff_lifts_chf(self):
        got = self.lits([item("Global stocks sell-off deepens")])
        self.assertEqual(got["CHF"]["riskoff"].direction, 1)

    def test_window_and_future(self):
        got = self.lits([item("Swiss CPI jumps", hours_ago=60),
                         item("Swiss GDP beats", hours_ago=-3)])
        self.assertEqual(got["CHF"], {})

    def test_mas_word_is_case_sensitive(self):
        got = self.lits([item("Massive Singapore property sales fall", feed=ST)])
        self.assertNotIn("mas", got["SGD"])


class ScoredNews(unittest.TestCase):

    def test_directions_on_the_seven(self):
        got = O.scored_news([item("ECB's Lagarde signals more rate cuts"),
                             item("US slaps new tariffs on Chinese goods")], NOW)
        eur = {lt.key: lt.direction for lt in got["EUR"]}
        self.assertEqual(eur["bank_eur"], -1)
        self.assertEqual(eur["tariffs"], -1)
        self.assertEqual({lt.key: lt.direction for lt in got["JPY"]}["tariffs"], 1)
        self.assertEqual(set(got), {c.value for c in C})


class Expectation(unittest.TestCase):

    def test_rules(self):
        self.assertEqual(O.expectation("CPI y/y", 2.1, 2.3), -1)
        self.assertEqual(O.expectation("CPI y/y", 2.35, 2.3), 0)        # under half of 0.2
        self.assertEqual(O.expectation("Unemployment Rate", 4.3, 4.1), -1)
        self.assertEqual(O.expectation("BOJ Policy Rate", 1.50, 1.25), 1)
        self.assertEqual(O.expectation("SNB Policy Rate", 0.0, 0.0), 0)
        self.assertEqual(O.expectation("Monetary Policy Statement", 1, 2), 0)
        self.assertEqual(O.expectation("Some Index", 5, 1), 0)
        self.assertEqual(O.expectation("CPI y/y", None, 2.3), 0)

    def test_watch_releases(self):
        body = json.dumps([
            {"title": "SNB Policy Rate", "country": "CHF", "date": "2026-12-17T03:30:00-05:00",
             "impact": "High", "forecast": "0.25%", "previous": "0.50%"},
            {"title": "Trade Balance", "country": "CHF", "date": "2026-12-17T02:00:00-05:00",
             "impact": "Low"},
            {"title": "Industrial Production y/y", "country": "CNY",
             "date": "2026-12-16T21:00:00-05:00", "impact": "Medium",
             "forecast": "5.1%", "previous": "5.6%"},
            {"title": "CPI y/y", "country": "USD", "date": "2026-12-16T08:30:00-05:00",
             "impact": "High"}])
        r = O.watch_releases(body)
        self.assertEqual([(x.code, x.title) for x in r],
                         [("CHF", "SNB Policy Rate"), ("CNH", "Industrial Production y/y")])
        self.assertEqual((r[0].forecast, r[0].previous), (0.25, 0.5))
        self.assertEqual(O.watch_releases("<html>"), [])

    def test_watch_ifs(self):
        self.assertIn("CHF ▲", O.watch_ifs("SNB Policy Rate", "CHF")[0])
        self.assertTrue(O.watch_ifs("Unemployment Rate", "CHF")[0].startswith("Below"))
        self.assertIsNone(O.watch_ifs("Some Index", "CHF"))


def lit(d, key="tariffs", n=1):
    return O.Lit(key, BY_KEY[key].name, "EUR", d, n, NOW, (), ())


REL = ("German Prelim CPI m/m", NOW + timedelta(hours=5), 0.1, 0.3, "0.1%", "0.3%")


class Lean(unittest.TestCase):

    def test_two_agree_none_against(self):
        o = O.build("EUR", NOW, [lit(-1)], release=REL, ifs=("a", "b"), score=1,
                    risk_label=None)
        self.assertEqual((o.lean, o.kind, o.label), (-1, "lean", "Might lean lower"))
        self.assertEqual(o.agree, "2 of 3 signals agree")
        self.assertEqual(o.ifs, ("a", "b"))
        self.assertIn("forecast 0.1% vs previous 0.3%", o.signals[1].text)

    def test_two_way(self):
        o = O.build("EUR", NOW, [lit(-1)], release=REL, ifs=None, score=3, risk_label=None)
        self.assertEqual((o.lean, o.kind), (0, "two-way"))
        self.assertEqual(o.agree, "1 up, 2 down")

    def test_one_and_none(self):
        o = O.build("EUR", NOW, [lit(1)], release=None, ifs=None, score=0, risk_label=None)
        self.assertEqual(o.kind, "one")
        self.assertIn("only news points up", o.label)
        o = O.build("EUR", NOW, [], release=None, ifs=("a", "b"), score=0, risk_label=None)
        self.assertEqual(o.kind, "none")
        self.assertIsNone(o.ifs)                    # no release, no if/then

    def test_chf_risk_mood_is_a_signal(self):
        o = O.build("CHF", NOW, [lit(1, "riskoff")], release=None, ifs=None, score=None,
                    risk_label="Risk-off")
        self.assertEqual([s.name for s in o.signals], ["News", "Expectation", "Risk mood"])
        self.assertEqual((o.lean, o.agree), (1, "2 of 3 signals agree"))

    def test_cnh_and_sgd_have_two_signals(self):
        o = O.build("SGD", NOW, [lit(1, "china"), lit(1, "tariffs")], release=None,
                    ifs=None, score=None, risk_label="Risk-off")
        self.assertEqual(len(o.signals), 2)
        self.assertEqual(o.kind, "one")             # news alone is one signal
        self.assertIn("news only", o.note)

    def test_weekend_text_and_missing_calendar(self):
        sat = mnl(2026, 12, 19, 11)
        o = O.build("EUR", sat, [], release=None, ifs=None, score=0, risk_label=None,
                    calendar_missing=True)
        self.assertEqual(o.window, "to the end of Monday")
        self.assertIn("Monday's calendar isn't published", o.note)
        self.assertEqual(O.build("EUR", NOW, [], release=None, ifs=None, score=0,
                                 risk_label=None).window, "to Thu 10:00")

    def test_news_split_is_no_lean(self):
        s = O._news_signal([lit(1), lit(-1, "oil")])
        self.assertEqual(s.direction, 0)
        self.assertTrue(s.text.startswith("split"))

    def test_next_release_inside_window_only(self):
        class E:
            def __init__(self, h): self.when = NOW + timedelta(hours=h)
        got = O.next_release([E(30), E(5), E(-1), E(2)], NOW)
        self.assertEqual(got.when, NOW + timedelta(hours=2))
        self.assertIsNone(O.next_release([E(25)], NOW))
        naive = E(3)
        naive.when = naive.when.replace(tzinfo=None)    # sample data is naive UTC
        self.assertIs(O.next_release([naive], NOW), naive)


class Grading(unittest.TestCase):

    DAYS = [date(2026, 12, d) for d in (14, 15, 16, 17, 18)]

    def arc(self, made, end, leans):
        return {"generated_at": made.isoformat(), "window_end": end.isoformat(),
                "cards": {c: {"lean": v} for c, v in leans.items()}}

    def test_right_wrong_flat_pending(self):
        # EUR fell hard on the 14th, BEFORE the outlook was made: that day
        # must not count against it.
        moves = {"EUR": [-0.01, 0.002, 0.001, 0.0, 0.0], "JPY": [0.0, -0.003, 0.0, 0.0, 0.0],
                 "GBP": [0.0, 0.0005, 0.0, 0.0, 0.0], "AUD": [0.0] * 5}
        made = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)     # after the 14th's fix
        end = datetime(2026, 12, 16, 0, 0, tzinfo=UTC)      # graded on the 16th
        a = self.arc(made, end, {"EUR": 1, "JPY": 1, "GBP": -1, "USD": 0})
        future = self.arc(datetime(2026, 12, 18, 0, tzinfo=UTC),
                          datetime(2026, 12, 19, 0, tzinfo=UTC), {"AUD": 1})
        r = O.grade([a, future], self.DAYS, moves)
        self.assertEqual((r["EUR"].right, r["JPY"].wrong, r["GBP"].flat), (1, 1, 1))
        self.assertEqual(r["AUD"].pending, 1)
        self.assertNotIn("USD", r)                  # no lean, not graded

    def test_record_line(self):
        few = {"EUR": O.Record(right=3, wrong=2)}
        self.assertIn("5 graded so far", O.record_line("EUR", few))
        many = {"EUR": O.Record(right=9, wrong=3), "JPY": O.Record(right=5, wrong=4)}
        self.assertEqual(O.record_line("EUR", many),
                         "Track record: 14 of 21 right (67%) across all cards · EUR 9 of 12")

    def test_archive_round_trip(self):
        o = O.build("EUR", NOW, [lit(-1)], release=REL, ifs=None, score=0, risk_label=None)
        a = json.loads(json.dumps(O.archive({"EUR": o}, NOW)))
        self.assertEqual(a["cards"]["EUR"]["lean"], -1)
        self.assertEqual(a["cards"]["EUR"]["signals"], {"News": -1, "Expectation": -1,
                                                        "Bias": 0})
        self.assertEqual(datetime.fromisoformat(a["window_end"]), O.window_end(NOW))

    def test_constants(self):
        self.assertEqual((O.GRADE_MOVE, O.RECORD_FROM), (0.001, 20))


class Page(unittest.TestCase):

    def test_outlook_block(self):
        o = O.build("EUR", NOW, [lit(-1)], release=REL,
                    ifs=("Above forecast → usually EUR ▲", "Below forecast → usually EUR ▼"),
                    score=1, risk_label=None)
        out = html._outlook(viewmodel.outlook_view(o))
        self.assertIn("OUTLOOK", out)
        self.assertIn("Might lean lower", out)
        self.assertIn("into German Prelim CPI m/m", out)
        self.assertIn("2 of 3 signals agree", out)
        self.assertIn("Not advice and not a signal", out)
        self.assertEqual(html._outlook(None), "")

    def test_watch_card_has_news_and_outlook(self):
        lits = O.watch_match([item("SNB cuts policy rate to zero", feed=SNB)], NOW)
        o = O.build("CHF", NOW, lits["CHF"], release=None, ifs=None, score=None,
                    risk_label="Mixed")
        card = viewmodel.WatchCardView(
            "CHF", "Switzerland", viewmodel.LinksView(False, spillover="x"),
            inplay=viewmodel.watch_inplay_view(lits["CHF"], NOW),
            outlook=viewmodel.outlook_view(o))
        out = html._watch_card(card)
        self.assertIn("EVENTS IN PLAY", out)
        self.assertIn("Swiss National Bank", out)
        self.assertIn("pointing ▼", out)
        self.assertIn("OUTLOOK", out)
        # "watch" is the warning list's class (its items get a ⚠); the
        # card must not borrow it.
        self.assertNotIn('class="row watch"', out)

    def test_escaping(self):
        o = O.Outlook("EUR", 0, "<b>x</b>", "none", "", (O.Signal("News", 0, "<i>y</i>"),),
                      "", None, "to Thu 10:00")
        out = html._outlook(viewmodel.outlook_view(o))
        self.assertNotIn("<b>x</b>", out)
        self.assertNotIn("<i>y</i>", out)

    def test_back_to_top_button(self):
        out = html._TOTOP
        self.assertIn('aria-label="Back to top"', out)
        self.assertIn('href="#"', out)                  # works without the script
        self.assertIn("prefers-reduced-motion", out)
        self.assertIn("replaceState", out)              # clears "#jpy"
        self.assertEqual(out.count("<script>"), 1)
        self.assertIn(".totop.hide{", html.STYLE)

    def test_never_scored(self):
        src = Path(O.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"^\s*from \.\.(model|store)", src, re.M))


class Wiring(unittest.TestCase):

    def test_outlooks_build_and_save(self):
        from wagmacro import cli
        from wagmacro.sample import SAMPLE_NOW
        from wagmacro.explain.week import to_manila
        off = SourceStamp("news", "u", None, None, "unavailable", False, "off")
        with mock.patch.object(cli.news_mod, "fetch", return_value=([], off)):
            board, live, banner, display = cli.run(to_manila(SAMPLE_NOW).date(),
                                                   sample=True, now=SAMPLE_NOW)
        watch = [Item("SNB cuts policy rate to zero", "https://x",
                      SAMPLE_NOW - timedelta(hours=1), feed=SNB)]
        ok = SourceStamp("news", "u", SAMPLE_NOW, None, "http", True, "1 headline")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(cli.news_mod, "fetch", return_value=(watch, ok)):
            out, watch_lit, stamps = cli._outlooks(SAMPLE_NOW, board, display, None,
                                                    {}, Path(tmp), True)
            files = list(Path(tmp).glob("outlooks-*.json"))
            self.assertEqual(len(files), 1)
            saved = json.loads(files[0].read_text())
        self.assertEqual(set(out), {c.value for c in C} | set(O.WATCH))
        self.assertEqual(watch_lit["CHF"][0].key, "snb")
        self.assertEqual(set(saved["cards"]), set(out))
        self.assertTrue(stamps[0].ok)
        self.assertIn("Track record", out["EUR"].record)

    def test_failure_costs_only_the_outlooks(self):
        from wagmacro import cli
        with mock.patch.object(cli.news_mod, "fetch", side_effect=RuntimeError("boom")), \
                mock.patch("builtins.print"):
            self.assertEqual(cli._outlooks(NOW, None, None, None, {}, Path("."), False),
                             (None, None, ()))


if __name__ == "__main__":
    unittest.main()
