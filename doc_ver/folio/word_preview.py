"""Read-only Word preview input. Qt performs actual line layout in the view.

This is deliberately separate from logical text staging: visual line wrapping
must never change the meaning of previously stored commit/staging locations.
"""
from html import escape
from io import BytesIO
from docx import Document
from .excel import package
from .comparison import pairs, COLORS
from .text_diff import spans


def parse(data):
    if not data:
        return dict(paragraphs=[], width=816, height=1056, margin=72, warnings=[])
    package(data)
    document = Document(BytesIO(data))
    section = document.sections[0]
    paragraphs = []
    for p in document.paragraphs:
        runs = []
        for run in p.runs:
            font = run.font
            css = []
            if font.name:
                css.append(f"font-family:{escape(font.name, quote=True)}")
            if font.size:
                css.append(f"font-size:{font.size.pt}pt")
            if font.bold:
                css.append("font-weight:bold")
            if font.italic:
                css.append("font-style:italic")
            if font.underline:
                css.append("text-decoration:underline")
            if font.color and font.color.rgb:
                css.append(f"color:#{font.color.rgb}")
            runs.append((run.text, ";".join(css)))
        fmt = p.paragraph_format
        css = []
        if p.alignment is not None:
            css.append("text-align:" + {0: "left", 1: "center", 2: "right", 3: "justify"}.get(int(p.alignment), "left"))
        for prop, name in (("left_indent", "margin-left"), ("right_indent", "margin-right"),
                           ("space_before", "margin-top"), ("space_after", "margin-bottom"),
                           ("first_line_indent", "text-indent")):
            length = getattr(fmt, prop)
            if length is not None:
                css.append(f"{name}:{length.pt}pt")
        if fmt.page_break_before:
            css.append("page-break-before:always")
        paragraphs.append(dict(text=p.text, runs=runs, css=";".join(css),
            page_break=bool(p._p.xpath('.//w:br[@w:type="page"]'))))
    warnings = ["Qt layout preview: page and line numbers belong to this preview. Office pagination may differ because of fonts, styles, fields and floating objects. Text staging uses logical text locations."]
    if document.tables or document.inline_shapes or len(document.sections) > 1:
        warnings.append("Tables, images and multiple sections are reported in change details; this text preview does not reproduce their layout.")
    warnings.append("Headers, footers and unsupported elements are available in package details; their page layout is not rendered.")
    return dict(paragraphs=paragraphs, width=section.page_width/9525,
                height=section.page_height/9525, margin=section.left_margin/9525, warnings=warnings)


def markup(left, right):
    output = [[], []]
    changes = [{}, {}]
    for i, j, moved in pairs([p["text"] for p in left["paragraphs"]], [p["text"] for p in right["paragraphs"]]):
        a = left["paragraphs"][i] if i is not None else None
        b = right["paragraphs"][j] if j is not None else None
        kind = "Added" if a is None else "Deleted" if b is None else "Moved" if moved else "Modified" if a["text"] != b["text"] else "Formatting" if a != b else None
        for side, index in enumerate((i, j)):
            if index is not None:
                changes[side][index] = (a, b, kind)
    for side, source in enumerate((left, right)):
        for index, paragraph in enumerate(source["paragraphs"]):
            a, b, kind = changes[side][index]
            segments = spans(a["text"] if a else "", b["text"] if b else "")[side]
            flags = [changed for text, changed in segments for _ in text]
            offset, content = 0, []
            for text, css in paragraph["runs"]:
                # Split on change boundaries, retaining run formatting.
                start = 0
                while start < len(text):
                    changed = flags[offset+start] if offset+start < len(flags) else False
                    end = start+1
                    while end < len(text) and (flags[offset+end] if offset+end < len(flags) else False) == changed:
                        end += 1
                    color = COLORS[kind] if kind and (changed or kind in ("Moved", "Formatting")) else None
                    style = css + (f";background-color:{color}" if color else "")
                    content.append(f'<span style="{style}">{escape(text[start:end]).replace(chr(10), "<br/>")}</span>')
                    start = end
                offset += len(text)
            style = paragraph["css"]
            if paragraph["page_break"]:
                style += ";page-break-after:always"
            output[side].append(f'<p style="{style}">{"".join(content) or "<br/>"}</p>')
    return ["".join(parts) for parts in output], changes
