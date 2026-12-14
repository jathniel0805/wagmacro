"""Probe: which free news feeds can the board read, and is there enough in them?

A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

The next feature is an "Events in play" section on each currency card:
a RULE BOOK of themes that move FX (tariffs, oil, war, central-bank
speakers, Japan intervention…), each lit up when today's headlines
match it, with "if X → CCY ▲/▼" lines written in advance. Display only,
never scored. Before writing a line of it, this answers, from GitHub's
own servers:

  1. REACH     Which feeds answer at all, and in what format
               (RSS, Atom, RSS 1.0/RDF, JSON)?
  2. FRESH     How many items carry a readable date, how new is the
               newest, how many landed in the last 24 hours? A feed
               that is reachable but posts twice a month is a weak
               signal for a board that refreshes every session.
  3. FIND      For a central bank whose feed fails, which feed links
               does its own RSS page list today?
  4. THEMES    A SAMPLE rule book run over every headline found: would
               the themes have lit up, and on what? This is a smell
               test of the approach, not the final rule book.

Sources are FREE and KEYLESS only, and asked under an honest name. A
site that refuses a plainly named reader is telling us not to use it;
the probe reports that and does not disguise itself to get round it.

Run:  python -m wagmacro.probe.news
It always exits 0: a failed probe is a finding, not a broken build.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import quote, urljoin

UTC = timezone.utc
_UA = "Mozilla/5.0 (compatible; wagmacro/1.2; +https://github.com/jathniel0805/wagmacro)"
_TIMEOUT = 25
GDELT_PAUSE = 6.0          # GDELT asks for no more than one call per 5 s


# --------------------------------------------------------------------------
# What to try
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Feed:
    group: str        # "central bank" | "market news" | "event index"
    who: str          # short label for the log
    ccy: str          # the currency it speaks for, or "ALL"
    url: str


FEEDS: tuple[Feed, ...] = (
    # Central banks — official, slow, authoritative.
    Feed("central bank", "Fed press releases", "USD",
         "https://www.federalreserve.gov/feeds/press_all.xml"),
    Feed("central bank", "Fed speeches", "USD",
         "https://www.federalreserve.gov/feeds/speeches.xml"),
    Feed("central bank", "ECB press", "EUR",
         "https://www.ecb.europa.eu/rss/press.html"),
    Feed("central bank", "BoE news", "GBP",
         "https://www.bankofengland.co.uk/rss/news"),
    Feed("central bank", "BoE speeches", "GBP",
         "https://www.bankofengland.co.uk/rss/speeches"),
    Feed("central bank", "BoJ what's new", "JPY",
         "https://www.boj.or.jp/en/rss/whatsnew.xml"),
    Feed("central bank", "RBA media releases", "AUD",
         "https://www.rba.gov.au/rss/rss-cb-media-releases.xml"),
    Feed("central bank", "RBA speeches", "AUD",
         "https://www.rba.gov.au/rss/rss-cb-speeches.xml"),
    Feed("central bank", "BoC press releases", "CAD",
         "https://www.bankofcanada.ca/content_type/press-releases/feed/"),
    Feed("central bank", "BoC speeches", "CAD",
         "https://www.bankofcanada.ca/content_type/speeches/feed/"),
    Feed("central bank", "RBNZ news", "NZD",
         "https://www.rbnz.govt.nz/feeds/news"),
    # Market news — fast, broad, the part that sees tariffs and wars.
    Feed("market news", "investingLive news", "ALL",
         "https://investinglive.com/feed/news"),
    Feed("market news", "investingLive central banks", "ALL",
         "https://investinglive.com/feed/centralbank"),
    Feed("market news", "FXStreet news", "ALL",
         "https://www.fxstreet.com/rss/news"),
    Feed("market news", "Investing.com forex news", "ALL",
         "https://www.investing.com/rss/news_1.rss"),
    Feed("market news", "MarketPulse", "ALL",
         "https://www.marketpulse.com/feed/"),
    Feed("market news", "CNBC economy", "ALL",
         "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
    Feed("market news", "CNBC world", "ALL",
         "https://www.cnbc.com/id/100727362/device/rss/rss.html"),
    Feed("market news", "Yahoo Finance", "ALL",
         "https://finance.yahoo.com/news/rssindex"),
    Feed("market news", "RNZ business", "NZD",
         "https://www.rnz.co.nz/rss/business.xml"),
)

#: GDELT indexes world news in many languages and answers keyword
#: queries — the wide net for unscheduled events. English only here.
GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_QUERIES = (
    ("tariffs / trade", "(tariff OR tariffs OR \"trade war\")"),
    ("central banks", "(\"central bank\" OR \"interest rate\")"),
)

#: Each central bank's own list of feeds — read only if its feed fails.
INDEX_PAGES = {
    "USD": "https://www.federalreserve.gov/feeds/feeds.htm",
    "EUR": "https://www.ecb.europa.eu/home/html/rss.en.html",
    "GBP": "https://www.bankofengland.co.uk/rss",
    "JPY": "https://www.boj.or.jp/en/about/services/rss.htm",
    "AUD": "https://www.rba.gov.au/updates/rss-feeds.html",
    "CAD": "https://www.bankofcanada.ca/rss-feeds/",
    "NZD": "https://www.rbnz.govt.nz/feeds",
}

#: A SAMPLE rule book: theme -> headline pattern. Only for the smell
#: test in step 4; the real one gets per-currency if/then lines.
SAMPLE_THEMES: tuple[tuple[str, str], ...] = (
    ("Tariffs / trade war", r"\btariffs?\b|trade war|import dut(y|ies)|export curbs?"),
    ("Oil price shock", r"\boil\b|\bopec\b|\bcrude\b|\bbrent\b"),
    ("War / geopolitics", r"\bwar\b|missile|invasion|ceasefire|sanctions?|airstrike"),
    ("Fed", r"\bfed\b|\bfomc\b|powell|federal reserve"),
    ("ECB", r"\becb\b|lagarde|european central bank"),
    ("BoE", r"\bboe\b|bank of england|bailey"),
    ("BoJ / Japan intervention", r"\bboj\b|bank of japan|ueda|intervention|\bmof\b|japan finance minist"),
    ("RBA", r"\brba\b|reserve bank of australia|bullock"),
    ("BoC", r"\bboc\b|bank of canada|macklem"),
    ("RBNZ", r"\brbnz\b|reserve bank of new zealand"),
    ("China stimulus / PBoC", r"\bpboc\b|people'?s bank of china|china .*stimulus|\byuan\b"),
    ("Risk-off / market stress", r"sell-?off|\bcrash|turmoil|risk-off|bank (run|failure)|default"),
    ("Elections / politics", r"\belection|shutdown|impeach|snap poll|coalition"),
    ("Inflation", r"\binflation\b|\bcpi\b|price pressures?"),
)


# --------------------------------------------------------------------------
# Pure helpers — tested offline in tests/test_probe_news.py
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Item:
    title: str
    link: str
    when: datetime | None       # UTC, or None when the feed's date is unreadable
    summary: str = ""


_TAGS = re.compile(r"<[^>]+>")


def _clean(text: str | None) -> str:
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
    title = _clean(_child_text(node, ("title",)))
    link = ""
    for child in node:
        if _local(child.tag) == "link":
            link = (child.get("href") or child.text or "").strip()
            if link and child.get("rel", "alternate") == "alternate":
                break
    summary = _clean(_child_text(node, ("description", "summary", "content")))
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
        return "json", [Item(_clean(a.get("title")), a.get("url", ""),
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


def extract_feed_links(html: str, base: str) -> list[str]:
    """Absolute links on a page that look like feeds, in page order."""
    out: list[str] = []
    for raw in re.findall(r"""href\s*=\s*["']([^"'#]+)["']""", html, re.I):
        url = urljoin(base, unescape(raw.strip()))
        low = url.lower()
        if not (low.endswith((".xml", ".rss", "/feed", "/feed/")) or "/rss" in low
                or "/feeds/" in low or "format=rss" in low):
            continue
        if url not in out:
            out.append(url)
    return out


def theme_hits(items: list[tuple[str, Item]], now: datetime, hours: int = 48,
               themes: tuple[tuple[str, str], ...] = SAMPLE_THEMES
               ) -> list[tuple[str, list[tuple[str, Item]]]]:
    """For each theme, the dated items of the last `hours` whose title or
    summary matches it, newest first, each story once. Undated items are
    left out: a theme must not be lit by a headline of unknown age."""
    since = now - timedelta(hours=hours)
    out = []
    for name, pattern in themes:
        rx = re.compile(pattern, re.I)
        hits = [(src, it) for src, it in items
                if it.when is not None and it.when >= since
                and rx.search(f"{it.title} {it.summary}")]
        hits.sort(key=lambda h: h[1].when, reverse=True)
        seen: set[str] = set()
        unique = []
        for src, it in hits:            # one story carried by two feeds counts once
            key = re.sub(r"\W+", " ", it.title.lower()).strip()
            if key not in seen:
                seen.add(key)
                unique.append((src, it))
        out.append((name, unique))
    return out


# --------------------------------------------------------------------------
# Fetch and report
# --------------------------------------------------------------------------

def get(url: str) -> tuple[int, bytes, str, float]:
    """(status, body, note, seconds). Never raises."""
    start = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": _UA,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, "
                      "application/json, text/xml;q=0.9, */*;q=0.5"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return resp.status, resp.read(), "", time.monotonic() - start
    except urllib.error.HTTPError as exc:
        return exc.code, b"", f"HTTP {exc.code}", time.monotonic() - start
    except Exception as exc:                                # noqa: BLE001
        return 0, b"", f"{type(exc).__name__}: {exc}"[:120], time.monotonic() - start


def _age(when: datetime | None, now: datetime) -> str:
    if when is None:
        return "undated"
    hours = (now - when).total_seconds() / 3600
    return f"{hours:.0f}h ago" if hours < 72 else f"{hours / 24:.0f}d ago"


@dataclass
class Result:
    feed: Feed
    status: int
    kind: str
    items: list[Item]
    note: str

    def usable(self) -> bool:
        return self.status == 200 and any(i.when for i in self.items)


def _report_feed(f: Feed, now: datetime) -> Result:
    status, body, note, secs = get(f.url)
    kind, items = parse_feed(body) if status == 200 else ("-", [])
    dated = [i for i in items if i.when]
    day = [i for i in dated if now - i.when <= timedelta(hours=24)]
    newest = max((i.when for i in dated), default=None)
    flag = "OK  " if status == 200 and dated else "FAIL" if status != 200 or not items else "WEAK"
    print(f"\n[{flag}] {f.who}  ({f.ccy})")
    print(f"   {f.url}")
    print(f"   status {status} {note}  {secs:.1f}s  format {kind}  "
          f"items {len(items)}  dated {len(dated)}  last 24h {len(day)}  "
          f"newest {_age(newest, now)}")
    for it in sorted(dated, key=lambda i: i.when, reverse=True)[:3]:
        print(f"     · {_age(it.when, now):>8}  {it.title[:95]}")
    if items and not dated:
        print(f"     · (no readable dates) e.g. {items[0].title[:90]}")
    return Result(f, status, kind, items, note)


def report(now: datetime) -> None:
    print("=" * 78)
    print(f"NEWS PROBE — {now:%Y-%m-%d %H:%M} UTC, from this runner")
    print("=" * 78)

    results: list[Result] = []
    for group in ("central bank", "market news"):
        print(f"\n\nSTEP 1-2  {group.upper()} FEEDS")
        print("-" * 78)
        for f in (x for x in FEEDS if x.group == group):
            results.append(_report_feed(f, now))

    print("\n\nSTEP 1-2  GDELT (world news index, keyword search, last 24h)")
    print("-" * 78)
    for label, q in GDELT_QUERIES:
        url = (f"{GDELT}?query={quote(q + ' sourcelang:english')}"
               "&mode=artlist&format=json&maxrecords=50&timespan=24h&sort=datedesc")
        time.sleep(GDELT_PAUSE)
        results.append(_report_feed(Feed("event index", f"GDELT: {label}", "ALL", url), now))

    print("\n\nSTEP 3  Central banks whose feeds failed — what their own pages list")
    print("-" * 78)
    ok_ccys = {r.feed.ccy for r in results if r.feed.group == "central bank" and r.usable()}
    missing = sorted(set(INDEX_PAGES) - ok_ccys)
    for ccy in missing:
        page = INDEX_PAGES[ccy]
        status, body, note, _s = get(page)
        links = extract_feed_links(body.decode("utf-8", errors="replace"), page) \
            if status == 200 else []
        print(f"\n  {ccy}  {page}\n    status {status} {note}, {len(links)} feed links")
        for link in links[:15]:
            print(f"      {link}")
    if not missing:
        print("\n  none needed — every central bank has at least one working feed")

    print("\n\nSTEP 4  Sample rule book over every dated headline (last 48h)")
    print("-" * 78)
    pool = [(r.feed.who, it) for r in results if r.status == 200 for it in r.items]
    lit = 0
    for name, hits in theme_hits(pool, now):
        if hits:
            lit += 1
        print(f"\n  {'LIT ' if hits else '    '} {name:28} {len(hits):>3} headline(s)")
        for src, it in hits[:3]:
            print(f"        {_age(it.when, now):>8}  [{src}] {it.title[:80]}")

    usable = [r for r in results if r.usable()]
    cb = {r.feed.ccy for r in usable if r.feed.group == "central bank"}
    market = [r for r in usable if r.feed.group != "central bank"]
    day = sum(1 for r in usable for i in r.items
              if i.when and now - i.when <= timedelta(hours=24))
    print()
    print("=" * 78)
    print("VERDICT")
    print("=" * 78)
    print(f"Feeds usable (answer + dated items): {len(usable)} of {len(results)}")
    print(f"Central banks covered: {len(cb)} of 7  ({', '.join(sorted(cb)) or 'none'})")
    print(f"Market-news feeds usable: {len(market)}")
    print(f"Dated headlines in the last 24h, all usable feeds: {day}")
    print(f"Sample themes lit in the last 48h: {lit} of {len(SAMPLE_THEMES)}")
    ok = len(cb) >= 6 and len(market) >= 2 and day >= 50
    print("PASS — enough to build the rule book on" if ok else
          "CHECK — read the gaps above before building")


def main() -> int:
    try:
        report(datetime.now(UTC))
    except Exception as exc:                                # noqa: BLE001
        print(f"PROBE CRASHED: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
