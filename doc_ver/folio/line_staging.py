"""Build a Word snapshot from reviewed body-text changes and the previous snapshot."""

from difflib import SequenceMatcher
from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn


def stage_lines(before, pending, selected):
    document = Document(BytesIO(before)) if before else Document()
    paragraphs = document.paragraphs
    old = [p.text for p in paragraphs]
    # Locations in the diff count manual line breaks as well as paragraphs.
    owners = [p for p in paragraphs for _ in p.text.split("\n")]
    lines = [line for paragraph in old for line in paragraph.split("\n")]
    changes = [tuple(row) for row in pending if row[1] == "Line"]
    if not selected or not selected <= set(changes):
        raise ValueError("The selected lines changed. Review the document again.")
    removed, inserted = {}, {}
    for row in changes:
        left, right = row[2].split(" → ")
        if left.isdecimal():
            removed[int(left) - 1] = row
        if right.isdecimal():
            inserted[int(right) - 1] = row
    # Map revised positions to their original anchors, including replacements.
    unchanged = iter(i for i in range(len(lines)) if i not in removed)
    anchors = {}
    pos = len(lines)
    revised_size = len(lines) - len(removed) + len(inserted)
    for j in range(revised_size):
        row = inserted.get(j)
        if row is None:
            anchors[j] = next(unchanged)
        elif row[0] == "Modified":
            anchors[j] = int(row[2].split(" → ")[0]) - 1
    additions = []
    for j in reversed(range(revised_size)):
        if j in anchors:
            pos = anchors[j]
        elif inserted[j] in selected:
            additions.append((pos, inserted[j][4]))

    for anchor, value in reversed(additions):
        if anchor == len(lines):
            document.add_paragraph(value)
        else:
            paragraph = owners[anchor]
            if anchor and owners[anchor-1] is paragraph:
                raise ValueError("Select the whole document to insert within a manual line break.")
            paragraph.insert_paragraph_before(value)

    for i, row in sorted(removed.items(), reverse=True):
        if row not in selected:
            continue
        paragraph = owners[i]
        # Do not remove fields, drawings, bookmarks or section breaks incidentally.
        if (any(child.tag not in {qn("w:r"), qn("w:pPr")} for child in paragraph._p)
                or paragraph._p.xpath(".//w:sectPr")
                or any(child.tag not in {qn("w:rPr"), qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr")}
                       for run in paragraph.runs for child in run._r)):
            raise ValueError("This line contains embedded Word elements. Select the whole document to include it.")
        parts = paragraph.text.split("\n")
        local = i
        while local and owners[local-1] is paragraph:
            local -= 1
        offset = i - local
        if row[0] == "Modified":
            parts[offset] = row[4]
        else:
            del parts[offset]
        if not parts:
            paragraph._p.getparent().remove(paragraph._p)
            continue
        # Retain the formatting of unchanged characters across Word runs.
        runs = paragraph.runs or [paragraph.add_run()]
        original = paragraph.text
        revised = "\n".join(parts)
        owners_by_char = [k for k, run in enumerate(runs) for _ in run.text]
        texts = [""] * len(runs)
        for tag, a, b, c, d in SequenceMatcher(None, original, revised, autojunk=False).get_opcodes():
            if tag == "equal":
                for ix in range(a, b):
                    texts[owners_by_char[ix]] += original[ix]
            elif c < d:
                run_index = owners_by_char[min(a, len(original)-1)] if original else 0
                texts[run_index] += revised[c:d]
        for run, content in zip(runs, texts):
            if run.text != content:
                run.text = content

    output = BytesIO()
    if before:
        # Keep all unrelated package parts byte-for-byte, including unsupported Office extensions.
        with ZipFile(BytesIO(before)) as base, ZipFile(output, "w") as staged:
            for item in base.infolist():
                data = document.part.blob if item.filename == str(document.part.partname)[1:] else base.read(item)
                staged.writestr(item, data)
    else:
        document.save(output)
    return output.getvalue()
