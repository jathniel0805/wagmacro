"""Probe: news and calendar for the three watch-only currencies.

A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

Part 4 gives CHF, CNH and SGD an outlook like the seven scored
currencies. That needs, for each, news the rule book can read and the
releases on the calendar. Before any rules are written, this asks from
GitHub's own runners:

  1. CENTRAL BANKS  Do the SNB, MAS and PBoC publish a feed GitHub can
                    read? Fixed guesses first, then the feed links each
                    bank lists on its own pages (the addresses are not
                    documented anywhere we could verify).
  2. REGIONAL NEWS  A few regional business feeds as a second route.
  3. ALREADY HERE   How often the 18 feeds the board already reads
                    mention each currency in the last 48 hours — maybe
                    enough on its own.
  4. CALENDAR       How many CHF and China (CNY) releases ForexFactory
                    lists this week and next, and at what impact.
                    Singapore is not on that calendar at all.

Run:  python -m wagmacro.probe.outlook
It always exits 0: a failed probe is a finding, not a broken build.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..ingest import news
from .news import extract_feed_links

UTC = timezone.utc

#: (who, currency, url). Guesses — the probe reports which ones answer.
CANDIDATES: tuple[tuple[str, str, str], ...] = (
    ("SNB", "CHF", "https://www.snb.ch/public/en/rss/news"),
    ("SNB", "CHF", "https://www.snb.ch/public/en/rss/pressrel"),
    ("SNB", "CHF", "https://www.snb.ch/public/en/rss/speeches"),
    ("SNB", "CHF", "https://www.snb.ch/en/rss/news"),
    ("MAS", "SGD", "https://www.mas.gov.sg/rss/news"),
    ("MAS", "SGD", "https://www.mas.gov.sg/news/rss"),
    ("MAS", "SGD", "https://www.mas.gov.sg/rss/media-releases"),
    ("MAS", "SGD", "https://www.mas.gov.sg/rss/speeches"),
    ("PBoC", "CNH", "http://www.pbc.gov.cn/en/rss.xml"),
    ("PBoC", "CNH", "http://www.pbc.gov.cn/rss/index.xml"),
    ("SCMP China economy", "CNH", "https://www.scmp.com/rss/92/feed"),
    ("SCMP China", "CNH", "https://www.scmp.com/rss/4/feed"),
    ("Straits Times business", "SGD", "https://www.straitstimes.com/news/business/rss.xml"),
    ("Business Times SG", "SGD", "https://www.businesstimes.com.sg/rss/top-stories"),
    ("Swissinfo business", "CHF", "https://www.swissinfo.ch/eng/business/rss"),
)

#: Pages that may list a bank's own feeds. Links found there are tried.
INDEX_PAGES: tuple[tuple[str, str, str], ...] = (
    ("SNB", "CHF", "https://www.snb.ch/en/services-events/digital-services/rss"),
    ("SNB", "CHF", "https://www.snb.ch/en/"),
    ("MAS", "SGD", "https://www.mas.gov.sg/rss-feeds"),
    ("MAS", "SGD", "https://www.mas.gov.sg/news"),
    ("PBoC", "CNH", "http://www.pbc.gov.cn/en/3688006/index.html"),
    ("PBoC", "CNH", "http://www.pbc.gov.cn/en/"),
)
MAX_DISCOVERED = 6

#: Headline patterns for "is this about the currency?" in the feeds the
#: board already reads. Deliberately broad: this counts coverage, it
#: does not light a theme.
MENTIONS = {
    "CHF": re.compile(r"\bSNB\b|Swiss National Bank|Swiss franc|\bCHF\b|"
                      r"\bSwiss\b|Switzerland|Schlegel", re.I),
    "CNH": re.compile(r"\bPBO?C\b|People'?s Bank of China|\byuan\b|renminbi|"
                      r"\bCN[HY]\b|\bChina\b|\bChinese\b|Beijing", re.I),
    "SGD": re.compile(r"Monetary Authority of Singapore|\bMAS\b|"
                      r"Singapore dollar|\bSGD\b|Singapore", re.I),
}

CALENDAR = {
    "this week": "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "next week": "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
}
CAL_COUNTRY = {"CHF": "CHF", "CNH": "CNY", "SGD": "SGD"}


# --------------------------------------------------------------------------
# Pure helpers — tested offline in tests/test_probe_outlook.py
# --------------------------------------------------------------------------

def mentions(titles: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {c: [] for c in MENTIONS}
    for t in titles:
        for c, rx in MENTIONS.items():
            if rx.search(t):
                out[c].append(t)
    return out


@dataclass(frozen=True)
class CalCount:
    high: int
    medium: int
    low: int
    titles: tuple[str, ...]       # high and medium only


def calendar_counts(body: str) -> dict[str, CalCount]:
    try:
        rows = json.loads(body)
    except ValueError:
        return {}
    if not isinstance(rows, list):
        return {}
    out = {}
    for ccy, country in CAL_COUNTRY.items():
        mine = [r for r in rows if isinstance(r, dict)
                and str(r.get("country", "")).upper() == country]
        imp = [str(r.get("impact", "")).lower() for r in mine]
        out[ccy] = CalCount(
            imp.count("high"), imp.count("medium"), imp.count("low"),
            tuple(f"{r.get('impact', '')[:1].upper()} {r.get('title', '')}"
                  for r in mine
                  if str(r.get("impact", "")).lower() in ("high", "medium")))
    return out


def verdict(feeds_ok: int, recent_mentions: int, cal_events: int | None) -> str:
    """NEWS + CALENDAR readiness for one currency."""
    news_ok = feeds_ok > 0 or recent_mentions >= 5
    if news_ok and (cal_events or cal_events is None):
        return "READY"
    if news_ok:
        return "NEWS ONLY"
    return "THIN"


# --------------------------------------------------------------------------
# Fetch and report
# --------------------------------------------------------------------------

def _age(when: datetime | None, now: datetime) -> str:
    if when is None:
        return "no dates"
    h = (now - when).total_seconds() / 3600
    return f"{h:.0f}h old" if h < 72 else f"{h / 24:.0f}d old"


def _try_feed(who: str, ccy: str, url: str, now: datetime) -> bool:
    status, body = news._get(url)
    kind, items = news.parse_feed(body) if status == 200 else ("-", [])
    dated = [i.when for i in items if i.when]
    newest = max(dated) if dated else None
    ok = status == 200 and bool(items)
    print(f"   {'OK  ' if ok else 'FAIL'} {who:22s} {ccy}  status {status:3d}  "
          f"{kind:6s} {len(items):3d} items  {_age(newest, now) if items else ''}")
    print(f"        {url}")
    for i in items[:2]:
        print(f"        · {i.title[:90]}")
    time.sleep(0.5)
    return ok


def report(now: datetime) -> None:
    print("=" * 78)
    print(f"OUTLOOK PROBE — {now:%Y-%m-%d %H:%M} UTC  (from this runner)")
    print("=" * 78)

    working: dict[str, int] = {c: 0 for c in MENTIONS}

    print("\n1-2. CENTRAL BANK AND REGIONAL FEEDS — fixed guesses")
    for who, ccy, url in CANDIDATES:
        if _try_feed(who, ccy, url, now):
            working[ccy] += 1

    print("\n1b. FEED LINKS LISTED ON THE BANKS' OWN PAGES")
    tried: set[str] = {u for _, _, u in CANDIDATES}
    for who, ccy, page in INDEX_PAGES:
        status, body = news._get(page)
        links = extract_feed_links(body.decode("utf-8", "replace"), page) \
            if status == 200 else []
        print(f"   {who} page status {status}: {len(links)} feed-like links  {page}")
        for link in [x for x in links if x not in tried][:MAX_DISCOVERED]:
            tried.add(link)
            if _try_feed(f"{who} (found)", ccy, link, now):
                working[ccy] += 1

    print("\n3. MENTIONS IN THE 18 FEEDS THE BOARD ALREADY READS (last 48h)")
    items, stamp = news.fetch(now)
    since = now - timedelta(hours=48)
    recent = [i.title for i in items if i.when and i.when >= since]
    found = mentions(recent)
    print(f"   {len(recent)} headlines in the last 48h ({stamp.detail})")
    for ccy, titles in found.items():
        print(f"   {ccy}: {len(titles)} mentions")
        for t in titles[:4]:
            print(f"        · {t[:90]}")

    print("\n4. FOREXFACTORY CALENDAR")
    cal_total: dict[str, int | None] = {c: None for c in MENTIONS}
    for label, url in CALENDAR.items():
        status, body = news._get(url)
        counts = calendar_counts(body.decode("utf-8", "replace")) if status == 200 else {}
        print(f"   {label}: status {status}")
        for ccy, c in counts.items():
            print(f"     {ccy} ({CAL_COUNTRY[ccy]}): high {c.high}, medium {c.medium}, "
                  f"low {c.low}")
            for t in c.titles[:6]:
                print(f"        · {t}")
            if label == "this week":
                cal_total[ccy] = c.high + c.medium
        time.sleep(1)

    print("\n" + "=" * 78)
    print("SUMMARY")
    for ccy in MENTIONS:
        v = verdict(working[ccy], len(found[ccy]), cal_total[ccy])
        print(f"   {ccy}: {v:9s}  feeds working {working[ccy]}, mentions 48h "
              f"{len(found[ccy])}, calendar high+medium this week "
              f"{'?' if cal_total[ccy] is None else cal_total[ccy]}")
    print("=" * 78)


def main() -> int:
    try:
        report(datetime.now(UTC))
    except Exception as exc:                                # noqa: BLE001
        print(f"PROBE CRASHED: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
