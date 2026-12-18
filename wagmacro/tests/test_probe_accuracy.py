"""The accuracy probe's helpers, offline."""

from __future__ import annotations

import io
import unittest
import zipfile
from datetime import date

from wagmacro.probe import accuracy as A


def make_xlsx(rows: list[list[str]]) -> bytes:
    """A minimal real .xlsx: shared strings for text, numbers inline."""
    strings: list[str] = []
    sheet_rows = []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, val in enumerate(row):
            ref = chr(65 + c) + str(r)
            try:
                float(val)
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            except ValueError:
                strings.append(val)
                cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        sheet_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml",
                   f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   f'<worksheet {ns}><sheetData>{"".join(sheet_rows)}</sheetData></worksheet>')
    return buf.getvalue()


class Excel(unittest.TestCase):

    ROWS = [["Wholesale interest rates", "", ""],
            ["Date", "Govt bond yields: 1 year", "Govt bond yields: 2 year"],
            ["46006", "3.05", "3.12"],          # 2025-12-15
            ["46007", "3.04", "3.10"],
            ["note", "x", "y"]]

    def test_reads_rows_and_finds_the_2y_column(self):
        rows = A.xlsx_rows(make_xlsx(self.ROWS))
        self.assertEqual(rows[1][2], "Govt bond yields: 2 year")
        col = A.find_2y_column(rows)
        self.assertEqual(col[0], 2)
        s = A.series(rows, col[0])
        self.assertEqual(s, [(date(2025, 12, 15), 3.12), (date(2025, 12, 16), 3.10)])

    def test_no_2y_column(self):
        rows = A.xlsx_rows(make_xlsx([["Date", "Bank bill 90 day"], ["46006", "2.9"]]))
        self.assertIsNone(A.find_2y_column(rows))

    def test_excel_date(self):
        self.assertEqual(A.excel_date("46006"), date(2025, 12, 15))
        self.assertEqual(A.excel_date("2026-12-17"), date(2026, 12, 17))
        self.assertEqual(A.excel_date("17/12/2026"), date(2026, 12, 17))
        self.assertIsNone(A.excel_date("Date"))
        self.assertIsNone(A.excel_date("3.12"))           # a yield, not a date


class Cftc(unittest.TestCase):

    def test_weeks_from_a_yearly_file(self):
        head = ",".join(f"h{i}" for i in range(20))
        row = lambda d, code, oi, lng, sht: ",".join(   # noqa: E731
            ['"X"', "251216", d, code, "", "", "", str(oi), "0", "0", "0", "0", "0", "0",
             str(lng), str(sht), "0", "0", "0", "0"])
        text = "\n".join([head,
                          row("2025-12-09", "112741", 200000, 30000, 50000),
                          row("2025-12-02", "112741", 200000, 40000, 50000),
                          row("2025-12-09", "999999", 1, 1, 1)])
        got = A.cftc_weeks(text, {"NZD": "112741", "AUD": "232741"})
        self.assertEqual(list(got), ["NZD"])
        self.assertEqual(got["NZD"], [(date(2025, 12, 2), -0.05), (date(2025, 12, 9), -0.1)])


def tff_row(d: str, code: str, oi: int, lng: int, sht: int) -> str:
    return ",".join(['"X"', "251216", d, code, "", "", "", str(oi),
                     "0", "0", "0", "0", "0", "0", str(lng), str(sht),
                     "0", "0", "0", "0"])


class Round2(unittest.TestCase):

    TEXT = "\n".join([
        ",".join(f"h{i}" for i in range(20)),
        tff_row("2026-12-01", "099741", 1000, 300, 100),   # EUR +20%
        tff_row("2026-12-01", "097741", 3000, 100, 700),   # JPY -20%, 3x the OI
        tff_row("2026-12-01", "112741", 1000, 100, 200),   # NZD -10%
        tff_row("2026-12-08", "099741", 1000, 400, 100),   # EUR +30%
        tff_row("2026-12-08", "097741", 1000, 100, 100),
        tff_row("2026-12-08", "112741", 1000, 100, 100),
        tff_row("2026-12-08", "999999", 1000, 999, 0),     # not a board contract
    ])

    def test_readings_are_the_boards_own_objects(self):
        from wagmacro.core.types import Currency
        from wagmacro.ingest.cot import CotReading
        got = A.cftc_readings(self.TEXT)
        self.assertEqual(set(got), {Currency.EUR, Currency.JPY, Currency.NZD})
        r = got[Currency.EUR][date(2026, 12, 8)]
        self.assertIsInstance(r, CotReading)
        self.assertAlmostEqual(r.net_share_of_oi, 0.30)

    def test_usd_is_derived_week_by_week_with_the_live_function(self):
        from wagmacro.core.types import Currency
        from wagmacro.ingest.cot import derive_usd
        readings = A.cftc_readings(self.TEXT)
        shares = A.share_series(readings)
        for d in (date(2026, 12, 1), date(2026, 12, 8)):
            week = {c: w[d] for c, w in readings.items()}
            self.assertAlmostEqual(shares[Currency.USD][d], derive_usd(week))
        # week 1: nets +200 -600 -100 over 5000 OI:
        # -(200 - 600 - 100) / 5000 = +0.10, OI-weighted (an unweighted
        # mean of the shares would give -(0.2 - 0.2 - 0.1) / 3 = +0.033)
        self.assertAlmostEqual(shares[Currency.USD][date(2026, 12, 1)], 0.10)

    def test_history_excludes_the_current_week_and_old_weeks(self):
        pts = {date(2026, 12, 8) - __import__("datetime").timedelta(weeks=k): float(k)
               for k in range(0, 60)}
        hist = A.history_before(pts, date(2026, 12, 8), 52)
        self.assertNotIn(0.0, hist)              # the current week
        self.assertEqual(len(hist), 52)          # weeks 1..52
        self.assertEqual(max(hist), 52.0)
        self.assertNotIn(53.0, hist)

    def test_history_counts_reports_not_days(self):
        # Last year's reports fell on Mondays, this year's on Tuesdays:
        # a 364-day window holds only 51 of them, and at 51 the scorer
        # would drop back to level bands. Counted in reports it is 52.
        from datetime import timedelta
        pts = {date(2025, 12, 29) - timedelta(weeks=k): 1.0 for k in range(60)}
        for k in range(49):
            pts[date(2026, 1, 6) + timedelta(weeks=k)] = 1.0
        current = date(2026, 12, 15)
        pts[current] = 2.0
        hist = A.history_before(pts, current, 52)
        self.assertEqual(len(hist), 52)
        self.assertNotIn(2.0, hist)


if __name__ == "__main__":
    unittest.main()
