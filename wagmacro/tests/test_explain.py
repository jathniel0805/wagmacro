"""Tests for the plain-language layer.

What these protect, in order of how much damage a failure would do:

  1. The card can never contradict the score. The event guide and the
     scorer's direction table must agree, and the "why" sentences must
     point the same way as the numbers behind them.
  2. Times are right. A release shown an hour off is worse than none.
  3. The weekend switch happens at the right moment and only changes
     what is SHOWN, never what is scored.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from wagmacro.core.config import CALENDAR_DIRECTION
from wagmacro.core.types import (Band, ComponentKind, ComponentScore,
                                 Confidence, Currency, CurrencyReading)
from wagmacro.explain import guide
from wagmacro.explain.guide import Kind, impact_for, lookup
from wagmacro.explain.story import (bottom_line, build_story, watch_list,
                                    why_calendar, why_positioning, why_rates)
from wagmacro.explain.week import (MANILA, EventLine, lines_for,
                                   shows_next_week, to_manila)
from wagmacro.ingest.calendar import EventReading
from wagmacro.store.repository import BoardRepository

ET = timezone(timedelta(hours=-5))


def _scorer_direction(title: str) -> bool | None:
    lowered = title.lower()
    for needle, bullish in CALENDAR_DIRECTION:
        if needle in lowered:
            return bullish
    return None


def _reading(cur=Currency.JPY, band=Band.NEUTRAL, total=0,
             rates=None, pos=None, cal=None, derived=False):
    comps = []
    comps.append(rates or ComponentScore(
        ComponentKind.RATES, 0, "", Confidence.UNAVAILABLE))
    comps.append(pos or ComponentScore(
        ComponentKind.POSITIONING, 0, "", Confidence.UNAVAILABLE))
    comps.append(cal or ComponentScore(
        ComponentKind.CALENDAR, 0, "", Confidence.OK, {"events": 0}))
    return CurrencyReading(cur, tuple(comps), total, band, derived=derived)


def _rates(value, diff, change, now=1.94, prior=1.83, seen="2026-12-01",
           conf=Confidence.OK):
    return ComponentScore(ComponentKind.RATES, value, "", conf, {
        "differential_pp": diff, "change_bps": change,
        "yield_pct": now, "yield_prior_pct": prior, "yield_as_of": seen})


def _pos(value, share, report="2026-11-24", conf=Confidence.OK):
    return ComponentScore(ComponentKind.POSITIONING, value, "", conf,
                          {"net_share_of_oi": share, "report_date": report})


def _line(title, when, impact="high", done=False, cur=Currency.JPY):
    imp = impact_for(title, cur)
    return EventLine(
        when_label=when.strftime("%a %H:%M"), title=title, impact=impact,
        forecast="—", previous="—", actual="—", done=done,
        rate_decision=guide.is_rate_decision(title),
        impact_up=imp.up if imp else None,
        impact_down=imp.down if imp else None, when=when)


# --------------------------------------------------------------------------
# 1. The guide never contradicts the scorer
# --------------------------------------------------------------------------

class GuideAgreesWithScorer(unittest.TestCase):

    def test_every_entry_matches_scorer_direction(self):
        for entry in guide.GUIDE:
            if entry.kind is not Kind.DATA:
                continue
            scorer = _scorer_direction(entry.needle)
            if scorer is None:
                continue
            with self.subTest(needle=entry.needle):
                self.assertEqual(entry.higher_bullish, scorer)

    def test_real_forexfactory_titles(self):
        # Titles as ForexFactory writes them. Each must land in a family
        # whose direction agrees with the scorer when the scorer knows it.
        cases = {
            "CPI y/y": (Kind.DATA, True),
            "Tokyo Core CPI y/y": (Kind.DATA, True),
            "Core PCE Price Index m/m": (Kind.DATA, True),
            "Non-Farm Employment Change": (Kind.DATA, True),
            "ADP Non-Farm Employment Change": (Kind.DATA, True),
            "Unemployment Claims": (Kind.DATA, False),
            "Unemployment Rate": (Kind.DATA, False),
            "Claimant Count Change": (Kind.DATA, False),
            "Average Earnings Index 3m/y": (Kind.DATA, True),
            "Wage Price Index q/q": (Kind.DATA, True),
            "Flash Manufacturing PMI": (Kind.DATA, True),
            "ISM Services PMI": (Kind.DATA, True),
            "Tankan Manufacturing Index": (Kind.DATA, True),
            "German ZEW Economic Sentiment": (Kind.DATA, True),
            "Retail Sales m/m": (Kind.DATA, True),
            "GDP q/q": (Kind.DATA, True),
            "Trade Balance": (Kind.DATA, True),
            "Federal Funds Rate": (Kind.POLICY, True),
            "Cash Rate": (Kind.POLICY, True),
            "Official Cash Rate": (Kind.POLICY, True),
            "BOJ Policy Rate": (Kind.POLICY, True),
            "Overnight Rate": (Kind.POLICY, True),
            "Main Refinancing Rate": (Kind.POLICY, True),
            "Official Bank Rate": (Kind.POLICY, True),
            "MPC Official Bank Rate Votes": (Kind.VOTES, None),
            "FOMC Statement": (Kind.TONE, None),
            "RBA Rate Statement": (Kind.TONE, None),
            "BOC Rate Statement": (Kind.TONE, None),
            "FOMC Meeting Minutes": (Kind.TONE, None),
            "FOMC Press Conference": (Kind.TONE, None),
            "Fed Chair Powell Speaks": (Kind.TONE, None),
            "ECB President Lagarde Speaks": (Kind.TONE, None),
            "Monetary Policy Statement": (Kind.TONE, None),
        }
        for title, (kind, bullish) in cases.items():
            with self.subTest(title=title):
                entry = lookup(title)
                self.assertIsNotNone(entry)
                self.assertIs(entry.kind, kind)
                self.assertEqual(entry.higher_bullish, bullish)
                scorer = _scorer_direction(title)
                if scorer is not None and entry.kind is Kind.DATA:
                    self.assertEqual(entry.higher_bullish, scorer)

    def test_unknown_title_gets_no_impact_line(self):
        self.assertIsNone(impact_for("Bank Holiday", Currency.GBP))
        self.assertIsNone(impact_for("Some New Index", Currency.USD))

    def test_inverted_indicator_arrows(self):
        imp = impact_for("Unemployment Claims", Currency.USD)
        self.assertIn("Below forecast → USD ▲", imp.up)
        self.assertIn("Above forecast → USD ▼", imp.down)

    def test_normal_indicator_arrows_name_the_central_bank(self):
        imp = impact_for("CPI y/y", Currency.GBP)
        self.assertIn("Above forecast → GBP ▲", imp.up)
        self.assertIn("Bank of England", imp.up)
        self.assertIn("Below forecast → GBP ▼", imp.down)

    def test_rate_statement_is_not_a_rate_decision(self):
        self.assertFalse(guide.is_rate_decision("RBA Rate Statement"))
        self.assertTrue(guide.is_rate_decision("Cash Rate"))


# --------------------------------------------------------------------------
# 2. Time
# --------------------------------------------------------------------------

class ManilaTime(unittest.TestCase):

    def test_new_york_release_converts_to_manila(self):
        # 08:30 New York in winter is 21:30 the same day in Manila.
        when = to_manila(datetime(2026, 12, 3, 8, 30, tzinfo=ET))
        self.assertEqual(when.strftime("%a %d %H:%M"), "Thu 03 21:30")

    def test_naive_time_is_read_as_utc(self):
        when = to_manila(datetime(2026, 12, 3, 23, 50))
        self.assertEqual(when.strftime("%a %d %H:%M"), "Fri 04 07:50")

    def test_lines_sorted_filtered_and_marked_done(self):
        now = datetime(2026, 12, 2, 0, 30, tzinfo=timezone.utc)  # Wed 08:30 MNL
        events = [
            EventReading(Currency.JPY, "Tokyo Core CPI y/y",
                         datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc), 3,
                         2.4, 2.5, forecast_text="2.4%", previous_text="2.5%"),
            EventReading(Currency.JPY, "Tankan Manufacturing Index",
                         datetime(2026, 12, 1, 23, 50, tzinfo=timezone.utc), 3,
                         14, 13),
            EventReading(Currency.USD, "CPI y/y",
                         datetime(2026, 12, 3, 13, 30, tzinfo=timezone.utc), 3,
                         3.0, 3.1),
            EventReading(Currency.JPY, "Low thing",
                         datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc), 1,
                         None, None),
        ]
        lines = lines_for(Currency.JPY, events, now)
        self.assertEqual([ln.title for ln in lines],
                         ["Tankan Manufacturing Index", "Tokyo Core CPI y/y"])
        self.assertTrue(lines[0].done)           # Wed 07:50 < Wed 08:30
        self.assertFalse(lines[1].done)
        self.assertEqual(lines[1].when_label, "Fri 07:30")
        self.assertEqual(lines[1].forecast, "2.4%")   # feed text kept
        self.assertEqual(lines[0].forecast, "14")     # number fallback
        self.assertEqual(lines[0].actual, "—")


class Schedule(unittest.TestCase):
    """The workflow's cron lines, translated to Manila, must be the
    mornings we intend — a UTC slip here costs a whole day silently."""

    def _fires(self):
        import re
        wf = Path(__file__).resolve().parents[2] / ".github/workflows/daily.yml"
        out = []
        for m in re.finditer(r'cron:\s*"(\d+) (\d+) \* \* (\d)(?:-(\d))?"',
                             wf.read_text()):
            minute, hour = int(m[1]), int(m[2])
            lo, hi = int(m[3]), int(m[4] or m[3])
            for dow in range(lo, hi + 1):          # cron: 0 = Sunday
                # 2026-11-29 is a Sunday; pick that week's matching day
                utc = (datetime(2026, 11, 29, hour, minute,
                                tzinfo=timezone.utc) + timedelta(days=dow))
                out.append(to_manila(utc))
        return out

    def test_every_run_is_a_manila_morning_mon_to_sat(self):
        fires = self._fires()
        self.assertTrue(fires)
        for f in fires:
            with self.subTest(fire=f.strftime("%a %H:%M")):
                self.assertTrue(7 <= f.hour <= 10)
                self.assertLess(f.weekday(), 6)          # never Sunday
                self.assertNotIn(f.minute, (0, 30))      # off the busy marks

    def test_each_weekday_gets_three_tries_saturday_two(self):
        from collections import Counter
        days = Counter(f.strftime("%a") for f in self._fires())
        self.assertEqual(days, Counter({"Mon": 3, "Tue": 3, "Wed": 3,
                                        "Thu": 3, "Fri": 3, "Sat": 2}))

    def test_hourly_refresh_covers_manila_afternoon_and_night(self):
        import re
        wf = (Path(__file__).resolve().parents[2]
              / ".github/workflows/daily.yml").read_text()
        m = re.search(r'cron:\s*"(\d+) (\d+)-(\d+) \* \* 1-5"', wf)
        self.assertIsNotNone(m)
        minute, h0, h1 = int(m[1]), int(m[2]), int(m[3])
        first = to_manila(datetime(2026, 11, 30, h0, minute, tzinfo=timezone.utc))
        last = to_manila(datetime(2026, 11, 30, h1, minute, tzinfo=timezone.utc))
        self.assertEqual(first.strftime("%a %H:%M"), "Mon 15:17")
        self.assertEqual(last.strftime("%a %H:%M"), "Tue 04:17")
        self.assertNotIn(minute, (0, 30))
        # and that exact schedule must build without archiving
        cron = f"{minute} {h0}-{h1} * * 1-5"
        line = next(l for l in wf.splitlines()
                    if "--no-save" in l and "${{" in l)       # the command, not a comment
        self.assertIn(f"github.event.schedule == '{cron}'", line)
        # and the outside timer's refresh runs must not archive either
        self.assertIn("inputs.mode == 'refresh'", line)

    def test_early_run_is_dated_by_manila_calendar(self):
        # Mon 23:47 UTC is Tue 07:47 Manila: the board must say Tuesday.
        fire = datetime(2026, 11, 30, 23, 47, tzinfo=timezone.utc)
        self.assertEqual(to_manila(fire).date(), date(2026, 12, 1))


# --------------------------------------------------------------------------
# 3. The weekend switch
# --------------------------------------------------------------------------

class WeekendSwitch(unittest.TestCase):

    def test_friday_night_still_this_week(self):
        fri_late = datetime(2026, 12, 4, 23, 59, tzinfo=MANILA)
        self.assertFalse(shows_next_week(fri_late))

    def test_saturday_run_shows_next_week(self):
        # The Saturday build: 00:30 UTC = 08:30 Manila.
        sat = datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc)
        self.assertTrue(shows_next_week(sat))
        self.assertTrue(shows_next_week(sat + timedelta(days=1)))

    def test_monday_run_back_to_this_week(self):
        mon = datetime(2026, 12, 7, 0, 30, tzinfo=timezone.utc)
        self.assertFalse(shows_next_week(mon))


# --------------------------------------------------------------------------
# The "why" sentences point the same way as the numbers
# --------------------------------------------------------------------------

class WhyRates(unittest.TestCase):

    def test_both_halves_up(self):
        w = why_rates(_reading(rates=_rates(2, 1.2, 20.0)))
        self.assertIn("rising faster", w.title)
        self.assertIn("draws buyers", w.effect)
        self.assertIn("1.83% → 1.94%", w.detail)

    def test_halves_disagree_says_cancel(self):
        # AUD on 1 Dec: well above peers, but its yield and the gap both
        # dropped about 35bp.
        w = why_rates(_reading(Currency.AUD, rates=_rates(
            -1, 1.087, -35.4, now=4.586, prior=4.951)))
        self.assertEqual(
            w.title, "Australian interest rates are falling faster than "
                     "other countries'")
        self.assertIn("cancel out", w.effect)

    def test_gbp_1_dec_gap_widened_while_yield_dipped(self):
        # The live board said "rising faster" beside "4.68% → 4.67%".
        w = why_rates(_reading(Currency.GBP, rates=_rates(
            1, 1.184, 7.1, now=4.667, prior=4.678)))
        self.assertEqual(
            w.title, "UK interest rates are holding up better than other "
                     "countries'")
        self.assertIn("4.68% → 4.67%", w.detail)

    def test_headline_never_contradicts_own_yield(self):
        # Every mix of own-yield move and gap move: a headline may only
        # say "rising" when the yield rose, and "falling" when it fell.
        for own_bps in (-40, -10, -3, -1, 0, 1, 3, 10, 40):
            for gap_bps in (-40, -10, -6, -4, 0, 4, 6, 10, 40):
                prior = 3.00
                now = prior + own_bps / 100
                w = why_rates(_reading(rates=_rates(
                    0, 0.5, float(gap_bps), now=now, prior=prior)))
                with self.subTest(own=own_bps, gap=gap_bps, title=w.title):
                    if "rising" in w.title:
                        self.assertGreaterEqual(own_bps, 2)
                    if "falling" in w.title:
                        self.assertLessEqual(own_bps, -2)
                    # and the verb's direction matches the gap's
                    if gap_bps >= 5:
                        self.assertTrue(any(k in w.title for k in
                                            ("rising faster", "holding up")))
                    if gap_bps <= -5:
                        self.assertTrue(any(k in w.title for k in
                                            ("falling faster", "rising more slowly",
                                             "slipping behind")))

    def test_no_own_yield_falls_back_to_gap_words(self):
        comp = ComponentScore(ComponentKind.RATES, 1, "", Confidence.OK,
                              {"differential_pp": 0.8, "change_bps": 9.0})
        w = why_rates(_reading(rates=comp))
        self.assertEqual(w.title, "Japanese interest rates are gaining on "
                                  "other countries'")

    def test_below_and_steady(self):
        # JPY on 30 Nov: far below peers, little change.
        w = why_rates(_reading(rates=_rates(-1, -2.278, -4.5)))
        self.assertEqual(w.title, "Japanese interest rates are lower than most")
        self.assertIn("lid", w.effect)
        self.assertIn("below the average", w.detail)

    def test_no_data_says_so(self):
        w = why_rates(_reading(Currency.NZD))
        self.assertIn("No interest-rate data", w.title)
        self.assertIn("scores 0", w.detail)


class WhyPositioning(unittest.TestCase):

    def test_closing_shorts_is_buying_back(self):
        w = why_positioning(_reading(pos=_pos(-1, -0.12)),
                            (date(2026, 11, 17), -0.20))
        self.assertIn("betting on JPY to fall", w.title)
        self.assertIn("closing bets against", w.effect)
        # the week before is stated in words, never as "-20%"
        self.assertIn("short 20%", w.detail)
        self.assertNotIn("-20%", w.detail)

    def test_adding_to_longs(self):
        w = why_positioning(_reading(Currency.GBP, pos=_pos(1, 0.15)),
                            (date(2026, 11, 17), 0.10))
        self.assertIn("adding to bets on GBP", w.effect)

    def test_small_change_reads_as_unchanged(self):
        w = why_positioning(_reading(pos=_pos(0, 0.05)),
                            (date(2026, 11, 17), 0.045))
        self.assertIn("about the same", w.detail)
        self.assertIn("no strong bet", w.title)

    def test_usd_is_labelled_derived_and_skips_history(self):
        r = _reading(Currency.USD, pos=_pos(0, 0.055, report=None),
                     derived=True)
        w = why_positioning(r, (date(2026, 11, 17), 0.01))
        self.assertIn("no USD contract", w.detail)
        self.assertNotIn("week before", w.detail)


class WhyCalendar(unittest.TestCase):

    def test_quiet_week(self):
        w = why_calendar(_reading(Currency.NZD), (), next_week=False)
        self.assertEqual("No major New Zealand data this week", w.title)

    def test_counts_and_next_big_one(self):
        t = datetime(2026, 12, 3, 9, 30, tzinfo=MANILA)
        lines = (_line("Tokyo Core CPI y/y", t),
                 _line("Household Spending y/y", t + timedelta(hours=1),
                       impact="medium"))
        w = why_calendar(_reading(), lines, next_week=False)
        self.assertIn("2 key Japanese releases this week (1 high impact)",
                      w.title)
        self.assertIn("Next big one: Tokyo Core CPI y/y", w.detail)

    def test_next_week_wording(self):
        t = datetime(2026, 12, 8, 9, 30, tzinfo=MANILA)
        w = why_calendar(_reading(), (_line("GDP q/q", t),), next_week=True)
        self.assertIn("next week", w.title)


# --------------------------------------------------------------------------
# Watch list
# --------------------------------------------------------------------------

class Watch(unittest.TestCase):
    T = datetime(2026, 12, 3, 9, 30, tzinfo=MANILA)

    def test_rate_decision_leads(self):
        lines = (_line("Tokyo Core CPI y/y", self.T),
                 _line("BOJ Policy Rate", self.T + timedelta(days=1)))
        out = watch_list(_reading(), lines, date(2026, 12, 1), False)
        self.assertTrue(out[0].startswith("The Bank of Japan rate decision"))
        self.assertTrue(any("Tokyo Core CPI y/y Thu 09:30 — high impact" in w
                            for w in out))

    def test_bias_break_uses_correct_side_for_inverted_indicator(self):
        lines = (_line("Unemployment Rate", self.T, cur=Currency.AUD),)
        r = _reading(Currency.AUD, band=Band.BULL, total=3)
        out = watch_list(r, lines, date(2026, 12, 1), False)
        self.assertIn("Unemployment Rate coming in above forecast would work "
                      "against the bullish case.", out)

    def test_bias_break_normal_indicator_bearish(self):
        lines = (_line("CPI y/y", self.T, cur=Currency.EUR),)
        r = _reading(Currency.EUR, band=Band.BEAR, total=-3)
        out = watch_list(r, lines, date(2026, 12, 1), False)
        self.assertIn("CPI y/y coming in above forecast would work against "
                      "the bearish case.", out)

    def test_done_events_are_not_warnings(self):
        lines = (_line("CPI y/y", self.T, done=True),)
        out = watch_list(_reading(rates=_rates(0, 0.0, 0.0)), lines,
                         date(2026, 12, 1), False)
        self.assertFalse(any("CPI" in w for w in out))

    def test_disagreement_crowding_and_staleness(self):
        r = _reading(Currency.CAD,
                     rates=_rates(1, 0.6, 8.0, seen="2026-11-20"),
                     pos=_pos(-2, -0.28, conf=Confidence.STALE,
                              report="2026-11-17"))
        out = " | ".join(watch_list(r, (), date(2026, 12, 1), False))
        self.assertIn("Signals disagree", out)
        self.assertIn("heavily short", out)
        self.assertIn("move sharply up", out)
        self.assertIn("Canadian bond yield data is 11 days old", out)
        self.assertIn("is from 17 Nov", out)

    def test_quiet_card_still_says_something(self):
        r = _reading(rates=_rates(0, 0.0, 0.0), pos=_pos(0, 0.0))
        out = watch_list(r, (), date(2026, 12, 1), False)
        self.assertEqual(len(out), 1)
        self.assertIn("check the other one's card", out[0])

    def test_missing_rates_flagged(self):
        out = watch_list(_reading(Currency.NZD, pos=_pos(0, 0.0)), (),
                         date(2026, 12, 1), False)
        self.assertTrue(any("No interest-rate data for New Zealand" in w
                            for w in out))


class BottomLineAndAssembly(unittest.TestCase):

    def test_every_band_has_a_line(self):
        for band in Band:
            with self.subTest(band=band):
                self.assertTrue(bottom_line(_reading(band=band)))

    def test_story_has_three_whys(self):
        s = build_story(_reading(rates=_rates(0, 0.0, 0.0)), (), None,
                        date(2026, 12, 1), False)
        self.assertEqual(len(s.why), 3)
        self.assertTrue(s.watch)


# --------------------------------------------------------------------------
# Week-before positioning from the archive
# --------------------------------------------------------------------------

class PreviousPositioning(unittest.TestCase):

    def _board(self, as_of, report, share):
        return {"as_of": as_of, "generated_at": as_of + "T00:30:00+00:00",
                "methodology_version": "1.0.0", "sources": {},
                "readings": [{"currency": "EUR", "total": 0, "band": "neutral",
                              "components": [{"kind": "positioning",
                                              "value": 0, "reason": "",
                                              "confidence": "ok",
                                              "inputs": {"report_date": report,
                                                         "net_share_of_oi": share}}]}]}

    def test_picks_latest_strictly_earlier_report(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            for as_of, report, share in [
                    ("2026-11-20", "2026-11-10", -0.05),
                    ("2026-11-24", "2026-11-17", -0.08),
                    ("2026-11-30", "2026-11-24", -0.09)]:
                (path / f"board-{as_of}.json").write_text(
                    json.dumps(self._board(as_of, report, share)))
            (path / "board-2026-11-25.json").write_text("{not json")
            repo = BoardRepository(path)
            self.assertEqual(
                repo.previous_positioning(Currency.EUR, date(2026, 11, 24)),
                (date(2026, 11, 17), -0.08))
            self.assertIsNone(
                repo.previous_positioning(Currency.EUR, date(2026, 11, 10)))
            self.assertIsNone(
                repo.previous_positioning(Currency.JPY, date(2026, 11, 24)))


# --------------------------------------------------------------------------
# The full pipeline: the weekend switch changes what is shown, never a score
# --------------------------------------------------------------------------

class PipelineWeekendSwitch(unittest.TestCase):
    """Runs cli.run end to end with the network replaced by fixed feeds."""

    THIS = json.dumps([
        {"title": "CPI y/y", "country": "USD", "date": "2026-12-03T08:30:00-05:00",
         "impact": "High", "forecast": "3.0%", "previous": "3.1%"},
    ])
    NEXT = json.dumps([
        {"title": "Federal Funds Rate", "country": "USD",
         "date": "2026-12-09T14:00:00-05:00", "impact": "High",
         "forecast": "4.00%", "previous": "3.75%"},
    ])

    def _run(self, now, next_body):
        from unittest import mock
        from wagmacro import cli
        from wagmacro.core.types import RawPayload, SourceStamp
        from wagmacro.ingest import yields as ymod

        def fake_fetch(name, url, *, allow_cache=True):
            body = {"calendar": self.THIS, "calendar_next": next_body}.get(name, "")
            stamp = SourceStamp(name=name, url=url, retrieved_at=now,
                                data_dated=None, transport="http",
                                ok=bool(body))
            return RawPayload(stamp=stamp, body=body)

        empty = ymod.YieldSet(as_of=now.date(), points={},
                              verified_source=True)
        with mock.patch.object(cli.transport, "fetch", fake_fetch), \
             mock.patch.object(cli.transport, "host_reachable", lambda h: True), \
             mock.patch.object(cli.yields_mod, "fetch_all",
                               lambda as_of: (empty, {})):
            return cli.run(now.date(), sample=False, now=now)

    def test_weekday_shows_this_week(self):
        now = datetime(2026, 12, 2, 0, 30, tzinfo=timezone.utc)   # Wed
        board, live, banner, display = self._run(now, self.NEXT)
        self.assertFalse(display.next_week)
        self.assertEqual([e.title for e in display.events], ["CPI y/y"])

    def test_saturday_shows_next_week_and_scores_do_not_move(self):
        sat = datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc)
        board, _, _, display = self._run(sat, self.NEXT)
        self.assertTrue(display.next_week)
        self.assertEqual([e.title for e in display.events],
                         ["Federal Funds Rate"])
        self.assertEqual(display.note, "")

        # Same day, next-week feed missing: same scores, honest note.
        board2, _, _, display2 = self._run(sat, "")
        self.assertEqual(display2.events, [])
        self.assertIn("isn't published yet", display2.note)
        self.assertEqual(
            [(r.currency, r.total, [c.value for c in r.components])
             for r in board.readings],
            [(r.currency, r.total, [c.value for c in r.components])
             for r in board2.readings])


if __name__ == "__main__":
    unittest.main()
