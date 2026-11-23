from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtGui import QColor


class DiffTable(QAbstractTableModel):
    """Let Qt request visible cells on demand even for large document diffs."""
    headers = ("Change", "Location", "Original", "Revised")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def show_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return len(self.rows)

    def columnCount(self, parent=None):
        return 4

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]

    def data(self, index, role):
        if not index.isValid():
            return
        action, kind, loc, original, revised = self.rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return (action, f"{kind} {loc}", original, revised)[index.column()]
        if role == Qt.ItemDataRole.BackgroundRole:
            return QColor({"Added":"#e0f3e8","Deleted":"#fce7e5"}.get(action,"#eef1f5"))
        if role == Qt.ItemDataRole.ForegroundRole:
            return QColor("#222e3c")
