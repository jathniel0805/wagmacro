"""Tests for the 2 Dec 2026 reliability fixes.

  1. LIVE means the real data arrived. A blocked FRONT PAGE must not
     stop a board whose data downloaded fine — the exact 2 Dec failure.
  2. One retry on a hiccup, never on a 404.
  3. The page knows when it is out of date.
"""

from __future__ import annotations

import io
import json
import unittest
import urllib.error
from datetime import datetime, timezone
from unittest import mock

from wagmacro.core.types import SourceStamp
from wagmacro.explain.week import MANILA, stale_after

UTC = timezone.utc


def stamp(name, ok=True, transport="http"):
    return SourceStamp(name=name, url="u", retrieved_at=None, data_dated=None,
                       transport=transport, ok=ok)


class LiveMeansDataArrived(unittest.TestCase):

    def test_failed_feeds(self):
        from wagmacro.cli import _failed_feeds
        self.assertEqual(_failed_feeds({"cot": stamp("cot"),
                                        "calendar": stamp("calendar")}), [])
        self.assertEqual(
            _failed_feeds({"cot": stamp("cot"),
                           "calendar": stamp("calendar", ok=False,
                                             transport="unavailable")}),
            ["news calendar (nfs.faireconomy.media)"])
        # a replay from cache is not live
        self.assertEqual(len(_failed_feeds({"cot": stamp("cot", transport="cache"),
                                            "calendar": stamp("calendar")})), 1)
        self.assertEqual(len(_failed_feeds({})), 2)

    FF = json.dumps([{"title": "CPI y/y", "country": "USD",
                      "date": "2026-12-03T08:30:00-05:00", "impact": "High",
                      "forecast": "3.0%", "previous": "3.1%"}])

    def _run(self, calendar_ok=True):
        from wagmacro import cli
        from wagmacro.core.types import RawPayload
        from wagmacro.ingest import yields as ymod
        now = datetime(2026, 12, 2, 4, 0, tzinfo=UTC)

        def fake_fetch(name, url, *, allow_cache=True):
            body = {"cot": "anything", "calendar": self.FF if calendar_ok else ""}.get(name, "")
            ok = bool(body)
            return RawPayload(stamp=SourceStamp(
                name=name, url=url, retrieved_at=now, data_dated=None,
                transport="http" if ok else "unavailable", ok=ok), body=body)

        empty = ymod.YieldSet(as_of=now.date(), points={}, verified_source=True)
        with mock.patch.object(cli.transport, "fetch", fake_fetch), \
             mock.patch.object(cli.transport, "host_reachable", lambda h: False), \
             mock.patch.object(cli.cot_mod, "parse", lambda p: {}), \
             mock.patch.object(cli.yields_mod, "fetch_all", lambda a: (empty, {})), \
             mock.patch.object(cli.actuals_mod, "fetch",
                               lambda d, n: ([], stamp("actuals"))), \
             mock.patch.object(cli.news_mod, "fetch",
                               lambda n: ([], stamp("news"))):
            return cli.run(now.date(), sample=False, now=now)

    def test_front_pages_blocked_but_data_fine_is_live(self):
        # Every front page "unreachable", every real file downloaded.
        board, live, banner, _ = self._run(calendar_ok=True)
        self.assertTrue(live)
        self.assertNotIn("NO LIVE DATA", banner)

    def test_real_data_missing_is_not_live(self):
        board, live, banner, _ = self._run(calendar_ok=False)
        self.assertFalse(live)
        self.assertIn("NO LIVE DATA", banner)
        self.assertIn("news calendar (nfs.faireconomy.media)", banner)


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Retry(unittest.TestCase):

    def test_transport_retries_a_hiccup(self):
        from wagmacro.ingest import transport
        calls = []

        def urlopen(req, timeout=0):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.URLError("timed out")
            return _Resp(b"[1,2,3]")

        with mock.patch.object(transport.urllib.request, "urlopen", urlopen), \
             mock.patch.object(transport.time, "sleep", lambda s: None):
            p = transport.fetch("x", "https://example.invalid/x", allow_cache=False)
        self.assertEqual(len(calls), 2)
        self.assertTrue(p.stamp.ok)
        self.assertEqual(p.stamp.detail, "succeeded on retry")

    def test_transport_never_retries_a_404(self):
        from wagmacro.ingest import transport
        calls = []

        def urlopen(req, timeout=0):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)

        with mock.patch.object(transport.urllib.request, "urlopen", urlopen), \
             mock.patch.object(transport.time, "sleep", lambda s: None):
            p = transport.fetch("x", "https://example.invalid/x", allow_cache=False)
        self.assertEqual(len(calls), 1)
        self.assertFalse(p.stamp.ok)

    def test_transport_gives_up_after_two(self):
        from wagmacro.ingest import transport
        calls = []

        def urlopen(req, timeout=0):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)

        with mock.patch.object(transport.urllib.request, "urlopen", urlopen), \
             mock.patch.object(transport.time, "sleep", lambda s: None):
            p = transport.fetch("x", "https://example.invalid/x", allow_cache=False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(p.stamp.transport, "unavailable")

    def test_yields_retry_503_not_404(self):
        from wagmacro.ingest import yields as ymod
        seen = []

        def urlopen(req, timeout=0):
            seen.append(req.full_url)
            if req.full_url.endswith("/busy") and seen.count(req.full_url) == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
            if req.full_url.endswith("/missing"):
                raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
            return _Resp(b"data")

        with mock.patch.object(ymod.urllib.request, "urlopen", urlopen), \
             mock.patch.object(ymod.time, "sleep", lambda s: None):
            self.assertEqual(ymod._get("https://e.invalid/busy"), (200, b"data"))
            self.assertEqual(ymod._get("https://e.invalid/missing"), (404, b""))
        self.assertEqual(seen.count("https://e.invalid/busy"), 2)
        self.assertEqual(seen.count("https://e.invalid/missing"), 1)


class StaleAfter(unittest.TestCase):

    def m(self, *a):
        return datetime(*a, tzinfo=MANILA)

    def test_weekday_morning_board(self):
        # Tue 08:20 board -> stale from Wed 09:47.
        self.assertEqual(stale_after(self.m(2026, 12, 1, 8, 20)),
                         self.m(2026, 12, 2, 9, 47))

    def test_overnight_refresh_still_expects_this_morning(self):
        # A 04:17 refresh: the 07:47 build is still due today.
        self.assertEqual(stale_after(self.m(2026, 12, 2, 4, 17)),
                         self.m(2026, 12, 2, 9, 47))

    def test_saturday_board_lasts_to_monday(self):
        self.assertEqual(stale_after(self.m(2026, 12, 5, 7, 50)),
                         self.m(2026, 12, 7, 9, 47))

    def test_friday_night_expects_saturday(self):
        self.assertEqual(stale_after(self.m(2026, 12, 4, 23, 17)),
                         self.m(2026, 12, 5, 9, 47))

    def test_utc_input(self):
        # Tue 04:02 UTC = Tue 12:02 Manila (today's manual run).
        got = stale_after(datetime(2026, 12, 2, 4, 2, tzinfo=UTC))
        self.assertEqual(got, self.m(2026, 12, 3, 9, 47))

    def test_page_carries_the_hidden_banner(self):
        from wagmacro.cli import run
        from wagmacro.render import html, viewmodel
        board, live, banner, _ = run(datetime(2026, 10, 13).date(), sample=True)
        page = html.render(viewmodel.build(board, live=live, banner=banner))
        self.assertIn('id="stale" hidden data-deadline="', page)
        self.assertIn("OUT OF DATE", page)


if __name__ == "__main__":
    unittest.main()
