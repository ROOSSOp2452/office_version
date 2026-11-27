from collections import defaultdict, deque
from difflib import SequenceMatcher
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

from docx import Document


def extract(data):
    if data is None:
        return [], [], []
    with ZipFile(BytesIO(data)) as package:
        if len(package.infolist())>4096 or sum(part.file_size for part in package.infolist())>64*1024**2:
            raise ValueError("The Office package exceeds the expanded document limit.")
        bad = package.testzip()
        if bad:
            raise ValueError(f"Damaged DOCX part: {bad}")
        images = [(name, sha256(package.read(name)).hexdigest()) for name in sorted(package.namelist())
                  if name.startswith("word/media/")]
    document = Document(BytesIO(data))
    lines = [line for paragraph in document.paragraphs for line in paragraph.text.split("\n")]
    tables = ["\n".join(" | ".join(cell.text for cell in row.cells) for row in table.rows)
              for table in document.tables]
    return lines, tables, images


def compare(before, after):
    result = []
    for kind, old, new in zip(("Line", "Table", "Image"), extract(before), extract(after)):
        if kind == "Image":
            left, right = dict(old), dict(new)
            for name in sorted(left.keys() | right.keys()):
                a, b = left.get(name, ""), right.get(name, "")
                if a != b:
                    action = "Modified" if a and b else "Added" if b else "Deleted"
                    result.append([action, kind, name, a, b])
            continue
        unmatched_old, unmatched_new = [], []
        opcodes = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
        for tag, a, b, c, d in opcodes:
            if tag != "equal":
                unmatched_old.extend(range(a, b))
                unmatched_new.extend(range(c, d))
        targets = defaultdict(deque)
        for j in unmatched_new:
            targets[new[j]].append(j)
        moved_old, moved_new = set(), set()
        for i in unmatched_old:
            if targets[old[i]]:
                j = targets[old[i]].popleft()
                moved_old.add(i)
                moved_new.add(j)
                result.append(["Moved", kind, f"{i+1} → {j+1}", old[i], new[j]])
        for tag, a, b, c, d in opcodes:
            if tag == "equal":
                continue
            from itertools import zip_longest
            for i, j in zip_longest((i for i in range(a,b) if i not in moved_old),
                                    (j for j in range(c,d) if j not in moved_new)):
                action = "Added" if i is None else "Deleted" if j is None else "Modified"
                loc = f"{i+1 if i is not None else '–'} → {j+1 if j is not None else '–'}"
                result.append([action, kind, loc, old[i] if i is not None else "", new[j] if j is not None else ""])
    return result
