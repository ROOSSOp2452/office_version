"""Escaped, token-aware rendering shared by document comparison views."""
from difflib import SequenceMatcher
from html import escape
import re


def spans(before, after, characters=False):
    """Return (text, changed) spans, retaining all unchanged whitespace."""
    tokenize = list if characters else lambda s: re.findall(r"\w+|\s+|[^\w\s]", s)
    old, new = tokenize(before), tokenize(after)
    left, right = [], []
    for tag, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if a < b:
            left.append(("".join(old[a:b]), tag != "equal"))
        if c < d:
            right.append(("".join(new[c:d]), tag != "equal"))
    return left, right


def html_diff(before, after, revised=False, characters=False, foreground="#24292f"):
    pieces = spans(before, after, characters)[int(revised)]
    color = "#acf2bd" if revised else "#ffb8b0"
    return f'<span style="white-space:pre-wrap;color:{foreground}">' + "".join(
        f'<span style="background-color:{color}">{escape(text)}</span>' if changed else escape(text)
        for text, changed in pieces
    ) + '</span>'
