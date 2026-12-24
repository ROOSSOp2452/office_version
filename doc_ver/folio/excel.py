"""Sparse Excel comparison and lossless OOXML cell patching.

openpyxl is used for interpretation, never to re-save user packages. Structural
edits are atomic: partial application is refused when references could move.
"""
from collections import defaultdict
from copy import deepcopy
from difflib import SequenceMatcher
from io import BytesIO
import posixpath
from zipfile import ZipFile

from lxml import etree
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter, coordinate_to_tuple
from openpyxl.formula.tokenizer import Tokenizer

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
CELL_KINDS = {"Cell", "Cell formatting", "Formula cached result"}


def package(data):
    with ZipFile(BytesIO(bytes(data))) as archive:
        entries = archive.infolist()
        if len(entries) > 4096 or sum(x.file_size for x in entries) > 64 * 1024**2:
            raise ValueError("The expanded Excel package exceeds the supported limit.")
        if len({x.filename for x in entries}) != len(entries):
            raise ValueError("Duplicate Excel package parts.")
        return {x.filename: archive.read(x) for x in entries}


def xml(data):
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    if root.getroottree().docinfo.doctype:
        raise ValueError("Unexpected Excel document type.")
    return root


def sheet_paths(parts):
    rels = {r.get("Id"): posixpath.normpath("xl/" + r.get("Target"))
            if not r.get("Target", "").startswith("/") else r.get("Target")[1:]
            for r in xml(parts["xl/_rels/workbook.xml.rels"])
            if r.get("TargetMode") != "External"}
    return {s.get("name"): rels[s.get(REL + "id")]
            for s in xml(parts["xl/workbook.xml"]).find(NS + "sheets")}


def open_book(data):
    if not data:
        return None
    package(data)  # Bound expansion before the library parses the archive.
    return load_workbook(BytesIO(bytes(data)), data_only=False, keep_links=True)


def style(cell):
    if cell is None:
        return ""
    return repr((str(cell.font), str(cell.fill), str(cell.border),
                 str(cell.alignment), cell.number_format, str(cell.protection)))


def value(cell):
    return "" if cell is None or cell.value is None else str(cell.value)


def cells(sheet):
    return {key: c for key, c in sheet._cells.items()
            if c.value is not None or c.has_style} if sheet is not None else {}


def axis_map(old, new, axis):
    """Anchor inserted/deleted axes on exact sparse content, not coordinates.

    Only infer a shift when dimensions differ and at least one unchanged,
    nonempty anchor exists. Ambiguous replacements remain cell edits.
    """
    a, b = defaultdict(list), defaultdict(list)
    for source, target in ((old, a), (new, b)):
        for pos, cell in sorted(source.items()):
            if cell.value is not None:
                target[pos[axis]].append("<formula>" if cell.data_type == "f" else value(cell))
    end_a = max((p[axis] for p in old), default=0)
    end_b = max((p[axis] for p in new), default=0)
    if max(end_a, end_b) > 100000:
        return {i: i for i in a.keys() | b.keys()}, [], []
    aa = [tuple(a[i]) for i in range(1, end_a + 1)]
    bb = [tuple(b[i]) for i in range(1, end_b + 1)]
    if end_a == end_b:
        # Only unambiguous complete permutations are safe to infer as moves.
        if aa != bb and len(set(aa)) == len(aa) and set(aa) == set(bb) and all(aa):
            positions = {signature: i+1 for i, signature in enumerate(bb)}
            return {i+1: positions[signature] for i, signature in enumerate(aa)}, [], []
        return {i: i for i in a.keys() | b.keys()}, [], []
    matcher = SequenceMatcher(None, aa, bb, autojunk=False)
    if not any(i != j and size and any(aa[i:i+size]) for i, j, size in matcher.get_matching_blocks()):
        return {i: i for i in a.keys() | b.keys()}, [], []
    mapping, removed, added = {}, [], []
    for tag, i, j, k, l in matcher.get_opcodes():
        common = min(j-i, l-k)
        mapping.update({i+n+1: k+n+1 for n in range(common)})
        removed.extend(range(i+common+1, j+1))
        added.extend(range(k+common+1, l+1))
    return mapping, removed, added


def compare(before, after):
    books = [open_book(data) for data in (before, after)]
    try:
        left, right = ({s.title: s for s in b.worksheets} if b else {} for b in books)
        rows = []
        def add(kind, loc, a, b, action="Modified"):
            rows.append([action, kind, loc, str(a), str(b)])
        # A rename must have a unique content match, never an ordinal guess.
        aliases = {}
        missing, extra = left.keys() - right.keys(), right.keys() - left.keys()
        def signature(s):
            return tuple((p, value(c), style(c)) for p, c in sorted(cells(s).items()))
        for name in missing:
            matches = [n for n in extra if signature(left[name]) == signature(right[n])]
            if len(matches) == 1 and sum(signature(left[m]) == signature(right[matches[0]]) for m in missing) == 1:
                aliases[name] = matches[0]
        for old_name, new_name in aliases.items():
            add("Worksheet name", new_name, old_name, new_name)
        old_order = [aliases.get(n, n) for n in left]
        if set(old_order) == set(right) and old_order != list(right):
            add("Worksheet order", "Workbook", " | ".join(old_order), " | ".join(right))
        pairs = [(n, aliases.get(n, n)) for n in left]
        pairs += [(None, n) for n in right if n not in old_order]
        for old_name, name in pairs:
            a, b = left.get(old_name), right.get(name)
            if a is None or b is None:
                add("Worksheet", name, old_name if a else "", name if b else "", "Added" if b else "Deleted")
            ac, bc = cells(a), cells(b)
            rm, dr, ar = axis_map(ac, bc, 0) if a and b else ({}, [], [])
            cm, dc, cc = axis_map(ac, bc, 1) if a and b else ({}, [], [])
            from .comparison import pairs
            for kind, mapping, removed, added in (("Row", rm, dr, ar), ("Column", cm, dc, cc)):
                if not removed and not added and any(i != j for i, j in mapping.items()):
                    order = sorted(mapping)
                    target = sorted(mapping, key=mapping.get)
                    for i, j, moved in pairs(order, target):
                        if moved:
                            old_pos, new_pos = order[i], mapping[order[i]]
                            ref = str(new_pos) if kind == "Row" else get_column_letter(new_pos)
                            add(kind, f"{name}!{ref}", old_pos, new_pos, "Moved")
            for kind, removed, added in (("Row", dr, ar), ("Column", dc, cc)):
                for positions, action in ((removed, "Deleted"), (added, "Added")):
                    for pos in positions:
                        ref = str(pos) if kind == "Row" else get_column_letter(pos)
                        add(kind, f"{name}!{ref}", ref if action == "Deleted" else "", ref if action == "Added" else "", action)
            mapped = {(rm.get(r, r), cm.get(c, c)): cell for (r, c), cell in ac.items() if r not in dr and c not in dc}
            for pos in sorted(mapped.keys() | bc.keys()):
                if pos[0] in ar or pos[1] in cc:
                    continue
                x, y = mapped.get(pos), bc.get(pos)
                loc = f"{name}!{get_column_letter(pos[1])}{pos[0]}"
                old_value = value(x)
                if (dr or ar or dc or cc) and x is not None and y is not None and x.data_type == y.data_type == "f":
                    from openpyxl.formula.translate import Translator, TranslatorError
                    try:
                        translated = Translator(old_value, origin=x.coordinate).translate_formula(y.coordinate)
                        if translated == value(y):
                            old_value = translated
                    except (TranslatorError, ValueError):
                        pass
                if old_value != value(y) or (x and y and x.data_type != y.data_type):
                    add("Cell", loc, value(x), value(y), "Added" if x is None or x.value is None else "Deleted" if y is None or y.value is None else "Modified")
                if (x and y and style(x) != style(y)) or (x is None and y is not None and y.has_style) or (y is None and x is not None and x.has_style):
                    add("Cell formatting", loc, style(x), style(y))
            if a and b:
                for kind, av, bv in (("Merged cells", str(a.merged_cells), str(b.merged_cells)),
                                     ("Worksheet state", a.sheet_state, b.sheet_state)):
                    if av != bv:
                        add(kind, name, av, bv)
                for kind, av, bv in (("Row layout", a.row_dimensions, b.row_dimensions),
                                     ("Column layout", a.column_dimensions, b.column_dimensions)):
                    for key in av.keys() | bv.keys():
                        x = dict(av[key]) if key in av else {}
                        y = dict(bv[key]) if key in bv else {}
                        if x != y:
                            add(kind, f"{name}!{key}", x, y)
        if before and after:
            pa, pb = package(before), package(after)
            # Surface unsupported and non-cell changes instead of pretending they
            # disappeared. Their original bytes remain available for full staging.
            known = set(sheet_paths(pa).values()) | set(sheet_paths(pb).values())
            known |= {"xl/workbook.xml", "xl/_rels/workbook.xml.rels", "xl/styles.xml",
                      "xl/sharedStrings.xml", "docProps/core.xml", "docProps/app.xml", "[Content_Types].xml"}
            old_sheets, new_sheets = sheet_paths(pa), sheet_paths(pb)

            def formula_records(parts, sheet_name, part_name):
                if part_name not in parts:
                    return {}
                root = xml(parts[part_name])
                result = {}
                for cell in root.iter(NS + "c"):
                    formula = cell.find(NS + "f")
                    if formula is None:
                        continue
                    cached = cell.find(NS + "v")
                    result[cell.get("r", "")] = (
                        formula.text or "", tuple(sorted(formula.attrib.items())),
                        cached.text if cached is not None else "", cell.get("t", ""))
                return result

            for sheet_name in old_sheets.keys() & new_sheets.keys():
                old_formulas = formula_records(pa, sheet_name, old_sheets[sheet_name])
                new_formulas = formula_records(pb, sheet_name, new_sheets[sheet_name])
                for ref in sorted(old_formulas.keys() | new_formulas.keys()):
                    old_formula = old_formulas.get(ref)
                    new_formula = new_formulas.get(ref)
                    location = f"{sheet_name}!{ref}"
                    if (old_formula is not None and new_formula is not None
                            and old_formula[:2] == new_formula[:2] and old_formula[2:] != new_formula[2:]):
                        add("Formula cached result", location, f"{old_formula[2]} ({old_formula[3]})",
                            f"{new_formula[2]} ({new_formula[3]})")
            from hashlib import sha256
            for part in sorted(pa.keys() | pb.keys()):
                if part not in known and pa.get(part) != pb.get(part):
                    add("Package part", part, sha256(pa.get(part, b"")).hexdigest(), sha256(pb.get(part, b"")).hexdigest())
            for part in set(sheet_paths(pa).values()) & set(sheet_paths(pb).values()):
                def extras(data):
                    root = xml(data)
                    for child in list(root):
                        if child.tag in {NS + t for t in ("sheetData", "dimension", "cols", "mergeCells")}:
                            root.remove(child)
                    return etree.tostring(root, method="c14n")
                if extras(pa[part]) != extras(pb[part]):
                    add("Worksheet features", part, "Previous worksheet properties", "Changed worksheet properties")
            def workbook_extras(data):
                root = xml(data)
                for child in list(root):
                    if child.tag in {NS + "sheets", NS + "calcPr"}:
                        root.remove(child)
                return etree.tostring(root, method="c14n")
            if workbook_extras(pa["xl/workbook.xml"]) != workbook_extras(pb["xl/workbook.xml"]):
                add("Workbook properties", "Workbook", "Previous workbook properties", "Changed workbook properties")
        return rows
    finally:
        for b in books:
            if b:
                b.close()


def write_package(original, replacements):
    output = BytesIO()
    with ZipFile(BytesIO(bytes(original))) as source, ZipFile(output, "w") as dest:
        for item in source.infolist():
            dest.writestr(item, replacements.get(item.filename, source.read(item)))
    return output.getvalue()


class Styles:
    """Import style records with workbook-local indexes remapped, without re-saving."""
    def __init__(self, old, new):
        self.old, self.new = xml(old), xml(new)
        self.cache = {}

    def import_index(self, section, index):
        key = section, index
        if key in self.cache:
            return self.cache[key]
        source = self.new.find(NS + section)
        dest = self.old.find(NS + section)
        record = deepcopy(source[index])
        if section in ("cellXfs", "cellStyleXfs"):
            for attr, group in (("fontId", "fonts"), ("fillId", "fills"), ("borderId", "borders")):
                if attr in record.attrib:
                    record.set(attr, str(self.import_index(group, int(record.get(attr)))))
            if section == "cellXfs" and "xfId" in record.attrib:
                record.set("xfId", str(self.import_index("cellStyleXfs", int(record.get("xfId")))))
            fmt = int(record.get("numFmtId", "0"))
            if fmt >= 164:
                formats = self.new.find(NS + "numFmts")
                original = next(n for n in formats if int(n.get("numFmtId")) == fmt)
                target = self.old.find(NS + "numFmts")
                if target is None:
                    target = etree.Element(NS + "numFmts", count="0")
                    self.old.insert(0, target)
                found = next((n for n in target if n.get("formatCode") == original.get("formatCode")), None)
                if found is None:
                    found = deepcopy(original)
                    found.set("numFmtId", str(max([163] + [int(n.get("numFmtId")) for n in target]) + 1))
                    target.append(found)
                    target.set("count", str(len(target)))
                record.set("numFmtId", found.get("numFmtId"))
        serial = etree.tostring(record, method="c14n")
        result = next((i for i, n in enumerate(dest) if etree.tostring(n, method="c14n") == serial), None)
        if result is None:
            result = len(dest)
            dest.append(record)
            dest.set("count", str(len(dest)))
        self.cache[key] = result
        return result


def select(before, after, selected):
    """Apply reviewed diff tuples to the base; preserve every unrelated ZIP part."""
    changes = {tuple(r) for r in compare(before, after)}
    selected = {tuple(r) for r in selected}
    if not selected or not selected <= changes:
        raise ValueError("The selected Excel changes are stale. Refresh the comparison.")
    if selected == changes:
        return bytes(after) if after else None
    if not before or not after or any(r[1] not in CELL_KINDS for r in changes):
        raise ValueError("Structural Excel changes require staging or restoring the complete workbook to keep references safe.")
    a, b = package(before), package(after)
    paths, target = sheet_paths(a), sheet_paths(b)
    if paths != target:
        raise ValueError("Worksheet relationships changed. Select the complete workbook.")
    # Global features can refer to cells: do not silently omit changed dependencies.
    ignored = set(paths.values()) | {"xl/sharedStrings.xml", "docProps/core.xml", "xl/styles.xml", "xl/workbook.xml"}
    for name in a.keys() | b.keys():
        if name not in ignored and a.get(name) != b.get(name):
            raise ValueError(f"Excel dependency {name} changed. Select the complete workbook.")
    shared = xml(b["xl/sharedStrings.xml"]) if "xl/sharedStrings.xml" in b else []
    styles = Styles(a["xl/styles.xml"], b["xl/styles.xml"])
    for section in ("colors", "extLst"):
        def serialized(node):
            return etree.tostring(node) if node is not None else b""
        if serialized(styles.old.find(NS + section)) != serialized(styles.new.find(NS + section)):
            raise ValueError("Workbook color tables or style extensions changed. Select the complete workbook.")
    replacements = {}
    for title, path in paths.items():
        chosen = [r for r in selected if r[2].rsplit("!", 1)[0] == title]
        if not chosen:
            continue
        root, source = xml(a[path]), xml(b[path])
        old_cells = {c.get("r"): c for c in root.iter(NS + "c")}
        new_cells = {c.get("r"): c for c in source.iter(NS + "c")}
        for change in chosen:
            ref = change[2].rsplit("!", 1)[1]
            old, new = old_cells.get(ref), new_cells.get(ref)
            if any(c is not None and c.find(NS + "f") is not None and c.find(NS + "f").attrib for c in (old, new)):
                raise ValueError("Shared or array formulas require the complete workbook.")
            if old is None:
                data = root.find(NS + "sheetData")
                rownum, col = coordinate_to_tuple(ref)
                row = next((r for r in data if int(r.get("r")) == rownum), None)
                if row is None:
                    row = etree.Element(NS + "row", r=str(rownum))
                    data.append(row)
                    data[:] = sorted(data, key=lambda r: int(r.get("r")))
                old = etree.Element(NS + "c", r=ref)
                row.append(old)
                row[:] = sorted(row, key=lambda c: coordinate_to_tuple(c.get("r"))[1])
                old_cells[ref] = old
            if change[1] == "Cell formatting":
                if new is not None and new.get("s"):
                    old.set("s", str(styles.import_index("cellXfs", int(new.get("s")))))
                else:
                    old.attrib.pop("s", None)
                continue
            if change[1] == "Formula cached result":
                if new is not None:
                    if new.get("t"):
                        old.set("t", new.get("t"))
                    else:
                        old.attrib.pop("t", None)
                    cached = old.find(NS + "v")
                    if cached is not None:
                        old.remove(cached)
                    new_cached = new.find(NS + "v")
                    if new_cached is not None:
                        formula = old.find(NS + "f")
                        old.insert(old.index(formula) + 1 if formula is not None else len(old), deepcopy(new_cached))
                continue
            for child in list(old):
                if child.tag in {NS + "v", NS + "f", NS + "is"}:
                    old.remove(child)
            old.attrib.pop("t", None)
            if new is not None:
                if new.find(NS + "f") is not None and "xl/calcChain.xml" in a:
                    raise ValueError("Formula calculation chains require staging the complete workbook.")
                if new.find(NS + "f") is not None:
                    unselected = {r[2] for r in changes - selected if r[1] == "Cell"}
                    # Fail closed on indirect/dynamic references when other inputs
                    # are omitted; simple same-sheet references can be checked.
                    formula = "=" + (new.findtext(NS + "f") or "")
                    if unselected and any(token.value.upper() in ("INDIRECT(", "OFFSET(") for token in Tokenizer(formula).items):
                        raise ValueError("Dynamic formula references require the complete workbook.")
                    for token in Tokenizer(formula).items:
                        if token.subtype == "RANGE" and unselected:
                            from openpyxl.utils import range_boundaries
                            ref_text = token.value.replace("$", "")
                            try:
                                if "!" in ref_text:
                                    title_ref, ref_text = ref_text.rsplit("!", 1)
                                    title_ref = title_ref.strip("'").replace("''", "'")
                                else:
                                    title_ref = title
                                c1, r1, c2, r2 = range_boundaries(ref_text)
                                for omitted in unselected:
                                    title_omitted, cell_ref = omitted.rsplit("!", 1)
                                    r, c = coordinate_to_tuple(cell_ref)
                                    if title_ref == title_omitted and (c1 or 1) <= c <= (c2 or 16384) and (r1 or 1) <= r <= (r2 or 1048576):
                                        raise ValueError("Select the changed formula inputs together with the formula.")
                            except (TypeError, IndexError):
                                raise ValueError("Named or dynamic formula references require the complete workbook.") from None
                if new.get("t") == "s":
                    old.set("t", "inlineStr")
                    inline = etree.SubElement(old, NS + "is")
                    for child in shared[int(new.findtext(NS + "v"))]:
                        inline.append(deepcopy(child))
                else:
                    if new.get("t"):
                        old.set("t", new.get("t"))
                    for child in new:
                        if child.tag in {NS + "v", NS + "f", NS + "is"}:
                            old.append(deepcopy(child))
        dimension = root.find(NS + "dimension")
        if dimension is not None:
            # Let readers derive the used range after additions/deletions.
            root.remove(dimension)
        replacements[path] = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    replacements["xl/styles.xml"] = etree.tostring(styles.old, encoding="UTF-8", xml_declaration=True)
    workbook = xml(a["xl/workbook.xml"])
    calc = workbook.find(NS + "calcPr")
    if calc is None:
        calc = etree.SubElement(workbook, NS + "calcPr")
    calc.set("fullCalcOnLoad", "1")
    calc.set("forceFullCalc", "1")
    replacements["xl/workbook.xml"] = etree.tostring(workbook, encoding="UTF-8", xml_declaration=True)
    return write_package(before, replacements)


def scoped_changes(rows, scope, sheet, ranges=()):
    """Select actual differences to a restore target, not just its commit diff."""
    if scope not in {"Cells", "Rows", "Columns", "Worksheet", "Workbook"}:
        raise ValueError("Invalid Excel selection scope.")
    chosen = []
    for row in rows:
        title, _, ref = row[2].rpartition("!")
        if scope == "Workbook":
            chosen.append(row)
        elif (title or row[2]) == sheet:
            if scope == "Worksheet":
                chosen.append(row)
            elif row[1] in CELL_KINDS:
                r, c = coordinate_to_tuple(ref)
                if any((scope == "Columns" or top <= r-1 <= bottom) and
                       (scope == "Rows" or left <= c-1 <= right) for top, left, bottom, right in ranges):
                    chosen.append(row)
    return chosen


def merge(base, current, incoming, choose=None):
    if current == incoming or base == incoming:
        return current
    if base == current:
        return incoming
    ours, theirs = compare(base, current), compare(base, incoming)
    if any(r[1] not in CELL_KINDS for r in ours + theirs):
        return None
    by_key = {(r[1], r[2]): r for r in ours}
    accepted = []
    for change in theirs:
        other = by_key.get((change[1], change[2]))
        if other and other[4] != change[4]:
            if choose is None or change[1] != "Cell":
                return None
            # Existing conflict UIs use a stable part/index identifier.
            answer = choose(change[2].rsplit("!", 1)[0], change[2].rsplit("!", 1)[1], change[3], other[4], change[4])
            if answer == other[4]:
                continue
            if answer != change[4]:
                try:
                    incoming = replace_value(incoming, change[2], answer)
                except ValueError:
                    return None
        accepted.append(change)
    try:
        # Patch incoming cells into current, using the actual current diff tuples.
        wanted = {(r[1], r[2]) for r in accepted}
        delta = [r for r in compare(current, incoming) if (r[1], r[2]) in wanted]
        return select(current, incoming, delta) if delta else current
    except ValueError:
        return None


def replace_value(data, location, value):
    """Explicit conflict replacement: text, number, boolean or an Excel formula."""
    import re
    parts = package(data)
    title, ref = location.rsplit("!", 1)
    path = sheet_paths(parts)[title]
    root = xml(parts[path])
    cell = next((c for c in root.iter(NS + "c") if c.get("r") == ref), None)
    if cell is None:
        rownum, _ = coordinate_to_tuple(ref)
        sheet_data = root.find(NS + "sheetData")
        row = next((r for r in sheet_data if int(r.get("r")) == rownum), None)
        if row is None:
            row = etree.SubElement(sheet_data, NS + "row", r=str(rownum))
            sheet_data[:] = sorted(sheet_data, key=lambda r: int(r.get("r")))
        cell = etree.SubElement(row, NS + "c", r=ref)
        row[:] = sorted(row, key=lambda c: coordinate_to_tuple(c.get("r"))[1])
    if cell.find(NS + "f") is not None and cell.find(NS + "f").attrib:
        raise ValueError("Resolve shared and array formulas in a spreadsheet editor.")
    for child in list(cell):
        if child.tag in {NS + "f", NS + "v", NS + "is"}:
            cell.remove(child)
    cell.attrib.pop("t", None)
    value = str(value)
    if len(value) > 32767:
        raise ValueError("Excel cell text exceeds 32767 characters.")
    if value.startswith("="):
        etree.SubElement(cell, NS + "f").text = value[1:]
    elif re.fullmatch(r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value):
        etree.SubElement(cell, NS + "v").text = value
    elif value.upper() in ("TRUE", "FALSE"):
        cell.set("t", "b")
        etree.SubElement(cell, NS + "v").text = "1" if value.upper() == "TRUE" else "0"
    else:
        cell.set("t", "inlineStr")
        text = etree.SubElement(etree.SubElement(cell, NS + "is"), NS + "t")
        text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        text.text = value[1:] if value.startswith("'") else value
    return write_package(data, {path: etree.tostring(root, encoding="UTF-8", xml_declaration=True)})


def preview(data):
    """Sparse, JSON-safe layout shared by the native and browser viewers."""
    book = open_book(data)
    if not book:
        return {"sheets": [], "warnings": []}
    parts = package(data)
    warnings = []
    if any(n.startswith(("xl/charts/", "xl/drawings/", "xl/pivot", "xl/externalLinks/")) for n in parts):
        warnings.append("Charts, drawings, pivots and external links are preserved in the file but not rendered.")
    if any(s.conditional_formatting or s.data_validations.count for s in book):
        warnings.append("Conditional formatting and data validation are preserved but not applied by this viewer.")
    cached = load_workbook(BytesIO(bytes(data)), data_only=True)
    result = []
    from openpyxl.styles.colors import COLOR_INDEX
    theme = []
    if book.loaded_theme:
        scheme = xml(book.loaded_theme).find(".//{*}clrScheme")
        if scheme is not None:
            entries = {etree.QName(n).localname: n[0].get("lastClr", n[0].get("val", "000000")) for n in scheme}
            theme = [entries.get(n, "000000") for n in ("lt1", "dk1", "lt2", "dk2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink")]
    def color(c, default):
        if c is None:
            return default
        raw = c.rgb[-6:] if c.type == "rgb" else COLOR_INDEX[c.indexed][-6:] if c.type == "indexed" and c.indexed < len(COLOR_INDEX) else theme[c.theme] if c.type == "theme" and c.theme < len(theme) else None
        if not raw:
            return default
        if c.tint:
            import colorsys
            rgb = [int(raw[i:i+2], 16)/255 for i in (0, 2, 4)]
            h, l, s = colorsys.rgb_to_hls(*rgb)
            l = l*(1+c.tint) if c.tint < 0 else l*(1-c.tint)+c.tint
            raw = ''.join(f'{round(v*255):02x}' for v in colorsys.hls_to_rgb(h, l, s))
        return "#" + raw
    try:
        for sheet in book:
            payload = {"name": sheet.title, "rows": max(sheet.max_row, 30), "columns": max(sheet.max_column, 12),
                       "cells": {}, "heights": {}, "widths": {}, "merges": [str(r) for r in sheet.merged_cells]}
            for key, dim in sheet.row_dimensions.items():
                payload["heights"][str(key)] = 0 if dim.hidden else (dim.height or 15) * 4 / 3
            for key, dim in sheet.column_dimensions.items():
                for index in range(dim.min or 1, (dim.max or dim.min or 1) + 1):
                    payload["widths"][str(index)] = 0 if dim.hidden else (dim.width or 13) * 7 + 5
            for pos, c in cells(sheet).items():
                raw = cached[sheet.title].cell(*pos).value if c.data_type == "f" else c.value
                display = "" if raw is None else str(raw)
                fmt = c.number_format
                if isinstance(raw, (float, int)) and not isinstance(raw, bool):
                    if "%" in fmt:
                        display = f"{raw:.0%}" if "." not in fmt else f"{raw:.2%}"
                    elif fmt in ("0.00", "#,##0.00", "#,##0"):
                        display = format(raw, ",.0f" if fmt == "#,##0" else ",.2f" if "," in fmt else ".2f")
                payload["cells"][c.coordinate] = {"value": display, "raw": value(c), "formula": value(c) if c.data_type == "f" else "",
                    "format": fmt, "font": c.font.name or "Calibri", "size": c.font.sz or 11,
                    "bold": bool(c.font.b), "italic": bool(c.font.i), "underline": c.font.u, "color": color(c.font.color, "#24292f"),
                    "background": color(c.fill.fgColor, "#ffffff") if c.fill.patternType == "solid" else "#ffffff",
                    "align": c.alignment.horizontal or ("right" if isinstance(raw, (int, float)) else "left"),
                    "vertical": c.alignment.vertical or "bottom", "wrap": bool(c.alignment.wrap_text),
                    "borders": {edge: {"style": getattr(c.border, edge).style, "color": color(getattr(c.border, edge).color, "#24292f")}
                                for edge in ("left", "right", "top", "bottom") if getattr(c.border, edge) and getattr(c.border, edge).style}}
            result.append(payload)
        return {"sheets": result, "warnings": warnings + ["Formula results use saved Excel caches; formulas are not recalculated. Custom number formats may be shown as raw values."]}
    finally:
        book.close()
        cached.close()
