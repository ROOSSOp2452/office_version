"""Read-only Word preview input. Qt performs actual line layout in the view."""
from html import escape
from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from .excel import package
from .comparison import pairs, COLORS
from .text_diff import spans

PREVIEW_FONT_SCALE = 1.25
AUTO_COLOR = "#20252b"
THEME_NAMES = {"dark1": "dk1", "light1": "lt1", "dark2": "dk2", "light2": "lt2",
               "hlink": "hlink", "folHlink": "folHlink"}


def _theme_colors(data):
    colors = {}
    try:
        with ZipFile(BytesIO(data)) as archive:
            name = next((n for n in archive.namelist() if n.startswith("word/theme/") and n.endswith(".xml")), None)
            if not name:
                return colors
            root = etree.fromstring(archive.read(name))
        scheme = root.find(".//{*}clrScheme")
        if scheme is None:
            return colors
        for entry in scheme:
            child = next(iter(entry), None)
            if child is None:
                continue
            value = child.get("lastClr") or child.get("val")
            if value and len(value) == 6:
                colors[etree.QName(entry).localname] = "#" + value.upper()
    except (KeyError, OSError, ValueError, etree.XMLSyntaxError):
        return {}
    return colors


def _font_color(run, theme):
    color = run._r.rPr.color if run._r.rPr is not None and run._r.rPr.color is not None else None
    if color is None:
        return AUTO_COLOR
    value = color.get(qn("w:val"))
    if value and value.lower() != "auto" and len(value) == 6:
        return "#" + value.upper()
    theme_name = color.get(qn("w:themeColor"))
    scheme_name = THEME_NAMES.get(theme_name, theme_name)
    base = theme.get(scheme_name)
    if not base:
        return AUTO_COLOR
    rgb = [int(base[i:i+2], 16) for i in (1, 3, 5)]
    tint, shade = color.get(qn("w:themeTint")), color.get(qn("w:themeShade"))
    if shade:
        factor = int(shade, 16) / 255
        rgb = [round(channel * factor) for channel in rgb]
    if tint:
        factor = int(tint, 16) / 255
        rgb = [round(channel + (255 - channel) * factor) for channel in rgb]
    return "#" + "".join(f"{channel:02X}" for channel in rgb)


def _runs(paragraph, theme):
    result = []
    for run in paragraph.runs:
        font = run.font
        css = [f"color:{_font_color(run, theme)}"]
        if font.name:
            css.append(f"font-family:'{escape(font.name, quote=True)}'")
        if font.size:
            css.append(f"font-size:{font.size.pt * PREVIEW_FONT_SCALE:.2f}pt")
        if font.bold:
            css.append("font-weight:bold")
        if font.italic:
            css.append("font-style:italic")
        if font.underline:
            css.append("text-decoration:underline")
        result.append((run.text, ";".join(css)))
    return result


def parse(data):
    if not data:
        return dict(paragraphs=[], tables=[], blocks=[], width=816, height=1056, margin=72, warnings=[])
    package(data)
    document = Document(BytesIO(data))
    section = document.sections[0]
    theme = _theme_colors(data)
    paragraphs, tables, blocks = [], [], []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            fmt, css = paragraph.paragraph_format, []
            if paragraph.alignment is not None:
                css.append("text-align:" + {0: "left", 1: "center", 2: "right", 3: "justify"}.get(int(paragraph.alignment), "left"))
            for prop, name in (("left_indent", "margin-left"), ("right_indent", "margin-right"),
                               ("space_before", "margin-top"), ("space_after", "margin-bottom"),
                               ("first_line_indent", "text-indent")):
                length = getattr(fmt, prop)
                if length is not None:
                    css.append(f"{name}:{length.pt * PREVIEW_FONT_SCALE:.2f}pt")
            if fmt.page_break_before:
                css.append("page-break-before:always")
            index = len(paragraphs)
            paragraphs.append(dict(text=paragraph.text, runs=_runs(paragraph, theme), css=";".join(css),
                                   page_break=bool(paragraph._p.xpath('.//w:br[@w:type="page"]'))))
            blocks.append(("paragraph", index))
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            rows = [[[_runs(paragraph, theme) for paragraph in cell.paragraphs] for cell in row.cells]
                    for row in table.rows]
            index = len(tables)
            tables.append(rows)
            blocks.append(("table", index))
    warnings = ["Preview layout is approximate; Office pagination may differ because of fonts, styles, fields and floating objects. Text staging uses logical text locations."]
    if document.inline_shapes or len(document.sections) > 1:
        warnings.append("Images and multiple sections may not reproduce exact Office layout.")
    warnings.append("Headers, footers and unsupported elements remain available in change details.")
    return dict(paragraphs=paragraphs, tables=tables, blocks=blocks,
                width=section.page_width/9525, height=section.page_height/9525,
                margin=section.left_margin/9525, warnings=warnings)


def _render_runs(runs, before, after, side, kind, base_color):
    flags = [changed for text, changed in spans(before, after)[side] for _ in text]
    offset, content = 0, []
    for text, css in runs:
        start = 0
        while start < len(text):
            changed = flags[offset+start] if offset+start < len(flags) else False
            end = start+1
            while end < len(text) and (flags[offset+end] if offset+end < len(flags) else False) == changed:
                end += 1
            color = COLORS.get(kind) if kind and (changed or kind in ("Moved", "Formatting")) else None
            style = css + (f";background-color:{color}" if color else "")
            content.append(f'<span style="{style}">{escape(text[start:end]).replace(chr(10), "<br/>")}</span>')
            start = end
        offset += len(text)
    return "".join(content) or f'<span style="color:{base_color}"><br/></span>'


def markup(left, right):
    paragraph_changes = [{}, {}]
    for i, j, moved in pairs([p["text"] for p in left["paragraphs"]], [p["text"] for p in right["paragraphs"]]):
        a = left["paragraphs"][i] if i is not None else None
        b = right["paragraphs"][j] if j is not None else None
        kind = "Added" if a is None else "Deleted" if b is None else "Moved" if moved else "Modified" if a["text"] != b["text"] else "Formatting" if a != b else None
        if i is not None:
            paragraph_changes[0][i] = (a, b, kind)
        if j is not None:
            paragraph_changes[1][j] = (a, b, kind)

    table_signature = lambda table: tuple(tuple("\n".join("".join(text for text, _ in paragraph)
                                                          for paragraph in cell) for cell in row)
                                        for row in table)
    table_changes = [{}, {}]
    for i, j, moved in pairs([table_signature(t) for t in left["tables"]],
                             [table_signature(t) for t in right["tables"]]):
        old = left["tables"][i] if i is not None else None
        new = right["tables"][j] if j is not None else None
        kind = "Added" if old is None else "Deleted" if new is None else "Moved" if moved else "Modified" if old != new else None
        if i is not None:
            table_changes[0][i] = (old, new, kind)
        if j is not None:
            table_changes[1][j] = (old, new, kind)

    output, changes = [[], []], [{}, {}]
    for side, source in enumerate((left, right)):
        block_number = 0
        for block_kind, index in source["blocks"]:
            if block_kind == "paragraph":
                a, b, kind = paragraph_changes[side][index]
                paragraph = source["paragraphs"][index]
                html = _render_runs(paragraph["runs"], a["text"] if a else "", b["text"] if b else "", side,
                                    kind, AUTO_COLOR)
                style = paragraph["css"] + (";page-break-after:always" if paragraph["page_break"] else "")
                output[side].append(f'<p style="{style}">{html}</p>')
                if kind:
                    changes[side][block_number] = (a, b, kind)
                block_number += 1
                continue

            old, new, kind = table_changes[side][index]
            table = source["tables"][index]
            bits = ['<table style="border-collapse:collapse;width:100%;margin:8px 0">']
            for r, row in enumerate(table):
                bits.append("<tr>")
                for c, paragraphs in enumerate(row):
                    old_cell = old[r][c] if old and r < len(old) and c < len(old[r]) else []
                    new_cell = new[r][c] if new and r < len(new) and c < len(new[r]) else []
                    old_paragraphs = old_cell.split("\n") if isinstance(old_cell, str) else []
                    new_paragraphs = new_cell.split("\n") if isinstance(new_cell, str) else []
                    old_text = "\n".join(old_paragraphs)
                    new_text = "\n".join(new_paragraphs)
                    cell_kind = "Added" if old is None else "Deleted" if new is None else "Modified" if old_text != new_text else kind
                    if cell_kind:
                        changes[side][block_number] = (old, new, cell_kind)
                    bits.append(f'<td style="border:1px solid #9aa4ae;padding:4px;vertical-align:top;background-color:{COLORS.get(cell_kind, "#ffffff")}">')
                    for pindex, runs in enumerate(paragraphs):
                        atext = old_paragraphs[pindex] if pindex < len(old_paragraphs) else ""
                        btext = new_paragraphs[pindex] if pindex < len(new_paragraphs) else ""
                        bits.append("<p style=\"margin:2px 0\">" + _render_runs(runs, atext, btext, side, cell_kind, AUTO_COLOR) + "</p>")
                        block_number += 1
                    bits.append("</td>")
                bits.append("</tr>")
            bits.append("</table>")
            output[side].append("".join(bits))
    return ["<html><body style=\"background:#ffffff;color:#20252b\">" + "".join(parts) + "</body></html>" for parts in output], changes
