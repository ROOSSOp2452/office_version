import os
import unittest
from io import BytesIO
from zipfile import ZipFile
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from folio.office_diff import compare_file
from folio.comparison import pairs


def saved(document):
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


class FormatComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        # Keep one application alive across renderer tests. Repeated Qt
        # application destruction/recreation can hang on Windows shutdown.
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_slide_reorder_preserves_elements(self):
        deck = Presentation()
        for text in ("One", "Two", "Three"):
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = text
        before = saved(deck)
        ids = deck.slides._sldIdLst
        ids.insert(0, ids[-1])
        changes = compare_file("slides.pptx", before, saved(deck))
        self.assertEqual(len([r for r in changes if r[0] == "Moved"]), 1)
        self.assertFalse([r for r in changes if r[1] in ("Text", "Shape", "Slide")])

    def test_added_slide_does_not_modify_following_slides(self):
        deck = Presentation()
        for text in ("One", "Two"):
            deck.slides.add_slide(deck.slide_layouts[1]).shapes.title.text = text
        before = saved(deck)
        deck.slides.add_slide(deck.slide_layouts[1]).shapes.title.text = "Inserted"
        ids = deck.slides._sldIdLst
        ids.insert(0, ids[-1])
        rows = compare_file("slides.pptx", before, saved(deck))
        self.assertEqual([r[0] for r in rows if r[1] == "Slide"], ["Added"])
        self.assertFalse([r for r in rows if r[0] == "Moved"])
        self.assertTrue(all(r[2].startswith("Slide 1") for r in rows if r[1] == "Text"))

    def test_notes_and_rotation(self):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        before = saved(deck)
        slide.shapes.title.rotation = 12
        slide.notes_slide.notes_text_frame.text = "Presenter note"
        rows = compare_file("slides.pptx", before, saved(deck))
        self.assertTrue(any(r[1] == "Rotation" for r in rows))
        self.assertTrue(any(r[1] == "Speaker notes" and "Presenter note" in r[4] for r in rows))

    def test_reorder_with_regenerated_slide_ids(self):
        from folio.powerpoint import match, parse
        deck = Presentation()
        for text in ("One", "Two", "Three"):
            deck.slides.add_slide(deck.slide_layouts[1]).shapes.title.text = text
        old = parse(saved(deck))["slides"]
        new = [dict(old[2], id=256), dict(old[0], id=257), dict(old[1], id=258)]
        matches = match(old, new)
        self.assertEqual({(i, j) for i, j, moved in matches}, {(2, 0), (0, 1), (1, 2)})
        self.assertEqual(sum(moved for _, _, moved in matches), 1)

    def test_word_run_split_is_not_a_format_change(self):
        document = Document()
        p = document.add_paragraph("An unchanged paragraph")
        before = saved(document)
        p.runs[0].text = "An unchanged "
        p.add_run("paragraph")
        rows = compare_file("memo.docx", before, saved(document))
        self.assertFalse([r for r in rows if r[1] in ("Line", "Run formatting")])

    def test_word_insertion_does_not_shift_formatting(self):
        document = Document()
        document.add_paragraph("Title").runs[0].bold = True
        p = document.add_paragraph("Existing text")
        before = saved(document)
        p.insert_paragraph_before("Inserted text").runs[0].italic = True
        rows = compare_file("memo.docx", before, saved(document))
        self.assertFalse([r for r in rows if r[1] == "Run formatting"])

    def test_excel_row_reorder(self):
        book = Workbook()
        for row in (("A", 1), ("B", 2), ("C", 3)):
            book.active.append(row)
        before = saved(book)
        for index, row in enumerate((("C", 3), ("A", 1), ("B", 2)), 1):
            for col, value in enumerate(row, 1):
                book.active.cell(index, col, value)
        rows = compare_file("book.xlsx", before, saved(book))
        self.assertEqual(len([r for r in rows if r[0] == "Moved"]), 1)
        self.assertFalse([r for r in rows if r[1] == "Cell"])

    def test_macro_package_is_preserved_by_cell_selection(self):
        from folio.excel import select
        book = Workbook()
        book.active["A1"] = "before"
        def macro(data):
            output = BytesIO()
            with ZipFile(BytesIO(data)) as source, ZipFile(output, "w") as dest:
                for entry in source.infolist():
                    content = source.read(entry)
                    if entry.filename == "[Content_Types].xml":
                        content = content.replace(b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml", b"application/vnd.ms-excel.sheet.macroEnabled.main+xml")
                    dest.writestr(entry, content)
                dest.writestr("xl/vbaProject.bin", b"opaque macro content")
            return output.getvalue()
        before = macro(saved(book))
        book.active["A1"] = "after"
        after = macro(saved(book))
        rows = compare_file("book.xlsm", before, after)
        self.assertEqual([r[2] for r in rows if r[1] == "Cell"], ["Sheet!A1"])
        result = select(before, after, [tuple(r) for r in rows if r[1] == "Cell"])
        with ZipFile(BytesIO(result)) as package:
            self.assertEqual(package.read("xl/vbaProject.bin"), b"opaque macro content")

    def test_corrupt_package_and_unknown_format(self):
        for suffix in ("docx", "xlsx", "xlsm", "pptx", "pdf"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                compare_file("bad."+suffix, None, b"invalid")

    def test_duplicate_matching_consumes_occurrences(self):
        result = pairs(["a", "b", "a"], ["a", "a", "b", "a"])
        self.assertEqual(len([r for r in result if r[0] is None]), 1)
        self.assertEqual(len({r[0] for r in result if r[0] is not None}), 3)

    def test_qt_preview_wraps_long_paragraph_and_marks_one_word(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from folio.office_view import OfficeView, prepare
        app = QApplication.instance() or QApplication([])
        document = Document()
        p = document.add_paragraph("This is unchanged context. " * 100 + "Monday")
        before = saved(document)
        p.runs[0].text = p.text.replace("Monday", "Friday")
        after = saved(document)
        view = OfficeView()
        view.suffix = ".docx"
        view.changes = compare_file("memo.docx", before, after)
        result = prepare(".docx", before, after)
        markup = result[1][0][1]
        self.assertIn('background-color:#fff8c5">Friday</span>', markup)
        view.ready(result)
        self.assertGreater(view.documents[0].begin().layout().lineCount(), 1)
        self.assertGreaterEqual(view.selector.count(), 1)
        view.close()
        view.deleteLater()

    def test_sheet_filter_and_renamed_side_by_side(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from folio.excel_view import ExcelView
        app = QApplication.instance() or QApplication([])
        book = Workbook()
        book.active["A1"] = "same"
        book.create_sheet("Unchanged")
        before = saved(book)
        book.active.title = "Renamed"
        after = saved(book)
        view = ExcelView()
        view.display(before, after, compare_file("book.xlsx", before, after))
        self.assertEqual(view.mode.currentIndex(), 1)
        self.assertEqual(view.names, ["Renamed", "Unchanged"])
        self.assertEqual(view.tables[0].model().sheet["cells"]["A1"]["raw"], "same")
        view.unchanged.setChecked(False)
        self.assertEqual(view.names, ["Renamed"])
        view.filter.setCurrentText("Added")
        self.assertEqual(view.names, [])
        view.close()
        view.deleteLater()

    def test_original_grid_cell_coordinates_after_insert(self):
        from folio.excel_view import prepare_preview
        book = Workbook()
        for row in (("One", 1), ("Two", 2), ("Three", 3), ("Four", 4)):
            book.active.append(row)
        before = saved(book)
        book.active.insert_rows(1)
        book.active["A1"] = "Inserted"
        book.active["B3"] = 20
        after = saved(book)
        rows = compare_file("book.xlsx", before, after)
        books, original = prepare_preview(before, after, rows)
        self.assertEqual([r[2] for r in rows if r[1] == "Cell"], ["Sheet!B3"])
        self.assertEqual([r[2] for r in original if r[1] == "Cell"], ["Sheet!B2"])

    def test_slide_preview_uses_version_content_for_legacy_history(self):
        from folio.office_view import OfficeView, prepare
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = "Monday"
        before = saved(deck)
        slide.shapes.title.text = "Friday"
        view = OfficeView()
        view.suffix = ".pptx"
        view.changes = []  # Legacy cached records aren't preview truth.
        view.ready(prepare(".pptx", before, saved(deck)))
        self.assertEqual(view.selector.count(), 1)
        self.assertIn("Modified", view.units[0][2])
        self.assertTrue(any(getattr(item, "toPlainText", lambda: "")() == "Friday"
                            for item in view.views[1].scene().items()))
        view.close()
        view.deleteLater()


if __name__ == "__main__":
    unittest.main()
