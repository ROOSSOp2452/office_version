"""Unified desktop diff for the semantic changes recorded by Folio."""

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtGui import QColor


class DiffTable(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.lines = []

    def show_rows(self, rows):
        lines = []
        for source, (action, kind, location, original, revised) in enumerate(rows):
            old, arrow, new = location.partition(" → ")
            numbered = kind == "Line" and arrow and all(
                part.isdecimal() or part in {"–", "-", "—"} for part in (old, new))
            if not numbered:
                lines.append((source, "", "", "@@", f"{kind} {location}"))
            if action != "Added":
                lines.append((source, old if numbered and old.isdecimal() else "", "", "−", original))
            if action != "Deleted":
                lines.append((source, "", new if numbered and new.isdecimal() else "", "+", revised))
        self.beginResetModel()
        self.rows = rows
        self.lines = lines
        self.endResetModel()

    def rowCount(self, parent=None):
        return len(self.lines)

    def columnCount(self, parent=None):
        return 4

    def data(self, index, role):
        if not index.isValid():
            return
        source, old, new, marker, content = self.lines[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (old, new, marker, content)[col]
        if role == Qt.ItemDataRole.ToolTipRole:
            action, kind, location, *_ = self.rows[source]
            return f"{action} · {kind} {location}"
        if role == Qt.ItemDataRole.TextAlignmentRole:
            horizontal = (Qt.AlignmentFlag.AlignRight if col < 2 else
                          Qt.AlignmentFlag.AlignHCenter if col == 2 else Qt.AlignmentFlag.AlignLeft)
            return horizontal | Qt.AlignmentFlag.AlignTop
        if role == Qt.ItemDataRole.BackgroundRole:
            if marker == "@@":
                return QColor("#ddf4ff")
            if marker == "+":
                return QColor("#ccffd8" if col < 2 else "#e6ffec")
            return QColor("#ffd7d5" if col < 2 else "#ffebe9")
        if role == Qt.ItemDataRole.ForegroundRole:
            return QColor("#57606a" if col < 2 or marker == "@@" else "#24292f")
