import re
from itertools import zip_longest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
from pptx import Presentation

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
                        f"{cell.value if cell.value is not None else ''}  [style {cell.style_id}]"
                    )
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
                        values["Table", f"{location}, row {j}"] = " | ".join(c.text for c in row.cells)
    return values


def compare_file(path, before, after):
    suffix = Path(path).suffix.lower()
    if suffix == ".docx":
        rows = compare(before, after)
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
        for kind, location in sorted(old.keys() | new.keys()):
            if kind == "Package part" or old.get((kind, location)) == new.get((kind, location)):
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
        if not rows:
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
