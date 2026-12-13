"""Slide identity and element comparison, independent of the desktop toolkit."""
from hashlib import sha256
from io import BytesIO
from lxml import etree
from pptx import Presentation
from .excel import package
from .comparison import pairs


def canonical(element):
    return etree.tostring(element, method="c14n").decode() if element is not None else ""


def parse(data):
    if not data:
        return {"slides": [], "width": 960, "height": 540, "parts": {}}
    parts = package(data)
    deck = Presentation(BytesIO(data))
    slides = []
    for slide in deck.slides:
        elements = []
        for shape in slide.shapes:
            text = shape.text if shape.has_text_frame else ""
            if shape.has_table:
                text = "\n".join(" | ".join(c.text for c in row.cells) for row in shape.table.rows)
            image = shape.image.blob if shape.shape_type == 13 else None
            # Text is compared separately from run properties and geometry.
            root = etree.fromstring(etree.tostring(shape._element))
            for node in root.iter():
                if etree.QName(node).localname == "t":
                    node.text = ""
            text_format = "|".join(canonical(n) for n in root.iter() if etree.QName(n).localname in ("rPr", "defRPr", "pPr", "bodyPr"))
            for node in list(root.iter()):
                if etree.QName(node).localname in ("txBody", "xfrm") and node.getparent() is not None:
                    node.getparent().remove(node)
            elements.append(dict(id=shape.shape_id, name=shape.name, text=text,
                x=shape.left/9525, y=shape.top/9525, width=shape.width/9525,
                height=shape.height/9525, rotation=shape.rotation, image=image,
                formatting=text_format, properties=canonical(root), kind="Image" if image else "Table" if shape.has_table else "Text" if shape.has_text_frame else "Shape"))
        notes = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide and slide.notes_slide.notes_text_frame else ""
        slides.append(dict(id=slide.slide_id, elements=elements, notes=notes,
            layout=str(slide.slide_layout.part.partname),
            background=canonical(slide._element.find("{*}cSld/{*}bg")),
            transition=canonical(slide._element.find("{*}transition")),
            animation=canonical(slide._element.find("{*}timing"))))
    return dict(slides=slides, width=deck.slide_width/9525, height=deck.slide_height/9525, parts=parts)


def fingerprint(slide):
    return tuple((e["text"], sha256(e["image"] or b"").hexdigest(), e["kind"]) for e in slide["elements"])


def match(left, right):
    # Unique content takes precedence when an editor regenerates slide IDs.
    from collections import Counter
    old, new = [fingerprint(s) for s in left], [fingerprint(s) for s in right]
    ac, bc = Counter(old), Counter(new)
    positions = {value: i for i, value in enumerate(old) if ac[value] == 1}
    mapping = {j: positions[value] for j, value in enumerate(new)
               if value in positions and bc[value] == 1}
    used = set(mapping.values())
    ids = {s["id"]: i for i, s in enumerate(left) if i not in used}
    for j, slide in enumerate(right):
        if j not in mapping and slide["id"] in ids:
            mapping[j] = ids.pop(slide["id"])
    used = set(mapping.values())
    # Match duplicate content one occurrence at a time, without guessing at
    # unrelated replacements when no persistent identity survives.
    for j, value in enumerate(new):
        if j not in mapping:
            i = next((i for i, signature in enumerate(old) if signature == value and i not in used), None)
            if i is not None:
                mapping[j] = i
                used.add(i)
    order = [mapping[j] for j in sorted(mapping)]
    stable = sorted(order)
    moved = {stable[i] for i, j, move in pairs(stable, order) if move}
    result = [(mapping.get(j), j, mapping.get(j) in moved) for j in range(len(right))]
    result.extend((i, None, False) for i in range(len(left)) if i not in mapping.values())
    return result


def compare(before, after, parsed=None):
    a, b = parsed if parsed is not None else (parse(before), parse(after))
    rows = []
    def add(kind, loc, old, new, action="Modified"):
        if old != new or action == "Moved":
            rows.append([action, kind, loc, str(old), str(new)])
    for i, j, moved in match(a["slides"], b["slides"]):
        left = a["slides"][i] if i is not None else None
        right = b["slides"][j] if j is not None else None
        number = j+1 if j is not None else i+1
        loc = f"Slide {number}"
        if left is None or right is None:
            add("Slide", loc, "" if left is None else str(i+1), "" if right is None else str(j+1), "Added" if left is None else "Deleted")
            if left is None and any(fingerprint(s) == fingerprint(right) for s in a["slides"]):
                add("Slide duplicate", loc, "", "Copy of existing slide", "Added")
        if moved:
            add("Slide order", loc, i+1, j+1, "Moved")
        for key, label in (("notes", "Speaker notes"), ("layout", "Slide layout"),
                           ("background", "Slide background"), ("transition", "Transition"), ("animation", "Animation")):
            add(label, loc, left.get(key, "") if left else "", right.get(key, "") if right else "")
        old = {e["id"]: e for e in left["elements"]} if left else {}
        new = {e["id"]: e for e in right["elements"]} if right else {}
        for key in sorted(old.keys() | new.keys()):
            x, y = old.get(key), new.get(key)
            where = f"{loc}, shape {key}"
            if x is None or y is None:
                add("Shape", where, x["name"] if x else "", y["name"] if y else "", "Deleted" if y is None else "Added")
            add("Text", where, x["text"] if x else "", y["text"] if y else "",
                "Added" if x is None else "Deleted" if y is None else "Modified")
            if x and y:
                for prop, kind in (("formatting", "Text formatting"), ("properties", "Shape properties"), ("rotation", "Rotation")):
                    add(kind, where, x[prop], y[prop])
                bounds = lambda e: tuple(e[k] for k in ("x", "y", "width", "height"))
                add("Shape geometry", where, bounds(x), bounds(y))
                add("Image", where, sha256(x["image"] or b"").hexdigest(), sha256(y["image"] or b"").hexdigest())
    if (a["width"], a["height"]) != (b["width"], b["height"]) and before and after:
        add("Slide size", "Presentation", (a["width"], a["height"]), (b["width"], b["height"]))
    # Keep unknown drawings, charts, masters and extension changes visible.
    for name in sorted(a["parts"].keys() | b["parts"].keys()):
        if a["parts"].get(name) != b["parts"].get(name):
            if name.startswith("docProps/"):
                continue
            add("Package part", name, sha256(a["parts"].get(name, b"")).hexdigest(), sha256(b["parts"].get(name, b"")).hexdigest())
    return rows
