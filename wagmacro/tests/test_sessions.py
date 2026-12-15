"""Market sessions: the hours, daylight saving, the weekend, and the page.

Expected Manila hours were worked out by hand from each centre's own
clock, not from the code under test.
"""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from wagmacro.core.types import Currency as C
from wagmacro.explain import sessions as S
from wagmacro.explain.week import EventLine, to_manila
from wagmacro.render import html, viewmodel

UTC = timezone.utc


def mnl(y, mo, d, h, mi=0) -> datetime:
    """A Manila wall-clock time as UTC."""
    return datetime(y, mo, d, h, mi, tzinfo=UTC) - timedelta(hours=8)


def hours(now: datetime, key: str) -> tuple[str, str]:
    """Manila start/end of the session window open at, or next after, now."""
    for w in S.windows(now):
        if w.key == key and w.end > now:
            return S.manila_hm(w.start), S.manila_hm(w.end)
    raise AssertionError(f"no {key} window")


class Hours(unittest.TestCase):

    def test_december(self):
        # London on GMT, New York on EST, Sydney on AEDT (UTC+11).
        now = mnl(2026, 12, 15, 3)                    # Tue 03:00 Manila
        self.assertEqual(hours(now, "asia"), ("05:00", "16:00"))
        self.assertEqual(hours(now, "london"), ("16:00", "01:00"))
        self.assertEqual(hours(now, "ny"), ("21:00", "06:00"))

    def test_july(self):
        # London on BST, New York on EDT, Sydney on AEST (UTC+10).
        now = mnl(2027, 7, 14, 3)                     # Wed 03:00 Manila
        self.assertEqual(hours(now, "asia"), ("06:00", "16:00"))
        self.assertEqual(hours(now, "london"), ("15:00", "00:00"))
        self.assertEqual(hours(now, "ny"), ("20:00", "05:00"))

    def test_march_gap_between_us_and_uk_clock_changes(self):
        # US moves on 14 Mar 2027, the UK on 28 Mar: for two weeks New
        # York is an hour earlier while London has not moved yet.
        now = mnl(2027, 3, 17, 3)                     # Wed
        self.assertEqual(hours(now, "london"), ("16:00", "01:00"))
        self.assertEqual(hours(now, "ny"), ("20:00", "05:00"))

    def test_april_sydney_clock_change(self):
        # Sydney leaves daylight saving on 4 Apr 2027: Asia opens later.
        self.assertEqual(hours(mnl(2027, 4, 1, 3), "asia"), ("05:00", "16:00"))
        self.assertEqual(hours(mnl(2027, 4, 6, 3), "asia"), ("06:00", "16:00"))


class Weekend(unittest.TestCase):

    def test_closed_from_friday_close_to_sunday_open(self):
        sat = mnl(2026, 12, 19, 11)                   # Sat 11:00 Manila
        st = S.state_at(sat, S.windows(sat), S.closed_periods(sat))
        self.assertTrue(st.closed)
        self.assertEqual(st.open, ())
        self.assertEqual(st.watch_key, "closed")

    def test_week_ends_and_starts_on_new_york_17_00(self):
        sat = mnl(2026, 12, 19, 11)
        c = [w for w in S.closed_periods(sat) if w.start <= sat < w.end][0]
        self.assertEqual(S.manila_day(c.start), "Sat 06:00")   # Fri 17:00 EST
        self.assertEqual(S.manila_day(c.end), "Mon 06:00")     # Sun 17:00 EST

    def test_monday_asia_clipped_to_market_open_in_december(self):
        # Sydney 08:00 Monday is 05:00 Manila, but New York is still on
        # Sunday 16:00 then — the market opens an hour later.
        sat = mnl(2026, 12, 19, 11)
        self.assertEqual(hours(sat, "asia"), ("06:00", "16:00"))

    def test_monday_asia_not_clipped_in_july(self):
        sat = mnl(2027, 7, 17, 11)
        self.assertEqual(hours(sat, "asia"), ("06:00", "16:00"))
        c = [w for w in S.closed_periods(sat) if w.start <= sat < w.end][0]
        self.assertEqual(S.manila_day(c.end), "Mon 05:00")     # Sun 17:00 EDT

    def test_no_window_falls_on_a_weekend(self):
        now = mnl(2026, 12, 15, 3)
        closed = S.closed_periods(now, 30)
        for w in S.windows(now, 30):
            for c in closed:
                self.assertFalse(w.start < c.end and c.start < w.end,
                                 f"{w} overlaps {c}")

    def test_friday_new_york_runs_to_the_close(self):
        fri = mnl(2026, 12, 18, 23)                   # Fri 23:00 Manila
        st = S.state_at(fri, S.windows(fri), S.closed_periods(fri))
        self.assertEqual(st.open, ("london", "ny"))
        self.assertEqual(hours(fri, "ny"), ("21:00", "06:00"))


class States(unittest.TestCase):

    def at(self, t):
        return S.state_at(t, S.windows(t), S.closed_periods(t))

    def test_each_state(self):
        self.assertEqual(self.at(mnl(2026, 12, 15, 10)).watch_key, "asia")
        self.assertEqual(self.at(mnl(2026, 12, 15, 18)).watch_key, "london")
        self.assertEqual(self.at(mnl(2026, 12, 15, 22)).watch_key, "overlap")
        self.assertEqual(self.at(mnl(2026, 12, 16, 3)).watch_key, "ny")

    def test_between_sessions_in_july(self):
        # New York closes 05:00, Asia opens 06:00 Manila.
        st = self.at(mnl(2027, 7, 14, 5, 30))
        self.assertEqual(st.watch_key, "between")
        self.assertFalse(st.closed)

    def test_asia_and_london_overlap_in_summer_shows_london(self):
        st = self.at(mnl(2027, 7, 14, 15, 30))
        self.assertEqual(st.open, ("asia", "london"))
        self.assertEqual(st.watch_key, "london")

    def test_windows_cover_eight_days_ahead(self):
        now = mnl(2026, 12, 15, 3)
        last = max(w.end for w in S.windows(now))
        self.assertGreater(last, now + timedelta(days=6))

    def test_every_list_has_a_title(self):
        self.assertEqual(set(S.watch_lists()), set(S.WATCH_TITLE))

    def test_currency_lists(self):
        by = {s.key: s.currencies for s in S.SESSIONS}
        self.assertEqual(by["asia"], ("JPY", "AUD", "NZD", "CNH", "SGD"))
        self.assertEqual(by["london"], ("EUR", "GBP", "CHF"))
        self.assertEqual(by["ny"], ("USD", "CAD", "EUR", "GBP", "JPY"))
        self.assertEqual(set(S.SCORED), {c.value for c in C})


def cview(code, total, lit=0):
    inplay = None
    if lit:
        inplay = viewmodel.InPlayView(themes=(), more=lit, coming_up=())
    return viewmodel.CurrencyView(
        code=code, total=total, total_display=f"{total:+d}",
        band_class="bull", band_label="BULL", derived=False, note="",
        components=(), degraded=False, bar_pct=50.0, inplay=inplay)


def line(when_mnl: datetime, title, impact="high") -> EventLine:
    w = to_manila(when_mnl)
    return EventLine(when_label=w.strftime("%a %H:%M"), title=title,
                     impact=impact, forecast="—", previous="—", actual="—",
                     done=False, rate_decision=False, impact_up=None,
                     impact_down=None, when=w)


CURRENCIES = [cview("USD", -2), cview("EUR", 3, lit=2), cview("GBP", -4),
              cview("JPY", 1), cview("AUD", 0), cview("CAD", -1),
              cview("NZD", 2)]


class Page(unittest.TestCase):

    def view(self, now, weeks=None):
        return viewmodel.sessions_view(now, CURRENCIES, weeks or {})

    def test_chips(self):
        sv = self.view(mnl(2026, 12, 15, 15, 18))
        asia = sv.tiles[0]
        self.assertEqual([c.code for c in asia.chips],
                         ["JPY", "AUD", "NZD", "CNH", "SGD"])
        self.assertEqual(asia.chips[0].display, "▲+1")
        self.assertEqual(asia.chips[1].display, "0")
        self.assertEqual(asia.chips[3].cls, "wo")
        eur = sv.tiles[1].chips[0]
        self.assertEqual((eur.display, eur.cls, eur.lit, eur.href),
                         ("▲+3", "up", 2, "#eur"))

    def test_status_at_build_time(self):
        sv = self.view(mnl(2026, 12, 15, 15, 18))
        self.assertEqual(sv.tiles[0].status, "OPEN · closes in 42m")
        self.assertTrue(sv.tiles[0].on)
        self.assertEqual(sv.tiles[1].status, "opens Tue 16:00 · in 42m")
        self.assertEqual(sv.tiles[2].status, "opens Tue 21:00 · in 5h 42m")
        shown = [w.key for w in sv.watch if w.shown]
        self.assertEqual(shown, ["asia"])

    def test_weekend_build(self):
        sv = self.view(mnl(2026, 12, 19, 11))
        self.assertEqual([t.status for t in sv.tiles], ["closed"] * 3)
        closed = [w for w in sv.watch if w.key == "closed"][0]
        self.assertTrue(closed.shown)
        self.assertEqual(closed.items[0],
                         "Reopens Mon 06:00 Manila (Sunday 17:00 New York)")

    def test_weekday_build_still_carries_the_reopen_line(self):
        # Built Friday, read Saturday: the script needs the line to exist.
        sv = self.view(mnl(2026, 12, 18, 14))
        closed = [w for w in sv.watch if w.key == "closed"][0]
        self.assertFalse(closed.shown)
        self.assertTrue(closed.items[0].startswith("Reopens Mon 06:00"))

    def test_next_high_impact_skips_past_and_medium(self):
        now = mnl(2026, 12, 15, 15, 18)
        weeks = {
            C.GBP: (line(mnl(2026, 12, 15, 9), "Old CPI"),
                    line(mnl(2026, 12, 16, 15), "CPI y/y"),),
            C.USD: (line(mnl(2026, 12, 15, 20, 30), "Retail Sales m/m",
                         impact="medium"),
                    line(mnl(2026, 12, 16, 21, 30), "Core CPI m/m"),),
        }
        sv = self.view(now, weeks)
        self.assertEqual(sv.next_up, "GBP · CPI y/y · Wed 15:00 · in 23h 42m")
        data = json.loads(sv.data_json)
        self.assertEqual([e["x"] for e in data["ev"]],
                         ["GBP · CPI y/y · Wed 15:00",
                          "USD · Core CPI m/m · Wed 21:30"])

    def test_hostile_event_title_cannot_break_out_of_the_script(self):
        now = mnl(2026, 12, 15, 15, 18)
        weeks = {C.USD: (line(mnl(2026, 12, 16, 1),
                              "</script><img src=x onerror=alert(1)>&"),)}
        sv = self.view(now, weeks)
        self.assertNotIn("<", sv.data_json)
        self.assertNotIn(">", sv.data_json)
        self.assertNotIn("&", sv.data_json)
        self.assertIn("</script><img",
                      json.loads(sv.data_json)["ev"][0]["x"])
        out = html._sessions(sv)
        self.assertEqual(out.count("<script"), 2)
        self.assertEqual(out.count("</script>"), 2)

    def test_rendered_page(self):
        sv = self.view(mnl(2026, 12, 15, 15, 18))
        out = html._sessions(sv)
        for key in ("asia", "london", "ny"):
            self.assertIn(f'id="ses-{key}"', out)
        for key in S.watch_lists():
            self.assertIn(f'data-k="{key}"', out)
        # Exactly one list visible without the script.
        self.assertEqual(len(re.findall(r'class="ses-w" data-k="\w+">', out)), 1)
        self.assertIn('id="ses-reopen"', out)
        self.assertIn('class="ses-c wo mono"', out)
        self.assertIn('href="#eur"', out)
        self.assertIn("&bull;2", out)

    def test_strip_left_off_without_the_time_zone_database(self):
        with mock.patch.object(S, "_zone", side_effect=KeyError("tz")), \
                mock.patch("builtins.print"):
            self.assertIsNone(viewmodel._sessions_or_none(
                mnl(2026, 12, 15, 15), CURRENCIES, {}))
        self.assertEqual(html._sessions(None), "")

    def test_never_scored(self):
        # Display only: the module reaches nothing that feeds a score.
        src = open(S.__file__, encoding="utf-8").read()
        imports = re.findall(r"^\s*(?:from|import)\s+(\S+)", src, re.M)
        self.assertEqual(sorted(set(imports)),
                         [".week", "__future__", "dataclasses", "datetime",
                          "zoneinfo"])

if __name__ == "__main__":
    unittest.main()
