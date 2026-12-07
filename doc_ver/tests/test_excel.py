from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from folio import excel


def saved(book):
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


class ExcelEngineTests(TestCase):
    def setUp(self):
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.title = "Budget"
        self.sheet.append(["Item", "Amount"])
        self.sheet.append(["Rent", 1000])
        self.sheet.append(["Food", 200])
        self.before = saved(self.book)

    def read(self, data):
        return load_workbook(BytesIO(data))

    def test_cell_diff_and_selective_stage(self):
        self.sheet["B2"] = 1500
        self.sheet["B3"] = 250
        after = saved(self.book)
        rows = excel.compare(self.before, after)
        self.assertEqual([r[2] for r in rows], ["Budget!B2", "Budget!B3"])
        staged = excel.select(self.before, after, rows[:1])
        result = self.read(staged)
        self.assertEqual(result.active["B2"].value, 1500)
        self.assertEqual(result.active["B3"].value, 200)
        reverse = excel.compare(after, self.before)
        restored = self.read(excel.select(after, self.before, reverse[:1]))
        self.assertEqual(restored.active["B2"].value, 1000)
        self.assertEqual(restored.active["B3"].value, 250)

    def test_insert_delete_rows_avoid_cascade(self):
        self.sheet.insert_rows(2)
        self.sheet["A2"] = "New"
        self.sheet["B2"] = 50
        rows = excel.compare(self.before, saved(self.book))
        self.assertEqual(rows, [["Added", "Row", "Budget!2", "", "2"]])
        reverse = excel.compare(saved(self.book), self.before)
        self.assertEqual(reverse, [["Deleted", "Row", "Budget!2", "2", ""]])

    def test_insert_delete_columns_avoid_cascade(self):
        self.sheet.insert_cols(2)
        self.sheet["B1"] = "Note"
        rows = excel.compare(self.before, saved(self.book))
        self.assertEqual(rows, [["Added", "Column", "Budget!B", "", "B"]])
        self.assertEqual(excel.compare(saved(self.book), self.before), [["Deleted", "Column", "Budget!B", "B", ""]])

    def test_sheet_rename_order_and_merge(self):
        self.book.create_sheet("Totals")
        old = saved(self.book)
        self.sheet.title = "Costs"
        self.book.move_sheet("Costs", 1)
        rows = excel.compare(old, saved(self.book))
        self.assertEqual({r[1] for r in rows}, {"Worksheet name", "Worksheet order"})
        self.sheet.merge_cells("D1:F2")
        self.assertIn("Merged cells", {r[1] for r in excel.compare(old, saved(self.book))})

    def test_formatting_can_be_staged_without_other_value(self):
        self.sheet["B2"].font = Font(name="Arial", bold=True, color="FF0000")
        self.sheet["B2"].fill = PatternFill("solid", fgColor="00FF00")
        self.sheet["B2"].number_format = '"USD "#,##0.000'
        self.sheet["B3"] = 400
        after = saved(self.book)
        rows = [r for r in excel.compare(self.before, after) if r[1] == "Cell formatting"]
        result = self.read(excel.select(self.before, after, rows))
        self.assertTrue(result.active["B2"].font.bold)
        self.assertEqual(result.active["B2"].fill.fgColor.rgb, "0000FF00")
        self.assertEqual(result.active["B2"].number_format, '"USD "#,##0.000')
        self.assertEqual(result.active["B3"].value, 200)

    def test_preview_layout_formula_and_sparse_far_cell(self):
        self.sheet.row_dimensions[2].height = 33
        self.sheet.column_dimensions["B"].width = 22
        self.sheet.merge_cells("D1:F2")
        self.sheet["G1"] = "=SUM(B2:B3)"
        self.sheet["XFD10000"] = "Far"
        preview = excel.preview(saved(self.book))["sheets"][0]
        self.assertEqual(preview["heights"]["2"], 44)
        self.assertEqual(preview["widths"]["2"], 159)
        self.assertEqual(preview["cells"]["G1"]["formula"], "=SUM(B2:B3)")
        self.assertIn("D1:F2", preview["merges"])
        self.assertLess(len(preview["cells"]), 20)

    def test_merge_independent_cells_and_conflict(self):
        self.sheet["B2"] = 1200
        current = saved(self.book)
        self.sheet["B2"] = 1000
        self.sheet["B3"] = 240
        incoming = saved(self.book)
        result = self.read(excel.merge(self.before, current, incoming))
        self.assertEqual((result.active["B2"].value, result.active["B3"].value), (1200, 240))
        self.sheet["B2"] = 1300
        incoming = saved(self.book)
        self.assertIsNone(excel.merge(self.before, current, incoming))
        result = self.read(excel.merge(self.before, current, incoming, lambda *args: "1400"))
        self.assertEqual((result.active["B2"].value, result.active["B3"].value), (1400, 240))

    def test_unknown_parts_are_preserved_and_changed_parts_reported(self):
        def with_part(data, value):
            out = BytesIO()
            with ZipFile(BytesIO(data)) as src, ZipFile(out, "w") as dest:
                for item in src.infolist():
                    dest.writestr(item, src.read(item))
                dest.writestr("customXml/data.xml", value)
            return out.getvalue()
        before = with_part(self.before, b"<metadata/>")
        self.sheet["B2"] = 1200
        self.sheet["B3"] = 240
        after = with_part(saved(self.book), b"<metadata/>")
        staged = excel.select(before, after, excel.compare(before, after)[:1])
        self.assertEqual(excel.package(staged)["customXml/data.xml"], b"<metadata/>")
        changed = with_part(saved(self.book), b"<changed/>")
        self.assertIn("Package part", {r[1] for r in excel.compare(before, changed)})

    def test_structural_partial_changes_rejected_and_full_bytes_preserved(self):
        self.sheet.insert_rows(2)
        self.sheet["A2"] = "New"
        self.book.create_sheet("New sheet")
        after = saved(self.book)
        rows = excel.compare(self.before, after)
        with self.assertRaisesRegex(ValueError, "Structural"):
            excel.select(self.before, after, rows[:1])
        self.assertEqual(excel.select(self.before, after, rows), after)

    def test_stale_selection_rejected(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            excel.select(self.before, self.before, [("Modified", "Cell", "Budget!B2", "1000", "2")])

    def test_formula_input_dependency(self):
        self.sheet["C2"] = "=B2*2"
        self.sheet["B2"] = 1700
        self.sheet["B3"] = 400
        after = saved(self.book)
        formulas = [r for r in excel.compare(self.before, after) if r[2] == "Budget!C2"]
        with self.assertRaisesRegex(ValueError, "formula inputs"):
            excel.select(self.before, after, formulas)

    def test_style_only_blank_cell(self):
        self.sheet["F5"].font = Font(bold=True)
        self.assertTrue(any(r[1] == "Cell formatting" and r[2] == "Budget!F5" for r in excel.compare(self.before, saved(self.book))))

    def test_shifted_formula_is_part_of_row_insertion(self):
        self.sheet["C2"] = "=B2*2"
        self.sheet["C3"] = "=B3*2"
        before = saved(self.book)
        self.sheet.insert_rows(2)
        self.sheet["A2"] = "New"
        self.sheet["C3"] = "=B3*2"
        self.sheet["C4"] = "=B4*2"
        self.assertEqual(excel.compare(before, saved(self.book)), [["Added", "Row", "Budget!2", "", "2"]])
