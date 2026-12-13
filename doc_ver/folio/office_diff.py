import re
from itertools import zip_longest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, BadZipFile

from openpyxl import load_workbook
from pptx import Presentation
from docx import Document

from .documents import compare
from lxml import etree


def units(data, suffix):
    if not data:
        return {}
    values = {}
    with ZipFile(BytesIO(data)) as package:
        if len(package.infolist()) > 4096:
            raise ValueError("Too many Office package parts.")
        if sum(i.file_size for i in package.infolist()) > 64 * 1024**2:
            raise ValueError("The expanded Office package exceeds 64 MiB.")
        for name in package.namelist():
            values["Package part", name] = sha256(package.read(name)).hexdigest()
        if suffix == ".docx":
            root = etree.fromstring(
                package.read("word/document.xml"),
                parser=etree.XMLParser(resolve_entities=False, no_network=True),
            )
            for tag, label in (
                ("rPr", "Run formatting"),
                ("pPr", "Paragraph formatting"),
                ("sectPr", "Section"),
            ):
                for index, element in enumerate(root.iter("{*}" + tag), 1):
                    properties = [
                        " ".join(
                            [etree.QName(e).localname]
                            + [f"{etree.QName(k).localname}={v}" for k, v in e.attrib.items()]
                        )
                        for e in element
                        if isinstance(e.tag, str)
                    ]
                    values[label, str(index)] = ", ".join(properties)
    if suffix == ".xlsx":
        workbook = load_workbook(BytesIO(data), read_only=False)
        for sheet in workbook.worksheets:
            values["Worksheet", sheet.title] = sheet.sheet_state
            for label, dimensions in (
                ("Row", sheet.row_dimensions),
                ("Column", sheet.column_dimensions),
            ):
                for index, dimension in dimensions.items():
                    values[label, f"{sheet.title}!{index}"] = ", ".join(
                        f"{k}={v}" for k, v in dict(dimension).items()
                    )
            for cell in sheet._cells.values():
                if cell.value is not None or cell.has_style:
                    values["Cell", f"{sheet.title}!{cell.coordinate}"] = (
                        str(cell.value if cell.value is not None else '')
                    )
                    # Style indices are workbook-local and can change without a visual change.
                    values["Cell formatting", f"{sheet.title}!{cell.coordinate}"] = repr((
                        str(cell.font), str(cell.fill), str(cell.border),
                        str(cell.alignment), cell.number_format, str(cell.protection)))
        workbook.close()
    elif suffix == ".pptx":
        for i, slide in enumerate(Presentation(BytesIO(data)).slides, 1):
            values["Slide", str(i)] = slide.slide_layout.name
            for shape in slide.shapes:
                location = f"Slide {i}, shape {shape.shape_id}"
                values["Shape", location] = (
                    f"{shape.name} ({shape.left}, {shape.top}, {shape.width}, {shape.height})"
                )
                if shape.shape_type == 13:
                    values["Image", location] = sha256(shape.image.blob).hexdigest()
                if shape.has_text_frame:
                    values["Text", location] = shape.text
                    for j, paragraph in enumerate(shape.text_frame.paragraphs, 1):
                        for k, run in enumerate(paragraph.runs, 1):
                            font = run.font
                            values["Text formatting", f"{location}, paragraph {j}, run {k}"] = (
                                f"font={font.name}, size={font.size}, bold={font.bold}, italic={font.italic}, underline={font.underline}"
                            )
                if shape.has_table:
                    for j, row in enumerate(shape.table.rows, 1):
                        for k, cell in enumerate(row.cells, 1):
                            values["Table cell", f"{location}, row {j}, column {k}"] = cell.text
    return values


def _compare_legacy(path, before, after):
    suffix = Path(path).suffix.lower()
    if suffix == ".pptx":
        from .powerpoint import compare as compare_powerpoint
        return compare_powerpoint(before, after)
    if suffix in (".xlsx", ".xlsm"):
        from .excel import compare as compare_excel
        return compare_excel(before, after)
    if suffix == ".docx":
        rows = [row for row in compare(before, after) if row[1] != "Table"]
        def cells(data):
            if not data:
                return {}
            return {f"Table {t}, row {r}, column {c}": cell.text
                    for t, table in enumerate(Document(BytesIO(data)).tables, 1)
                    for r, row in enumerate(table.rows, 1)
                    for c, cell in enumerate(row.cells, 1)}
        old_cells, new_cells = cells(before), cells(after)
        for location in sorted(old_cells.keys() | new_cells.keys()):
            if old_cells.get(location) != new_cells.get(location):
                rows.append(["Added" if location not in old_cells else "Deleted" if location not in new_cells else "Modified",
                             "Table cell", location, old_cells.get(location, ""), new_cells.get(location, "")])
        for action, kind, location, left, right in list(rows):
            if kind == "Line" and action == "Modified":
                old_sentences, new_sentences = (
                    re.split(r"(?<=[.!?])\s+", text) for text in (left, right)
                )
                if max(len(old_sentences), len(new_sentences)) > 1:
                    for i, (old_sentence, new_sentence) in enumerate(
                        zip_longest(old_sentences, new_sentences, fillvalue=""), 1
                    ):
                        if old_sentence != new_sentence:
                            rows.append(
                                [
                                    "Modified",
                                    "Sentence",
                                    f"{location}, sentence {i}",
                                    old_sentence,
                                    new_sentence,
                                ]
                            )
        if not before or not after:
            return rows
        old, new = units(before, suffix), units(after, suffix)
        from .word_structure import compare as compare_properties
        rows.extend(compare_properties(before, after))
        for kind, location in sorted(old.keys() | new.keys()):
            if kind in {"Package part", "Run formatting", "Paragraph formatting"} or old.get((kind, location)) == new.get((kind, location)):
                continue
            key = kind, location
            rows.append(
                [
                    "Added" if key not in old else "Deleted" if key not in new else "Modified",
                    kind,
                    location,
                    old.get(key, ""),
                    new.get(key, ""),
                ]
            )
        for kind, location in sorted(old.keys() | new.keys()):
            if kind == "Package part" and old.get((kind, location)) != new.get((kind, location)):
                rows.append(
                    [
                        "Modified",
                        kind,
                        location,
                        old.get((kind, location), ""),
                        new.get((kind, location), ""),
                    ]
                )
        return rows
    old, new = units(before, suffix), units(after, suffix)
    rows = []
    for key in sorted(old.keys() | new.keys(), key=lambda k: (k[0] == "Package part", k)):
        if old.get(key) != new.get(key):
            action = "Added" if key not in old else "Deleted" if key not in new else "Modified"
            rows.append([action, *key, old.get(key, ""), new.get(key, "")])
    return rows


# The public entry point and five-column row schema remain compatible with
# existing snapshots, Django callers, partial staging and merge workflows.
PROCESSORS = {}


class InvalidOfficePackage(ValueError, BadZipFile):
    """Readable parse error retaining the existing incomplete-save contract."""


def register(suffix, processor):
    PROCESSORS[suffix.lower()] = processor


def compare_file(path, before, after):
    suffix = Path(path).suffix.lower()
    processor = PROCESSORS.get(suffix)
    if processor is None:
        raise ValueError(f"Comparison is not supported for {suffix or 'this file type'}.")
    from zipfile import BadZipFile
    try:
        return processor(before, after)
    except (BadZipFile, etree.XMLSyntaxError, KeyError, EOFError) as error:
        raise InvalidOfficePackage("The document is damaged, encrypted or is not a supported Office package.") from error


from .excel import compare as _compare_excel
from .powerpoint import compare as _compare_powerpoint
register(".docx", lambda before, after: _compare_legacy("document.docx", before, after))
register(".xlsx", _compare_excel)
register(".xlsm", _compare_excel)
register(".pptx", _compare_powerpoint)
