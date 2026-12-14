"""Offline tests for the news probe's helpers.

The probe decides whether a feed is usable from what these helpers read.
If the reader misread a format or a date, the probe would report a good
feed as dead (or a dead one as fresh) — so each format the feeds use is
tested here, in the shapes they actually come in.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from wagmacro.probe.news import (FEEDS, Item, extract_feed_links, parse_date,
                                 parse_feed, theme_hits)

UTC = timezone.utc

RSS2 = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:a10="http://www.w3.org/2005/Atom"><channel>
<title>Reserve Bank of New Zealand News Releases</title>
<item><guid isPermaLink="false">{1}</guid>
 <link>https://www.rbnz.govt.nz/news/2026/11/ocr-held</link>
 <title>OCR held at 2.75%</title>
 <description>&lt;p&gt;The Monetary Policy Committee &amp;amp; ...&lt;/p&gt;</description>
 <pubDate>Wed, 25 Nov 2026 14:00:00 +1300</pubDate></item>
<item><title>Undated note</title><link>https://x/2</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>BoE</title>
<entry><title type="html">Andrew Bailey: speech on the outlook</title>
 <link rel="alternate" href="https://www.bankofengland.co.uk/speech/2026/x"/>
 <updated>2026-12-10T09:30:00Z</updated>
 <summary>Remarks on inflation</summary></entry>
</feed>"""

RDF = b"""<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>Bank of Japan</title></channel>
<item rdf:about="https://www.boj.or.jp/en/x.htm">
 <title>Statement on Monetary Policy</title>
 <link>https://www.boj.or.jp/en/x.htm</link>
 <dc:date>2026-12-11T12:00:00+09:00</dc:date></item>
</rdf:RDF>"""

GDELT_JSON = b"""{"articles": [
 {"url": "https://example.com/a", "title": "US weighs new tariffs on imports",
  "seendate": "20261214T031500Z", "domain": "oilprice.com", "language": "English"}]}"""


class Dates(unittest.TestCase):

    def test_rfc822_with_offset(self):
        self.assertEqual(parse_date("Wed, 25 Nov 2026 14:00:00 +1300"),
                         datetime(2026, 11, 25, 1, 0, tzinfo=UTC))

    def test_rfc822_gmt(self):
        self.assertEqual(parse_date("Mon, 14 Dec 2026 03:15:00 GMT"),
                         datetime(2026, 12, 14, 3, 15, tzinfo=UTC))

    def test_iso_and_z(self):
        self.assertEqual(parse_date("2026-12-11T12:00:00+09:00"),
                         datetime(2026, 12, 11, 3, 0, tzinfo=UTC))
        self.assertEqual(parse_date("2026-12-10T09:30:00Z"),
                         datetime(2026, 12, 10, 9, 30, tzinfo=UTC))

    def test_gdelt(self):
        self.assertEqual(parse_date("20261214T031500Z"),
                         datetime(2026, 12, 14, 3, 15, tzinfo=UTC))

    def test_naive_is_utc_and_rubbish_is_none(self):
        self.assertEqual(parse_date("2026-12-10 09:30"),
                         datetime(2026, 12, 10, 9, 30, tzinfo=UTC))
        self.assertIsNone(parse_date("last Tuesday"))
        self.assertIsNone(parse_date(""))
        self.assertIsNone(parse_date(None))


class Formats(unittest.TestCase):

    def test_rss2(self):
        kind, items = parse_feed(RSS2)
        self.assertEqual(kind, "rss")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].title, "OCR held at 2.75%")
        self.assertEqual(items[0].when, datetime(2026, 11, 25, 1, 0, tzinfo=UTC))
        self.assertIn("Monetary Policy Committee &", items[0].summary)   # tags stripped
        self.assertIsNone(items[1].when)                                  # kept, flagged undated

    def test_atom(self):
        kind, items = parse_feed(ATOM)
        self.assertEqual(kind, "atom")
        self.assertEqual(items[0].link, "https://www.bankofengland.co.uk/speech/2026/x")
        self.assertEqual(items[0].when, datetime(2026, 12, 10, 9, 30, tzinfo=UTC))

    def test_rdf(self):
        kind, items = parse_feed(RDF)
        self.assertEqual(kind, "rdf")
        self.assertEqual(items[0].title, "Statement on Monetary Policy")
        self.assertEqual(items[0].when, datetime(2026, 12, 11, 3, 0, tzinfo=UTC))

    def test_gdelt_json(self):
        kind, items = parse_feed(GDELT_JSON)
        self.assertEqual(kind, "json")
        self.assertEqual(items[0].title, "US weighs new tariffs on imports")
        self.assertEqual(items[0].summary, "")          # the domain is not text to match

    def test_html_and_rubbish(self):
        self.assertEqual(parse_feed(b"<!DOCTYPE html><html>blocked</html>"), ("html", []))
        self.assertEqual(parse_feed(b"<rss><unclosed>"), ("unknown", []))
        self.assertEqual(parse_feed(b""), ("unknown", []))
        self.assertEqual(parse_feed(b"\xef\xbb\xbf" + RSS2)[0], "rss")   # BOM tolerated


class Links(unittest.TestCase):

    def test_feed_links_only(self):
        html = """<a href="/feeds/news">news</a> <a href="/about">x</a>
                  <a href="https://www.boj.or.jp/en/rss/whatsnew.xml">rss</a>
                  <a href="/content_type/speeches/feed/">sp</a>
                  <a href="/feeds/news">dup</a>"""
        self.assertEqual(extract_feed_links(html, "https://www.rbnz.govt.nz/feeds"), [
            "https://www.rbnz.govt.nz/feeds/news",
            "https://www.boj.or.jp/en/rss/whatsnew.xml",
            "https://www.rbnz.govt.nz/content_type/speeches/feed/",
        ])


class Themes(unittest.TestCase):
    NOW = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)

    def _item(self, title, hours_ago, summary=""):
        when = None if hours_ago is None else self.NOW - timedelta(hours=hours_ago)
        return ("src", Item(title, "", when, summary))

    def test_lights_on_recent_dated_matches_only(self):
        pool = [self._item("US weighs new tariffs on Chinese imports", 2),
                self._item("Tariffs back in focus", 60),         # too old
                self._item("Tariff talk resumes", None),         # undated: never lights
                self._item("Markets quiet", 1)]
        hits = dict(theme_hits(pool, self.NOW))
        self.assertEqual([h[1].title for h in hits["Tariffs / trade war"]],
                         ["US weighs new tariffs on Chinese imports"])

    def test_word_boundaries(self):
        pool = [self._item("Boiling point for spoiled markets", 1),   # not "oil"
                self._item("Federal budget talks", 1),                # not "Fed"
                self._item("Brent crude jumps 4%", 1)]
        hits = dict(theme_hits(pool, self.NOW))
        self.assertEqual(len(hits["Oil price shock"]), 1)
        self.assertEqual(hits["Fed"], [])

    def test_summary_counts_and_newest_first(self):
        pool = [self._item("Yen slides", 5, summary="Japan's MoF warns of intervention"),
                self._item("BoJ's Ueda speaks", 1)]
        hits = dict(theme_hits(pool, self.NOW))["BoJ / Japan intervention"]
        self.assertEqual([h[1].title for h in hits], ["BoJ's Ueda speaks", "Yen slides"])


    def test_same_story_from_two_feeds_counts_once(self):
        pool = [("a", Item("US weighs new tariffs!", "", self.NOW, "")),
                ("b", Item("US weighs new tariffs", "", self.NOW, ""))]
        self.assertEqual(len(dict(theme_hits(pool, self.NOW))["Tariffs / trade war"]), 1)


class FeedList(unittest.TestCase):

    def test_every_central_bank_has_a_feed(self):
        ccys = {f.ccy for f in FEEDS if f.group == "central bank"}
        self.assertEqual(ccys, {"USD", "EUR", "GBP", "JPY", "AUD", "CAD", "NZD"})

    def test_https_and_unique(self):
        urls = [f.url for f in FEEDS]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(all(u.startswith("https://") for u in urls))


if __name__ == "__main__":
    unittest.main()
