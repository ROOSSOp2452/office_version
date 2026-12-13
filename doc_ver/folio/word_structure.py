"""Compare Word properties at content anchors rather than run ordinals."""
from difflib import SequenceMatcher
from io import BytesIO
from docx import Document
from lxml import etree
from .comparison import pairs


def canonical(node):
    return etree.tostring(node, method="c14n").decode() if node is not None else ""


def compare(before, after):
    documents = [Document(BytesIO(data)) if data else None for data in (before, after)]
    left, right = [doc.paragraphs if doc else [] for doc in documents]
    rows = []
    for i, j, moved in pairs([p.text for p in left], [p.text for p in right]):
        if i is None or j is None:
            continue
        a, b = left[i], right[j]
        location = f"Paragraph {i+1} → {j+1}"
        old, new = canonical(a._p.pPr), canonical(b._p.pPr)
        if old != new:
            rows.append(["Modified", "Paragraph formatting", location, old, new])
        def properties(paragraph):
            return [canonical(run._r.rPr) for run in paragraph.runs for _ in run.text]
        old, new = properties(a), properties(b)
        # Ignore run splitting caused by editors. Compare formatting only on
        # unchanged text; inserted words already have a textual change record.
        changes = set()
        for tag, x, y, u, v in SequenceMatcher(None, a.text, b.text, autojunk=False).get_opcodes():
            if tag == "equal":
                for offset in range(y-x):
                    if x+offset < len(old) and u+offset < len(new) and old[x+offset] != new[u+offset]:
                        changes.add((old[x+offset], new[u+offset]))
        for old_style, new_style in sorted(changes):
            rows.append(["Modified", "Run formatting", location, old_style, new_style])
    # Headers and footers have distinct semantic locations, including first/even pages.
    sections = [doc.sections if doc else [] for doc in documents]
    for index in range(max(map(len, sections))):
        for name in ("header", "footer", "first_page_header", "first_page_footer", "even_page_header", "even_page_footer"):
            texts = []
            for items in sections:
                part = getattr(items[index], name) if index < len(items) else None
                texts.append("\n".join(p.text for p in part.paragraphs) if part else "")
            if texts[0] != texts[1]:
                rows.append(["Modified", name.replace("_", " ").title(), f"Section {index+1}", *texts])
    return rows
