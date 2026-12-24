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


def compare_file(path, before, after, include_package=True):
    suffix = Path(path).suffix.lower()
    processor = PROCESSORS.get(suffix)
    if processor is None:
        raise ValueError(f"Comparison is not supported for {suffix or 'this file type'}.")
    from zipfile import BadZipFile
    try:
        rows = processor(before, after)
        if not include_package:
            return rows
        from .opc import compare as compare_package
        try:
            package = compare_package(before, after)
        except Exception as failure:
            package = None
            rows.append(["Unsupported feature", "Package analysis", "",
                         type(failure).__name__, ""])
        if package is None:
            from hashlib import sha256
            if sha256(before or b"").digest() != sha256(after or b"").digest():
                rows.append(["Modified", "Binary SHA-256", "Document",
                             sha256(before or b"").hexdigest(), sha256(after or b"").hexdigest()])
            return rows
        if not package["binary_equal"]:
            rows.append(["Modified", "Package part", "[Binary SHA-256]",
                         package["before_sha256"], package["after_sha256"]])
        for change in package["parts"]:
            kind = "Package part"
            location = f"[{change['kind'].title()}] {change['part']}"
            left = change["before"]["sha256"] if change["before"] else ""
            right = change["after"]["sha256"] if change["after"] else ""
            rows.append([change["action"], kind, location, left, right])
        for change in package["relationships"]:
            def target(record):
                return "" if record is None else (record.resolved or record.target)
            rows.append([change["action"], "Package part",
                         f"{change['source'] or '[package root]'}:{change['relationship_id']}",
                         target(change["before"]), target(change["after"])])
        for action, key in (("Added", "added"), ("Deleted", "removed")):
            for source, rel_id, target, geometry in package["media"]["placement_changes"][key]:
                rows.append([action, "Package part", f"[Image placement] {source}:{rel_id}", "",
                             f"{target} {geometry}"])
        for part in package["media"]["replaced_parts"]:
            rows.append(["Modified", "Package part", f"[Image bytes] {part}",
                         package["media"]["before"].get(part, ""),
                         package["media"]["after"].get(part, "")])
        for move in package["media"]["same_bytes_different_path"]:
            rows.append(["Moved", "Package part", "[Image moved] " + ", ".join(move["before"]),
                         ", ".join(move["after"]), move["sha256"]])
        return rows
    except (BadZipFile, etree.XMLSyntaxError, KeyError, EOFError) as error:
        raise InvalidOfficePackage("The document is damaged, encrypted or is not a supported Office package.") from error


def analyze_file(path, before, after):
    """Return binary/package results even when document-specific parsing fails."""
    from hashlib import sha256
    from .opc import compare as compare_package
    binary_result = {"binary_equal": sha256(before or b"").digest() == sha256(after or b"").digest(),
                     "before_sha256": sha256(before or b"").hexdigest(),
                     "after_sha256": sha256(after or b"").hexdigest()}
    try:
        package_result = compare_package(before, after)
        package_error = ""
    except Exception as failure:
        package_result = {**binary_result, "parts": [], "relationships": [],
                          "media": {"added": [], "removed": [], "replaced_parts": [],
                                    "same_bytes_different_path": [],
                                    "placement_changes": {"added": [], "removed": []}}}
        package_error = type(failure).__name__
    try:
        semantic_rows = compare_file(path, before, after, include_package=False)
        state = "partially_supported" if package_error else "completed"
        error = package_error
    except Exception as failure:
        # Analysis is a derived view. Keep package changes and hashes available.
        semantic_rows = []
        state, error = "analysis_failed", type(failure).__name__
    return {"state": state, "error": error, "binary_equal": package_result["binary_equal"],
            "before_sha256": package_result["before_sha256"],
            "after_sha256": package_result["after_sha256"],
            "package": package_result, "semantic": semantic_rows}


def compare_for_storage(path, before, after):
    """Keep safe documents versionable when a semantic parser cannot inspect them."""
    try:
        return compare_file(path, before, after)
    except Exception as failure:
        from pathlib import Path
        suffix = Path(path).suffix.lower()
        if suffix in (".docx", ".xlsx", ".xlsm", ".pptx"):
            from user.packages import validate_package
            try:
                if before:
                    validate_package(path, before)
                if after:
                    validate_package(path, after)
            except Exception:
                # Keep malformed/unsafe local packages blocking. Their original
                # parser error is retained for compatibility with desktop callers.
                raise failure
        from hashlib import sha256
        from .opc import compare as compare_package
        rows = [["Modified", "Package part", "[Analysis status]", type(failure).__name__, ""]]
        old_hash, new_hash = sha256(before or b"").hexdigest(), sha256(after or b"").hexdigest()
        if old_hash != new_hash:
            rows.append(["Modified", "Package part", "[Binary SHA-256]", old_hash, new_hash])
        try:
            package = compare_package(before, after)
        except Exception:
            package = None
        if package:
            for item in package["parts"]:
                rows.append([item["action"], "Package part", f"[{item['kind'].title()}] {item['part']}",
                             item["before"]["sha256"] if item["before"] else "",
                             item["after"]["sha256"] if item["after"] else ""])
        return rows


from .excel import compare as _compare_excel
from .powerpoint import compare as _compare_powerpoint
register(".docx", lambda before, after: _compare_legacy("document.docx", before, after))
register(".xlsx", _compare_excel)
register(".xlsm", _compare_excel)
register(".pptx", _compare_powerpoint)
