"""Headlines for "Events in play" — DISPLAY ONLY, never scored.

WHERE THEY COME FROM

Eighteen free, keyless feeds, chosen by the news probe run from GitHub's
servers on 14 Dec 2026 (wagmacro/probe/news.py): all seven central
banks' own feeds, and seven market-news feeds. Two were dropped there —
FXStreet refuses a named reader (403) and Yahoo's feed no longer exists
(404) — and GDELT was left out as slow (16 s a search) and off-topic.

HOW THEY ARE READ

  * Under an HONEST name. A site that refuses a plainly named reader is
    telling us not to use it; we do not disguise ourselves to get round
    it.
  * In parallel, one retry each on a hiccup, a short timeout. A dead
    feed only means fewer headlines: it can never stop or delay the
    board beyond the timeout.
  * Into plain Items: title, link, time (UTC), summary, feed. Which
    headlines MEAN something is decided in explain/events.py against
    the rule book, not here.

Nothing here touches a score. The board's three components never see a
headline; a test builds the same board with and without news and checks
the scores are identical.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape

from ..core.types import Currency, SourceStamp

UTC = timezone.utc
USER_AGENT = ("Mozilla/5.0 (compatible; wagmacro/1.2; "
              "+https://github.com/jathniel0805/wagmacro)")
TIMEOUT = 15
RETRY_PAUSE_SECONDS = 3.0


@dataclass(frozen=True)
class Feed:
    group: str                   # "central bank" | "market news"
    who: str                     # shown as the headline's source
    ccy: Currency | None         # the currency it speaks for; None = all
    url: str


C = Currency
FEEDS: tuple[Feed, ...] = (
    Feed("central bank", "Fed", C.USD, "https://www.federalreserve.gov/feeds/press_all.xml"),
    Feed("central bank", "Fed", C.USD, "https://www.federalreserve.gov/feeds/speeches.xml"),
    Feed("central bank", "ECB", C.EUR, "https://www.ecb.europa.eu/rss/press.html"),
    Feed("central bank", "BoE", C.GBP, "https://www.bankofengland.co.uk/rss/news"),
    Feed("central bank", "BoE", C.GBP, "https://www.bankofengland.co.uk/rss/speeches"),
    Feed("central bank", "BoJ", C.JPY, "https://www.boj.or.jp/en/rss/whatsnew.xml"),
    Feed("central bank", "RBA", C.AUD, "https://www.rba.gov.au/rss/rss-cb-media-releases.xml"),
    Feed("central bank", "RBA", C.AUD, "https://www.rba.gov.au/rss/rss-cb-speeches.xml"),
    Feed("central bank", "BoC", C.CAD, "https://www.bankofcanada.ca/content_type/press-releases/feed/"),
    Feed("central bank", "BoC", C.CAD, "https://www.bankofcanada.ca/content_type/speeches/feed/"),
    Feed("central bank", "RBNZ", C.NZD, "https://www.rbnz.govt.nz/feeds/news"),
    Feed("market news", "investingLive", None, "https://investinglive.com/feed/news"),
    Feed("market news", "investingLive", None, "https://investinglive.com/feed/centralbank"),
    Feed("market news", "Investing.com", None, "https://www.investing.com/rss/news_1.rss"),
    Feed("market news", "MarketPulse", None, "https://www.marketpulse.com/feed/"),
    Feed("market news", "CNBC", None, "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
    Feed("market news", "CNBC", None, "https://www.cnbc.com/id/100727362/device/rss/rss.html"),
    # New Zealand's public broadcaster: its business stories are about
    # New Zealand even when a headline does not say so.
    Feed("market news", "RNZ", C.NZD, "https://www.rnz.co.nz/rss/business.xml"),
)


@dataclass(frozen=True)
class Item:
    title: str
    link: str
    when: datetime | None        # UTC; None when the feed's date is unreadable
    summary: str = ""
    feed: Feed | None = None


# --------------------------------------------------------------------------
# Parsing — pure, tested offline (tests/test_probe_news.py, test_events.py)
# --------------------------------------------------------------------------

_TAGS = re.compile(r"<[^>]+>")


def clean(text: str | None) -> str:
    return " ".join(unescape(_TAGS.sub(" ", text or "")).split())


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_date(raw: str | None) -> datetime | None:
    """RFC 822 (RSS), ISO 8601 (Atom, RDF), or GDELT's 20261214T031500Z."""
    if not raw:
        return None
    raw = raw.strip()
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        when = None
    if when is None:
        m = re.fullmatch(r"(\d{8})T(\d{6})Z", raw)
        if m:
            when = datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    if when is None:
        try:
            when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(UTC)


_DATE_TAGS = ("pubdate", "published", "updated", "date", "issued", "modified")


def _child_text(node: ET.Element, names: tuple[str, ...]) -> str | None:
    for name in names:
        for child in node:
            if _local(child.tag) == name and (child.text or "").strip():
                return child.text
    return None


def _item_from(node: ET.Element) -> Item:
    title = clean(_child_text(node, ("title",)))
    link = ""
    for child in node:
        if _local(child.tag) == "link":
            link = (child.get("href") or child.text or "").strip()
            if link and child.get("rel", "alternate") == "alternate":
                break
    summary = clean(_child_text(node, ("description", "summary", "content")))
    return Item(title, link, parse_date(_child_text(node, _DATE_TAGS)), summary[:300])


def parse_feed(body: bytes) -> tuple[str, list[Item]]:
    """(format, items). Format is rss | atom | rdf | json | html | unknown."""
    text = body.decode("utf-8-sig", errors="replace").lstrip()
    if text.startswith(("{", "[")):
        try:
            data = json.loads(text)
        except ValueError:
            return "unknown", []
        arts = data.get("articles", []) if isinstance(data, dict) else []
        return "json", [Item(clean(a.get("title")), a.get("url", ""),
                             parse_date(a.get("seendate")))
                        for a in arts if isinstance(a, dict)]
    head = text[:400].lower()
    if "<html" in head or "<!doctype html" in head:
        return "html", []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return "unknown", []
    kind = {"rss": "rss", "feed": "atom", "rdf": "rdf"}.get(_local(root.tag), "unknown")
    nodes = [n for n in root.iter() if _local(n.tag) in ("item", "entry")]
    return kind, [_item_from(n) for n in nodes]


def safe_link(url: str) -> str:
    """A link the page may show: http(s) only. A feed could carry
    `javascript:` or worse; that becomes no link at all."""
    url = (url or "").strip()
    return url if re.match(r"https?://", url, re.I) else ""


# --------------------------------------------------------------------------
# Fetch
# --------------------------------------------------------------------------

def _get(url: str) -> tuple[int, bytes]:
    """(status, body). Never raises. One retry on a hiccup, none on a
    refusal: a 403 or 404 is an answer, not a hiccup."""
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/rss+xml, application/atom+xml, "
                          "application/xml, text/xml;q=0.9, */*;q=0.5"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and exc.code < 500:
                return exc.code, b""
            status = exc.code
        except Exception:                                   # noqa: BLE001
            status = 0
        if attempt == 0:
            time.sleep(RETRY_PAUSE_SECONDS)
    return status, b""


def _one(feed: Feed) -> tuple[Feed, int, list[Item]]:
    status, body = _get(feed.url)
    if status != 200:
        return feed, status, []
    _kind, items = parse_feed(body)
    return feed, status, [Item(i.title, safe_link(i.link), i.when, i.summary, feed)
                          for i in items if i.title]


def fetch(now: datetime, feeds: tuple[Feed, ...] = FEEDS
          ) -> tuple[list[Item], SourceStamp]:
    """Every feed in parallel. Returns (items, stamp)."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_one, feeds))
    items = [i for _f, _s, got in results for i in got]
    answered = sum(1 for _f, s, got in results if s == 200 and got)
    failed = [f"{f.who} ({s or 'no answer'})" for f, s, got in results
              if s != 200 or not got]
    ok = answered > 0
    return items, SourceStamp(
        name="news", url="central-bank and market-news feeds",
        retrieved_at=now, data_dated=now.date(),
        transport="http" if ok else "unavailable", ok=ok,
        detail=(f"{len(items)} headlines from {answered} of {len(feeds)} feeds"
                + (f"; no answer from {', '.join(failed)}" if failed else "")
                + " — display only, never scored"))
