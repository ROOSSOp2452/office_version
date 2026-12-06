"""Unified desktop diff for the semantic changes recorded by Doc-Ver."""

from PySide6.QtCore import QAbstractTableModel, Qt, Signal
from PySide6.QtGui import QColor


class DiffTable(QAbstractTableModel):
    dark = False
    lineToggled = Signal(object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.lines = []
        self.checked = None

    def show_rows(self, rows, checked=None):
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
        self.checked = checked
        self.lines = lines
        self.endResetModel()

    def rowCount(self, parent=None):
        return len(self.lines)

    def columnCount(self, parent=None):
        return 4

    def checkable(self, index):
        if self.checked is None or not index.isValid() or index.column() != 0:
            return False
        source, _, _, marker, _ = self.lines[index.row()]
        action, kind, *_ = self.rows[source]
        return kind == "Line" and (marker == "+" or action == "Deleted")

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsUserCheckable if self.checkable(index) else flags

    def setData(self, index, value, role):
        if role != Qt.ItemDataRole.CheckStateRole or not self.checkable(index):
            return False
        row = self.rows[self.lines[index.row()][0]]
        self.lineToggled.emit(tuple(row), Qt.CheckState(value) == Qt.CheckState.Checked)
        return True

    def data(self, index, role):
        if not index.isValid():
            return
        source, old, new, marker, content = self.lines[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and self.checkable(index):
            return Qt.CheckState.Checked if tuple(self.rows[source]) in self.checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            return (old, new, marker, content)[col]
        if role == Qt.ItemDataRole.ToolTipRole:
            if self.checkable(index):
                return "Include this text change in the commit. Select the file to include all document changes."
            action, kind, location, *_ = self.rows[source]
            return f"{action} · {kind} {location}"
        if role == Qt.ItemDataRole.TextAlignmentRole:
            horizontal = (Qt.AlignmentFlag.AlignRight if col < 2 else
                          Qt.AlignmentFlag.AlignHCenter if col == 2 else Qt.AlignmentFlag.AlignLeft)
            return horizontal | Qt.AlignmentFlag.AlignTop
        if role == Qt.ItemDataRole.BackgroundRole:
            if self.dark:
                return QColor("#161b22" if col == 3 and marker != "@@" else "#30363d")
            if col == 3 and marker != "@@":
                return QColor("#ffffff")
            if marker == "@@":
                return QColor("#ddf4ff")
            if marker == "+":
                return QColor("#ccffd8" if col < 2 else "#e6ffec")
            return QColor("#ffd7d5" if col < 2 else "#ffebe9")
        if role == Qt.ItemDataRole.ForegroundRole:
            if self.dark:
                return QColor("#c9d1d9")
            return QColor("#57606a" if col < 2 or marker == "@@" else "#24292f")
