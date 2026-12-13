from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile
from lxml import etree
from difflib import SequenceMatcher


def xml(data):
    node = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if node.getroottree().docinfo.doctype:
        raise ValueError("Unexpected document type")
    return node


def merge_text(base, current, incoming):
    """Merge disjoint edits in a single run, failing closed on overlap."""
    if current == incoming or incoming == base:
        return current
    if current == base:
        return incoming
    if None in (base, current, incoming):
        return None
    def edits(value):
        return [(a, b, value[c:d]) for tag, a, b, c, d in
                SequenceMatcher(None, base, value, autojunk=False).get_opcodes() if tag != 'equal']
    ours, theirs = edits(current), edits(incoming)
    for a, b, text in ours:
        for c, d, other in theirs:
            if (a, b, text) == (c, d, other):
                continue
            if max(a, c) < min(b, d) or (a == b and c <= a <= d) or (c == d and a <= c <= b):
                return None
    result = base
    for a, b, text in sorted(set(ours + theirs), reverse=True):
        result = result[:a] + text + result[b:]
    return result


def merge_package(path, base, current, incoming, choose=None):
    """Merge independent text edits only when the package structure stays identical."""

    if path.lower().endswith((".xlsx", ".xlsm")):
        from .excel import merge
        return merge(base, current, incoming, choose)
    prefix = {
        "docx": ("word/document.xml",),
        "pptx": ("ppt/slides/slide",),
        "xlsx": ("xl/worksheets/sheet",),
    }.get(path.rsplit(".", 1)[-1].lower(), ())
    output = BytesIO()
    with ZipFile(BytesIO(base)) as a, ZipFile(BytesIO(current)) as b, ZipFile(BytesIO(incoming)) as c:
        if set(a.namelist()) != set(b.namelist()) or set(a.namelist()) != set(c.namelist()):
            return None
        with ZipFile(output, "w") as dest:
            for item in b.infolist():
                name = item.filename
                old, ours, theirs = (z.read(name) for z in (a, b, c))
                if ours == theirs or old == theirs:
                    data = ours
                elif name.startswith(prefix) and name.endswith(".xml"):
                    roots = [xml(data) for data in (old, ours, theirs)]
                    tags = {
                        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t",
                        "{http://schemas.openxmlformats.org/drawingml/2006/main}t",
                        "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t",
                    }
                    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

                    def editable(node):
                        if node.tag in tags:
                            return True
                        if node.tag == ns + "v":
                            cell = node.getparent()
                            return (
                                cell.tag == ns + "c"
                                and cell.get("t", "n") in ("n", "b")
                                and cell.find(ns + "f") is None
                            )
                        if node.tag == ns + "f":
                            cached = node.getparent().find(ns + "v")
                            return not node.attrib and (cached is None or not cached.text)
                        return False

                    skeletons = [deepcopy(r) for r in roots]
                    for tree in skeletons:
                        for node in tree.iter():
                            if editable(node):
                                node.text = ""
                    if len({etree.tostring(t, method="c14n") for t in skeletons}) != 1:
                        return None
                    for index, (x, y, z) in enumerate(zip(*(r.iter() for r in roots)), 1):
                        if editable(y) and x.text != z.text:
                            if y.text not in (x.text, z.text):
                                merged = merge_text(x.text, y.text, z.text)
                                if merged is not None:
                                    y.text = merged
                                elif choose is None:
                                    return None
                                else:
                                    y.text = choose(name, index, x.text, y.text, z.text)
                            else:
                                y.text = z.text
                    data = etree.tostring(roots[1], encoding="UTF-8", xml_declaration=True)
                else:
                    return None
                dest.writestr(item, data)
    return output.getvalue()
