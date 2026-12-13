from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from django.conf import settings
from django.core.exceptions import ValidationError
from lxml import etree

from folio.office_names import safe_document_name, safe_folder

FORMATS = {
    ".docx": ("word/document.xml", "wordprocessingml.document", "document", "wordprocessingml"),
    ".xlsx": ("xl/workbook.xml", "spreadsheetml.sheet", "workbook", "spreadsheetml"),
    ".xlsm": ("xl/workbook.xml", "ms-excel.sheet.macroEnabled", "workbook", "spreadsheetml"),
    ".pptx": ("ppt/presentation.xml", "presentationml.presentation", "presentation", "presentationml"),
}


def xml(data):
    node = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if node.getroottree().docinfo.doctype:
        raise ValueError("Unexpected document type")
    return node


def validate_package(name, data):
    folder, _, leaf = name.rpartition("/")
    if not safe_folder(folder) or name.startswith("/") or not safe_document_name(leaf):
        raise ValidationError("Choose a DOCX, XLSX, XLSM or PPTX with a valid filename.")
    if len(data) > settings.DOCUMENT_BYTES:
        raise ValidationError("Document storage limit exceeded.")
    main, kind, root, schema = FORMATS[Path(name).suffix.lower()]
    try:
        with ZipFile(BytesIO(data)) as package:
            entries = package.infolist()
            names = package.namelist()
            if (len(entries) > 4096 or len(set(names)) != len(entries) or
                    sum(part.file_size for part in entries) > 64 * 1024**2 or
                    any(".." in n.split("/") or "\\" in n or n.startswith("/") for n in names)):
                raise ValueError()
            if package.testzip():
                raise ValueError()
            types = xml(package.read("[Content_Types].xml"))
            if types.tag != "{http://schemas.openxmlformats.org/package/2006/content-types}Types":
                raise ValueError()
            mime = f"application/vnd.openxmlformats-officedocument.{kind}.main+xml"
            if Path(name).suffix.lower() == ".xlsm":
                mime = "application/vnd.ms-excel.sheet.macroEnabled.main+xml"
            if not any(p.get("PartName") == "/" + main and p.get("ContentType") == mime for p in types):
                raise ValueError()
            rels = xml(package.read("_rels/.rels"))
            if rels.tag != "{http://schemas.openxmlformats.org/package/2006/relationships}Relationships":
                raise ValueError()
            office_rel = {"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
                          "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument"}
            if not any(p.get("Type") in office_rel and
                       p.get("Target", "").lstrip("/") == main and p.get("TargetMode") != "External" for p in rels):
                raise ValueError()
            tag = etree.QName(xml(package.read(main)))
            if tag.localname != root or tag.namespace not in (
                    f"http://schemas.openxmlformats.org/{schema}/2006/main",
                    f"http://purl.oclc.org/ooxml/{schema}/main"):
                raise ValueError()
    except (BadZipFile, RuntimeError, KeyError, ValueError, etree.XMLSyntaxError, ZlibError, OSError, EOFError):
        raise ValidationError("The file is damaged or its contents do not match the Office format.") from None


def parts(data):
    if not data:
        return {}
    with ZipFile(BytesIO(data)) as package:
        return {n: sha256(package.read(n)).digest() for n in package.namelist()}


def text_units(package, name):
    if not package or name not in package.namelist() or package.getinfo(name).file_size > 2 * 1024**2:
        return {}
    root = xml(package.read(name))
    if name.startswith("xl/worksheets/"):
        element = "c"
    elif name == "xl/sharedStrings.xml":
        element = "si"
    else:
        element = "p"
    units = {}
    for index, node in enumerate(root.iter("{*}" + element), 1):
        if index > 5000:
            break
        location = node.get("r") if element == "c" else None
        units[location or str(index)] = "".join(node.itertext()).strip()[:1000]
    return units


def text_changes(before, after, changes):
    from contextlib import ExitStack
    rows = []
    with ExitStack() as stack:
        old = stack.enter_context(ZipFile(BytesIO(before))) if before else None
        new = stack.enter_context(ZipFile(BytesIO(after)))
        for name, _ in changes:
            if name not in ("word/document.xml", "xl/sharedStrings.xml") and not (
                    name.endswith(".xml") and name.startswith(("xl/worksheets/sheet", "ppt/slides/slide"))):
                continue
            try:
                left, right = text_units(old, name), text_units(new, name)
            except (ValueError, etree.XMLSyntaxError):
                continue
            for location in dict.fromkeys((*left, *right)):
                if left.get(location) != right.get(location):
                    rows.append((name, location, left.get(location, ""), right.get(location, "")))
                    if len(rows) == 100:
                        return rows
    return rows


def diff(before, after):
    old, new = parts(before), parts(after)
    return [(name, "Added" if name not in old else "Removed" if name not in new else "Modified")
            for name in sorted(old.keys() | new.keys()) if old.get(name) != new.get(name)]
