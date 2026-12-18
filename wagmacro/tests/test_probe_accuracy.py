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


if __name__ == "__main__":
    unittest.main()
