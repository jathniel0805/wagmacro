"""Offline tests for the Treasury probe's helpers.

The probe decides which links to follow and reads each file with the
board's own parsers. If link-picking or reading were wrong, the probe
would report "Treasury broken" for our bug — so both are tested here.
"""

from __future__ import annotations

import unittest
from datetime import date

from wagmacro.probe.treasury import (candidates, extract_links, is_nominal_par,
                                     read_series)

BASE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
      xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">
 <entry><content type="application/xml"><m:properties>
  <d:NEW_DATE m:type="Edm.DateTime">2026-11-27T00:00:00</d:NEW_DATE>
  <d:BC_2YEAR m:type="Edm.Double">3.51</d:BC_2YEAR>
 </m:properties></content></entry>
 <entry><content type="application/xml"><m:properties>
  <d:NEW_DATE m:type="Edm.DateTime">2026-11-30T00:00:00</d:NEW_DATE>
  <d:BC_2YEAR m:type="Edm.Double">3.49</d:BC_2YEAR>
 </m:properties></content></entry>
</feed>"""


class Links(unittest.TestCase):

    def test_extract_absolute_unique_xml_only(self):
        html = """
          <a href="daily-treasury-rate-archives/par-yield-curve-rates-2026.xml">2026</a>
          <a href='/resource-center/data-chart-center/interest-rates/current-month/x/xml/current-month.xml'>m</a>
          <a href="daily-treasury-rate-archives/par-yield-curve-rates-2026.xml">dup</a>
          <a href="/about">not xml</a>
          <a href="pages/xml?data=daily_treasury_yield_curve&amp;field_tdr_date_value=all">old</a>
        """
        got = extract_links(html, BASE)
        self.assertEqual(got, [
            BASE + "daily-treasury-rate-archives/par-yield-curve-rates-2026.xml",
            "https://home.treasury.gov/resource-center/data-chart-center/"
            "interest-rates/current-month/x/xml/current-month.xml",
            BASE + "pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value=all",
        ])

    def test_nominal_par_filter(self):
        self.assertTrue(is_nominal_par(BASE + "a/par-yield-curve-rates-2026.xml"))
        self.assertTrue(is_nominal_par(BASE + "a/par-yield-curve-rates-2020-2023.xml"))
        self.assertTrue(is_nominal_par(BASE + "pages/xml?data=daily_treasury_yield_curve"))
        self.assertFalse(is_nominal_par(BASE + "a/par-real-yield-curve-rates-2026.xml"))
        self.assertFalse(is_nominal_par(BASE + "a/par-yield-curve-rates-2010-2019.xml"))
        self.assertFalse(is_nominal_par(BASE + "a/daily-treasury-bill-rates-2026.xml"))


class Reading(unittest.TestCase):

    def test_atom_read_by_board_parser(self):
        self.assertEqual(read_series(ATOM), ("xml", 2, date(2026, 11, 30), 3.49))

    def test_csv_read_by_board_parser(self):
        body = b'\xef\xbb\xbfDate,"1 Mo","2 Yr"\n11/30/2026,4.1,3.49\n11/27/2026,4.1,3.51\n'
        self.assertEqual(read_series(body), ("csv", 2, date(2026, 11, 30), 3.49))

    def test_html_page_is_not_data(self):
        self.assertEqual(read_series(b"<!DOCTYPE html><html>404</html>")[:2],
                         ("html page", 0))

    def test_candidates_cover_old_and_new(self):
        urls = [u for _l, u, _a in candidates(date(2026, 12, 2))]
        self.assertTrue(any("par-yield-curve-rates-2026.xml" in u for u in urls))
        self.assertTrue(any("par-yield-curve-rates-2025.xml" in u for u in urls))
        self.assertTrue(any("field_tdr_date_value=2026" in u for u in urls))
        self.assertTrue(any("current-month.xml" in u for u in urls))
        self.assertEqual(len(urls), len(set(urls)) + 1)   # old xml asked twice (two identities)


if __name__ == "__main__":
    unittest.main()
