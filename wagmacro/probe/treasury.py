"""Probe: where does the US Treasury publish the 2-year yield now?

A TEST DRIVE. NOTHING HERE TOUCHES THE BOARD.

On 2 Dec 2026 both addresses the USD adapter uses (wagmacro/ingest/
yields/treasury.py) answered 404 from GitHub's runners, twice in a row,
after working every day before. Another project reported the same thing
from 1 Dec 2026: Treasury replaced its query-style XML feed with static
files — one archive file per year, plus a file for the month in
progress (pyeconomics issue #446). Same OData Atom format inside, by
that report.

That report is second-hand and gives the current-month address only as
a pattern with an unknown part. So before the adapter is changed, this
asks Treasury itself, from GitHub's own servers:

  1. OLD      Are the two addresses we use really gone (404 for every
              client), or is Treasury refusing GitHub only?
  2. NEW      Do the new static files answer, and does our existing
              parser read the 2-year out of them?
  3. FRESH    How recent is the newest day in each? The year file may
              stop at the end of last month; then the current-month
              file is needed as well.
  4. FIND     Which XML links do Treasury's own pages list today? This
              discovers the current-month address instead of guessing.

Run:  python -m wagmacro.probe.treasury
It always exits 0: a failed probe is a finding, not a broken build.
"""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin

from ..ingest.yields import treasury

SITE = "https://home.treasury.gov"
RATES = SITE + "/resource-center/data-chart-center/interest-rates/"

_OUR_UA = "Mozilla/5.0 (compatible; wagmacro/1.1; research)"
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
_TIMEOUT = 30

#: Treasury pages that list the feed links. Searched for XML addresses.
INDEX_PAGES = (
    SITE + "/treasury-daily-interest-rate-xml-feed",
    SITE + "/developer-notice-xml-changes",
    RATES + "TextView?type=daily_treasury_yield_curve"
            "&field_tdr_date_value_month={ym}",
    RATES,
)

#: Guesses for the current-month file, in case no page lists it.
#: Only the part between current-month/ and /xml is unknown.
MONTH_SLUGS = (
    "daily-treasury-par-yield-curve-rates",
    "par-yield-curve-rates",
    "daily_treasury_yield_curve",
    "daily-treasury-yield-curve-rates",
)

#: A discovered link is followed only when it looks like the NOMINAL par
#: curve — not real yields, bills, long-term rates or the 1990s archive.
_WANT = re.compile(r"(par[-_]yield|yield[-_]curve|yield\.xml)", re.I)
_SKIP = re.compile(r"(real|bill|long[-_]term|199\d|200\d|201\d)", re.I)
_HREF = re.compile(r"""href\s*=\s*["']([^"'#]+)["']""", re.I)

MAX_FOLLOWED = 12


# --------------------------------------------------------------------------
# Pure helpers — tested offline in tests/test_probe_treasury.py
# --------------------------------------------------------------------------

def extract_links(html: str, base: str) -> list[str]:
    """Absolute XML-ish links on a page, in page order, no repeats."""
    out: list[str] = []
    for raw in _HREF.findall(html):
        url = urljoin(base, raw.strip().replace("&amp;", "&"))
        low = url.lower()
        if ".xml" not in low and "/xml" not in low and "pages/xml" not in low:
            continue
        if url not in out:
            out.append(url)
    return out


def is_nominal_par(url: str) -> bool:
    return bool(_WANT.search(url)) and not _SKIP.search(url)


def candidates(today: date) -> list[tuple[str, str, str]]:
    """(label, url, user agent) for every fixed address to try."""
    y = today.year
    out = [
        ("OLD xml (what the board uses)", treasury._XML.format(year=y), _OUR_UA),
        ("OLD xml, browser identity", treasury._XML.format(year=y), _BROWSER_UA),
        ("OLD csv (the board's fallback)", treasury._CSV.format(year=y), _OUR_UA),
        ("NEW year file", RATES + f"daily-treasury-rate-archives/"
                                  f"par-yield-curve-rates-{y}.xml", _OUR_UA),
        ("NEW last year's file", RATES + f"daily-treasury-rate-archives/"
                                         f"par-yield-curve-rates-{y - 1}.xml", _OUR_UA),
        ("Daily file (developer notice)",
         SITE + "/sites/default/files/interest-rates/yield.xml", _OUR_UA),
    ]
    for slug in MONTH_SLUGS:
        out.append((f"NEW month guess: {slug}",
                    RATES + f"current-month/{slug}/xml/current-month.xml", _OUR_UA))
    return out


@dataclass
class Fetched:
    url: str
    status: int
    seconds: float
    body: bytes
    note: str = ""


def read_series(body: bytes) -> tuple[str, int, date | None, float | None]:
    """(format, observations, newest day, its 2-year value) using the
    board's own parsers — the point is whether THEY can read the file."""
    text = body.decode("utf-8-sig", errors="replace")
    head = text.lstrip()[:200].lower()
    if head.startswith("<"):
        if "<html" in head or "<!doctype html" in head:
            return "html page", 0, None, None
        series = treasury.parse_xml(text)
        kind = "xml"
    else:
        series = treasury.parse_csv(text)
        kind = "csv"
    if not series:
        return kind, 0, None, None
    return kind, len(series), series[-1][0], series[-1][1]


# --------------------------------------------------------------------------
# Fetch and report
# --------------------------------------------------------------------------

def get(url: str, ua: str = _OUR_UA) -> Fetched:
    """Never raises; every failure comes back as a status and a note."""
    start = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": ua,
                                                   "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return Fetched(resp.geturl(), resp.status,
                           time.monotonic() - start, resp.read(),
                           resp.headers.get("Content-Type", ""))
    except urllib.error.HTTPError as exc:
        return Fetched(url, exc.code, time.monotonic() - start, b"",
                       f"HTTP error {exc.code}")
    except Exception as exc:                                # noqa: BLE001
        return Fetched(url, 0, time.monotonic() - start, b"",
                       f"{type(exc).__name__}: {exc}")


def _line(char: str = "-") -> None:
    print(char * 78)


def _show(label: str, f: Fetched, asked: str) -> tuple[date | None, float | None]:
    print(f"\n[{label}]")
    print(f"  asked : {asked}")
    if f.url != asked:
        print(f"  landed: {f.url}")
    print(f"  status: {f.status}   {f.seconds:.1f}s   {len(f.body):,} bytes   {f.note}")
    if f.status != 200 or not f.body:
        return None, None
    kind, n, newest, value = read_series(f.body)
    if n:
        print(f"  READ  : {kind}, {n} days, newest {newest}, 2-year {value}")
    else:
        print(f"  READ  : {kind}, our parser found NO 2-year values")
        if kind == "xml":
            print(f"          fields seen: {', '.join(treasury.last_seen_fields[:20]) or 'none'}")
        start = f.body[:160].decode("utf-8", errors="replace").replace("\n", " ")
        print(f"          starts: {start}")
    return newest, value


def report(today: date) -> None:
    _line("=")
    print(f"TREASURY PROBE — {today}  (from this runner)")
    _line("=")

    working: list[tuple[str, str, date, float]] = []

    print("\nSTEP 1-3  Fixed addresses")
    _line()
    for label, url, ua in candidates(today):
        f = get(url, ua)
        newest, value = _show(label, f, url)
        if newest is not None:
            working.append((label, f.url, newest, value))

    print("\n\nSTEP 4  Links Treasury's own pages list today")
    _line()
    found: list[str] = []
    ym = f"{today:%Y%m}"
    for page in INDEX_PAGES:
        page = page.format(ym=ym)
        f = get(page, _BROWSER_UA)
        links = extract_links(f.body.decode("utf-8", errors="replace"), f.url) \
            if f.status == 200 else []
        print(f"\n  {page}\n    status {f.status}, {len(links)} xml links")
        for link in links[:25]:
            mark = "*" if is_nominal_par(link) else " "
            print(f"    {mark} {link}")
            if mark == "*" and link not in found:
                found.append(link)

    already = {url for _l, url, _ua in candidates(today)}
    to_follow = [u for u in found if u not in already][:MAX_FOLLOWED]
    print(f"\n  Following {len(to_follow)} par-curve link(s) marked *")
    for url in to_follow:
        f = get(url)
        newest, value = _show("discovered", f, url)
        if newest is not None:
            working.append(("discovered", f.url, newest, value))

    print()
    _line("=")
    print("VERDICT")
    _line("=")
    if not working:
        print("FAIL — no address returned a 2-year our parser can read.")
        print("Next: send the log; the page links above show where to look.")
        return
    working.sort(key=lambda w: w[2], reverse=True)
    best = working[0][2]
    print(f"PASS — {len(working)} address(es) readable. Newest day anywhere: {best}")
    for label, url, newest, value in working:
        flag = "  <- newest" if newest == best else ""
        print(f"  {newest}  2y {value:<6}  {label}{flag}\n              {url}")
    lag = (today - best).days
    print(f"\nNewest day is {lag} calendar day(s) behind this run "
          f"(1-3 is normal: Treasury posts after the US close; weekends add 2).")


def main() -> int:
    try:
        report(date.today())
    except Exception as exc:                                # noqa: BLE001
        print(f"PROBE CRASHED: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
