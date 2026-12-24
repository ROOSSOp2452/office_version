from io import BytesIO
from hashlib import sha256
from zipfile import ZIP_DEFLATED, ZipFile
from unittest.mock import patch

from django.test import SimpleTestCase
from docx import Document
from docx.shared import Inches
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font
from openpyxl.worksheet.table import Table
from openpyxl.workbook.defined_name import DefinedName
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches as PptInches
from lxml import etree

from folio.opc import compare, inspect
from user.packages import validate_package
from user.packages import diff as website_package_diff
from folio.office_diff import analyze_file
from folio.office_diff import compare_file as desktop_compare_file
from folio.office_diff import compare_for_storage
from folio.excel import compare as compare_excel


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000b49444154789c636000020000050001a5f645400000000049454e44ae426082"
)


def word_doc(text, include_image=False, image_width=0.2):
    doc = Document()
    doc.add_heading("Compatibility fixture", level=1)
    doc.add_paragraph(text).runs[0].bold = True
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Key", "Value"
    if include_image:
        doc.add_picture(BytesIO(PNG), width=Inches(image_width))
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def excel_book(value, include_resources=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet.append(["Name", "Value"])
    sheet.append(["Revenue", value])
    sheet["B2"].font = Font(bold=True)
    sheet.merge_cells("A4:B4")
    sheet["A4"] = "Merged"
    book.defined_names.add(DefinedName("RevenueValue", attr_text="'Data'!$B$2"))
    if include_resources:
        sheet.add_table(Table(displayName="RevenueTable", ref="A1:B2"))
        chart = BarChart()
        chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=2), titles_from_data=True)
        sheet.add_chart(chart, "D2")
        sheet.add_image(XLImage(BytesIO(PNG)), "D15")
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def formula_book(formula, cached):
    book = Workbook()
    book.active["A1"] = formula
    output = BytesIO()
    book.save(output)
    source, result = BytesIO(output.getvalue()), BytesIO()
    with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
        for name in old.namelist():
            content = old.read(name)
            if name == "xl/worksheets/sheet1.xml":
                root = etree.fromstring(content)
                cell = root.find(".//{*}c[@r='A1']")
                value_node = cell.find("{*}v")
                if value_node is None:
                    value_node = etree.SubElement(cell, "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                value_node.text = str(cached)
                content = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            new.writestr(name, content)
    return result.getvalue()


def powerpoint(text, include_resources=False):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    box = slide.shapes.add_textbox(PptInches(1), PptInches(1), PptInches(4), PptInches(1))
    box.text_frame.text = text
    table = slide.shapes.add_table(1, 1, PptInches(1), PptInches(2), PptInches(2), PptInches(1))
    table.table.cell(0, 0).text = "fixture"
    if include_resources:
        slide.shapes.add_picture(BytesIO(PNG), PptInches(1), PptInches(4), width=PptInches(1))
        data = CategoryChartData()
        data.categories = ["A", "B"]
        data.add_series("Value", (1, 2))
        slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, PptInches(3), PptInches(4),
                               PptInches(3), PptInches(2), data)
    output = BytesIO()
    deck.save(output)
    return output.getvalue()


def add_unknown_part(data):
    source, result = BytesIO(data), BytesIO()
    with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
        for name in old.namelist():
            content = old.read(name)
            if name == "[Content_Types].xml":
                content = content.replace(b"</Types>", b'<Default Extension="bin" ContentType="application/octet-stream"/></Types>')
            new.writestr(name, content)
        new.writestr("custom/unknown.bin", b"opaque embedded object bytes")
    return result.getvalue()


def strict_ooxml(data):
    source, result = BytesIO(data), BytesIO()
    with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
        for name in old.namelist():
            content = old.read(name)
            if name.endswith((".xml", ".rels")):
                content = content.replace(b"http://schemas.openxmlformats.org/wordprocessingml/2006/main",
                                          b"http://purl.oclc.org/ooxml/wordprocessingml/main")
                content = content.replace(b"http://schemas.openxmlformats.org/officeDocument/2006/relationships",
                                          b"http://purl.oclc.org/ooxml/officeDocument/relationships")
            new.writestr(name, content)
    return result.getvalue()


def rename_word_image(data):
    source, result = BytesIO(data), BytesIO()
    with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
        for name in old.namelist():
            content = old.read(name)
            if name == "word/_rels/document.xml.rels":
                content = content.replace(b"media/image1.png", b"media/renamed.png")
            new.writestr("word/media/renamed.png" if name == "word/media/image1.png" else name,
                         content)
    return result.getvalue()


def repackage(data):
    source, result = BytesIO(data), BytesIO()
    with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
        for name in old.namelist():
            info = old.getinfo(name)
            info.date_time = (2025, 1, 2, 3, 4, 6)
            new.writestr(info, old.read(name))
    return result.getvalue()


class OPCSharedEngineTests(SimpleTestCase):
    def test_independently_generated_office_packages_validate_and_inspect(self):
        documents = (("Fixture.docx", word_doc("First", True)),
                     ("Fixture.xlsx", excel_book(10, True)),
                     ("Fixture.pptx", powerpoint("First", True)))
        for name, data in documents:
            with self.subTest(name=name):
                validate_package(name, data)
                result = inspect(data)
                self.assertTrue(result.binary_sha256)
                self.assertTrue(result.relationships)

    def test_transitional_and_strict_documents(self):
        for name, data in (("Transitional.docx", word_doc("Transitional", True)),
                           ("Strict.docx", strict_ooxml(word_doc("Strict", True)))):
            with self.subTest(name=name):
                validate_package(name, data)
                self.assertTrue(inspect(data).relationships)

    def test_package_diff_reports_binary_xml_and_media_changes(self):
        left, right = word_doc("Before", True), word_doc("After", True)
        result = compare(left, right)
        self.assertFalse(result["binary_equal"])
        self.assertTrue(any(part["kind"] == "xml" for part in result["parts"]))
        self.assertTrue(result["relationships"] or result["parts"])

    def test_desktop_and_website_comparison_use_shared_package_engine(self):
        before, after = word_doc("Before", True), word_doc("After", True)
        desktop_rows = desktop_compare_file("File.docx", before, after)
        self.assertTrue(any(row[1] == "Package part" and row[2] == "[Binary SHA-256]"
                            for row in desktop_rows))
        self.assertTrue(any(row[1] == "Package part" and "word/document.xml" in row[2]
                            for row in desktop_rows))
        self.assertEqual(website_package_diff(before, after),
                         [(item["part"], item["action"]) for item in compare(before, after)["parts"]])

    def test_binary_only_zip_change_is_not_reported_as_identical(self):
        before = word_doc("Same content")
        after = repackage(before)
        result = compare(before, after)
        self.assertFalse(result["binary_equal"])
        self.assertFalse(result["parts"])
        self.assertIn(("[Binary SHA-256]", "Modified"), website_package_diff(before, after))
        self.assertTrue(any(row[2] == "[Binary SHA-256]" for row in
                            desktop_compare_file("Same.docx", before, after)))

    def test_identical_image_at_a_new_package_path_is_detected(self):
        before = word_doc("Moved image", True)
        after = rename_word_image(before)
        result = compare(before, after)
        self.assertTrue(result["media"]["same_bytes_different_path"])
        self.assertFalse(result["media"]["replaced_parts"])

    def test_unknown_embedded_parts_are_inspected_without_rewriting(self):
        data = add_unknown_part(word_doc("Opaque", True))
        result = inspect(data)
        self.assertEqual(result.parts["custom/unknown.bin"]["sha256"],
                         sha256(b"opaque embedded object bytes").hexdigest())
        self.assertEqual(validate_package("Opaque.docx", data), None)

    def test_excel_and_powerpoint_semantic_changes_keep_package_fallback(self):
        for path, before, after in (("Book.xlsx", excel_book(10, True), excel_book(20, True)),
                                    ("Deck.pptx", powerpoint("Before", True), powerpoint("After", True))):
            with self.subTest(path=path):
                result = analyze_file(path, before, after)
                self.assertFalse(result["binary_equal"])
                self.assertTrue(result["package"]["parts"])
                self.assertIn(result["state"], ("completed", "analysis_failed"))

    def test_excel_formula_and_cached_result_are_distinguished(self):
        cache_change = compare_excel(formula_book("=SUM(1,2)", 3), formula_book("=SUM(1,2)", 4))
        self.assertTrue(any(row[1] == "Formula cached result" for row in cache_change))
        self.assertFalse(any(row[1] == "Cell" for row in cache_change))
        formula_change = compare_excel(formula_book("=SUM(1,2)", 3), formula_book("=SUM(2,3)", 5))
        self.assertTrue(any(row[1] == "Cell" and row[3].startswith("=") and row[4].startswith("=")
                            for row in formula_change))

    def test_analysis_failure_retains_binary_hashes(self):
        result = analyze_file("Unknown.docx", b"original", b"changed")
        self.assertEqual(result["state"], "analysis_failed")
        self.assertFalse(result["binary_equal"])
        self.assertEqual(len(result["before_sha256"]), 64)

    def test_semantic_failure_falls_back_only_after_package_validation(self):
        broken_semantics = lambda before, after: (_ for _ in ()).throw(RuntimeError("parser failed"))
        with patch.dict("folio.office_diff.PROCESSORS", {".docx": broken_semantics}):
            rows = compare_for_storage("Safe.docx", word_doc("Before"), word_doc("After"))
            self.assertTrue(any(row[2] == "[Analysis status]" for row in rows))
            self.assertTrue(any(row[2] == "[Binary SHA-256]" for row in rows))
            with self.assertRaises(Exception):
                compare_for_storage("Unsafe.docx", b"bad", word_doc("After"))

    def test_media_hash_change_is_reported(self):
        before = word_doc("Image", True)
        # Change an image part directly while preserving the rest of a valid ZIP.
        source, result = BytesIO(before), BytesIO()
        with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
            for name in old.namelist():
                content = old.read(name)
                if name.startswith("word/media/"):
                    content = PNG[:-4] + bytes([PNG[-4] ^ 1]) + PNG[-3:]
                new.writestr(name, content)
        diff = compare(before, result.getvalue())
        self.assertTrue(any(change["kind"] == "image" for change in diff["parts"]))
        self.assertTrue(diff["media"]["replaced_parts"])

    def test_image_placement_change_is_separate_from_media_bytes(self):
        result = compare(word_doc("Placement", True, 0.2), word_doc("Placement", True, 0.6))
        self.assertFalse(result["media"]["replaced_parts"])
        self.assertTrue(result["media"]["placement_changes"]["added"] or
                        result["media"]["placement_changes"]["removed"])

