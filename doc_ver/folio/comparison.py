"""Shared semantic matching; coordinates are never used as content identity."""
from collections import defaultdict, deque
from difflib import SequenceMatcher

COLORS = {"Added": "#dafbe1", "Deleted": "#ffebe9", "Modified": "#fff8c5",
          "Moved": "#ddf4ff", "Formatting": "#fbefff"}


def pairs(old, new):
    """Return (old index, new index, moved), including duplicate occurrences.

    Exact anchors precede replacements, so insertions don't cascade. Movement
    is inferred only outside the longest order-preserving subsequence.
    """
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    result, removed, added = [], [], []
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == "equal":
            result.extend((i, c+i-a, False) for i in range(a, b))
        else:
            removed.extend(range(a, b))
            added.extend(range(c, d))
    targets = defaultdict(deque)
    for j in added:
        targets[new[j]].append(j)
    used_old, used_new = set(), set()
    for i in removed:
        if targets[old[i]]:
            j = targets[old[i]].popleft()
            result.append((i, j, True))
            used_old.add(i)
            used_new.add(j)
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == "equal":
            continue
        from itertools import zip_longest
        result.extend((i, j, False) for i, j in zip_longest(
            (i for i in range(a, b) if i not in used_old),
            (j for j in range(c, d) if j not in used_new)))
    return sorted(result, key=lambda p: (p[1] if p[1] is not None else p[0], p[0] is None))


def category(row):
    if row[0] in ("Added", "Deleted", "Moved"):
        return row[0]
    return "Formatting" if "format" in row[1].lower() or "layout" in row[1].lower() else "Modified"
