from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from .packages import validate_package


def package(ext=".docx", part="custom/main.xml", strict=False, target=None, mime_override=None):
    spec = {
        ".docx": ("wordprocessingml.document", "document", "wordprocessingml"),
        ".xlsx": ("spreadsheetml.sheet", "workbook", "spreadsheetml"),
        ".xlsm": ("sheet.macroEnabled", "workbook", "spreadsheetml"),
        ".pptx": ("presentationml.presentation", "presentation", "presentationml"),
    }[ext]
    kind, root, schema = spec
    ns = f"http://purl.oclc.org/ooxml/{schema}/main" if strict else f"http://schemas.openxmlformats.org/{schema}/2006/main"
    mime = ("application/vnd.ms-excel." + kind + ".main+xml" if ext == ".xlsm" else
            f"application/vnd.openxmlformats-officedocument.{kind}.main+xml")
    mime = mime_override or mime
    target = target or part
    rel_ns = ("http://purl.oclc.org/ooxml/officeDocument/relationships" if strict else
              "http://schemas.openxmlformats.org/officeDocument/2006/relationships")
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/{part}" ContentType="{mime}"/></Types>')
        z.writestr("_rels/.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{rel_ns}/officeDocument" Target="{target}"/></Relationships>')
        z.writestr(part, f'<{root} xmlns="{ns}"/>')
    return out.getvalue()


class OfficePackageValidationTests(SimpleTestCase):
    def test_supported_extensions_and_nonstandard_document_part(self):
        for ext in (".docx", ".xlsx", ".xlsm", ".pptx"):
            with self.subTest(ext=ext):
                validate_package("résumé/Quarter 1" + ext, package(ext))

    def test_strict_ooxml(self):
        validate_package("Strict.docx", package(strict=True))

    @override_settings(OFFICE_PACKAGE_MAX_ENTRIES=2)
    def test_entry_limit_has_actionable_error(self):
        with self.assertRaisesMessage(ValidationError, "PACKAGE_ENTRY_LIMIT_EXCEEDED"):
            validate_package("x.docx", package())

    @override_settings(OFFICE_PACKAGE_MAX_UNCOMPRESSED_BYTES=10)
    def test_uncompressed_limit(self):
        with self.assertRaisesMessage(ValidationError, "PACKAGE_SIZE_EXCEEDED"):
            validate_package("x.docx", package())

    @override_settings(OFFICE_PACKAGE_MAX_ENTRY_BYTES=10)
    def test_individual_entry_limit(self):
        with self.assertRaisesMessage(ValidationError, "PACKAGE_SIZE_EXCEEDED"):
            validate_package("x.docx", package())

    @override_settings(OFFICE_PACKAGE_MAX_COMPRESSED_BYTES=20)
    def test_compressed_limit(self):
        with self.assertRaisesMessage(ValidationError, "PACKAGE_SIZE_EXCEEDED"):
            validate_package("x.docx", package())

    def test_invalid_relationship_and_content_type(self):
        relationship = package(target="../outside.xml")
        with self.assertRaisesMessage(ValidationError, "INVALID_OFFICE_RELATIONSHIP"):
            validate_package("x.docx", relationship)
        wrong_type = package(mime_override="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml")
        with self.assertRaisesMessage(ValidationError, "INVALID_CONTENT_TYPE"):
            validate_package("x.docx", wrong_type)

    def test_arbitrary_zip_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_package("fake.docx", b"not a zip")

