"""Virtual native spreadsheet comparison (only visible indexes are painted)."""
from PySide6.QtCore import QAbstractTableModel, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPen, QTextDocument
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableView,
                              QTabBar, QLabel, QPushButton, QComboBox, QSplitter,
                              QStyledItemDelegate, QStyleOptionViewItem, QStyle)
from openpyxl.utils import get_column_letter, range_boundaries, coordinate_to_tuple
from .excel import preview

COLORS = {"Added": "#dafbe1", "Deleted": "#ffebe9", "Modified": "#fff8c5",
          "Cell formatting": "#ddf4ff", "Conflict": "#fbefff"}


class CellDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        model = index.model()
        ref = f"{get_column_letter(index.column()+1)}{index.row()+1}"
        cell = model.sheet["cells"].get(ref, {})
        change = model.changes.get(ref)
        if change and change[1] == "Cell" and change[0] == "Modified" and not cell.get("formula") and cell.get("raw", "") not in ("",) and not cell.get("raw", "").replace('.', '', 1).isdigit():
            from .text_diff import html_diff
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            opt.text = ""
            opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
            document = QTextDocument()
            document.setDefaultFont(model.data(index, Qt.ItemDataRole.FontRole))
            document.setHtml(html_diff(change[3], change[4], cell.get("raw") == change[4]))
            document.setTextWidth(option.rect.width()-4)
            painter.save()
            painter.setClipRect(option.rect)
            painter.translate(option.rect.left()+2, option.rect.top())
            document.drawContents(painter)
            painter.restore()
        else:
            super().paint(painter, option, index)
        painter.save()
        rect = option.rect.adjusted(0, 0, -1, -1)
        points = {"top": (rect.topLeft(), rect.topRight()), "bottom": (rect.bottomLeft(), rect.bottomRight()),
                  "left": (rect.topLeft(), rect.bottomLeft()), "right": (rect.topRight(), rect.bottomRight())}
        for edge, border in cell.get("borders", {}).items():
            pen = QPen(QColor(border["color"]), 3 if border["style"] == "thick" else 2 if border["style"] == "medium" else 1)
            if "dash" in border["style"].lower():
                pen.setStyle(Qt.PenStyle.DashLine)
            elif border["style"] == "dotted":
                pen.setStyle(Qt.PenStyle.DotLine)
            painter.setPen(pen)
            painter.drawLine(*points[edge])
        painter.restore()


class SheetModel(QAbstractTableModel):
    def __init__(self, sheet, changes, parent=None):
        super().__init__(parent)
        self.sheet = sheet
        self.changes = {r[2].rsplit("!", 1)[1]: r for r in sorted(changes, key=lambda r: r[1] == "Cell")
                        if "!" in r[2] and r[2].rsplit("!", 1)[0] == sheet["name"]}

    def rowCount(self, parent=None):
        return self.sheet["rows"]

    def columnCount(self, parent=None):
        return self.sheet["columns"]

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            return get_column_letter(section + 1) if orientation == Qt.Orientation.Horizontal else str(section + 1)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        ref = f"{get_column_letter(index.column()+1)}{index.row()+1}"
        cell = self.sheet["cells"].get(ref, {})
        change = self.changes.get(ref) or self.changes.get(str(index.row()+1)) or self.changes.get(get_column_letter(index.column()+1))
        if role == Qt.ItemDataRole.DisplayRole:
            return cell.get("value", "") or (change[3] if change and change[0] == "Deleted" and change[1] == "Cell" else "")
        if role == Qt.ItemDataRole.ToolTipRole:
            return cell.get("formula") or cell.get("raw", "")
        if role == Qt.ItemDataRole.BackgroundRole:
            return QColor(COLORS.get("Conflict" if change and change[0] == "Conflict" else "Cell formatting" if change and change[1] == "Cell formatting" else change[0], "#fff8c5") if change else cell.get("background", "#ffffff"))
        if role == Qt.ItemDataRole.ForegroundRole:
            return QColor(cell.get("color", "#24292f"))
        if role == Qt.ItemDataRole.FontRole:
            font = QFont(cell.get("font", "Calibri"))
            font.setPointSizeF(cell.get("size", 11))
            font.setBold(cell.get("bold", False))
            font.setItalic(cell.get("italic", False))
            font.setUnderline(bool(cell.get("underline")))
            return font
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return {"right": Qt.AlignmentFlag.AlignRight, "center": Qt.AlignmentFlag.AlignHCenter}.get(cell.get("align"), Qt.AlignmentFlag.AlignLeft) | {"top": Qt.AlignmentFlag.AlignTop, "center": Qt.AlignmentFlag.AlignVCenter}.get(cell.get("vertical"), Qt.AlignmentFlag.AlignBottom)


class ExcelView(QWidget):
    staged = Signal(object)
    unstaged = Signal(object)
    restoreSelected = Signal(object)

    def __init__(self, staging=False, parent=None):
        super().__init__(parent)
        self.changes, self.names, self.books = [], [], []
        self.position = -1
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["Unified", "Side by side"])
        self.mode.currentIndexChanged.connect(lambda i: self.tables[0].setVisible(bool(i)))
        bar.addWidget(self.mode)
        for title, delta in (("Previous change", -1), ("Next change", 1)):
            control = QPushButton(title)
            control.clicked.connect(lambda checked=False, d=delta: self.navigate(d))
            bar.addWidget(control)
        layout.addLayout(bar)
        bar = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItems(["Selected cells", "Selected rows", "Selected columns", "Worksheet", "Workbook"])
        bar.addWidget(self.scope)
        if staging:
            control = QPushButton("Stage selection")
            control.clicked.connect(lambda: self.staged.emit(self.selected()))
            bar.addWidget(control)
            control = QPushButton("Unstage selection")
            control.clicked.connect(lambda: self.unstaged.emit(self.selected()))
            bar.addWidget(control)
        self.restore_button = QPushButton("Discard selection" if staging else "Restore selection")
        self.restore_button.clicked.connect(lambda: self.restoreSelected.emit(self.selected()))
        bar.addWidget(self.restore_button)
        layout.addLayout(bar)
        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        split = QSplitter()
        self.tables = [QTableView(), QTableView()]
        for table in self.tables:
            table.setItemDelegate(CellDelegate(table))
            table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
            table.clicked.connect(self.detail)
            table.setHorizontalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
            table.setVerticalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
            split.addWidget(table)
        for first, second in ((self.tables[0], self.tables[1]), (self.tables[1], self.tables[0])):
            first.verticalScrollBar().valueChanged.connect(second.verticalScrollBar().setValue)
            first.horizontalScrollBar().valueChanged.connect(second.horizontalScrollBar().setValue)
        self.tables[0].hide()
        layout.addWidget(split)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self.show_sheet)
        layout.addWidget(self.tabs)
        layout.addWidget(QLabel("Green: added · Red: deleted · Yellow: value/formula · Blue: formatting · Purple: conflict"))

    def display(self, before, after, changes):
        self.books = [preview(before), preview(after)]
        self.changes = changes
        self.position = -1
        self.names = list(dict.fromkeys(s["name"] for book in reversed(self.books) for s in book["sheets"]))
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        for name in self.names:
            count = sum(r[2] == name or r[2].rsplit("!", 1)[0] == name for r in changes)
            self.tabs.addTab(f"{name} ({count})" if count else name)
            if count:
                self.tabs.setTabTextColor(self.tabs.count()-1, QColor("#9a6700"))
        self.tabs.blockSignals(False)
        self.show_sheet(0)
        self.info.setText(" ".join(dict.fromkeys(w for b in self.books for w in b["warnings"])))

    def show_sheet(self, index):
        if not self.names or index < 0:
            return
        name = self.names[index]
        for table, book in zip(self.tables, self.books):
            sheet = next((s for s in book["sheets"] if s["name"] == name),
                         dict(name=name, rows=30, columns=12, cells={}, heights={}, widths={}, merges=[]))
            previous = table.model()
            table.setModel(SheetModel(sheet, self.changes, table))
            if previous:
                previous.deleteLater()
            table.clearSpans()
            table.verticalHeader().setDefaultSectionSize(20)
            table.horizontalHeader().setDefaultSectionSize(96)
            for key, size in sheet["heights"].items():
                table.setRowHidden(int(key)-1, size == 0)
                if size:
                    table.setRowHeight(int(key)-1, int(size))
            for key, size in sheet["widths"].items():
                table.setColumnHidden(int(key)-1, size == 0)
                if size:
                    table.setColumnWidth(int(key)-1, int(size))
            for merge in sheet["merges"]:
                c, r, cc, rr = range_boundaries(merge)
                table.setSpan(r-1, c-1, rr-r+1, cc-c+1)

    def selected(self):
        if not self.names:
            return []
        name = self.names[self.tabs.currentIndex()]
        ranges = self.tables[1].selectionModel().selection()
        scope = self.scope.currentText()
        result = []
        for change in self.changes:
            if scope == "Workbook":
                result.append(tuple(change))
                continue
            title, _, ref = change[2].rpartition("!")
            if (title or change[2]) != name:
                continue
            if scope == "Worksheet":
                result.append(tuple(change))
            elif change[1] in ("Cell", "Cell formatting"):
                r, c = coordinate_to_tuple(ref)
                if any((scope == "Selected columns" or box.top() <= r-1 <= box.bottom()) and
                       (scope == "Selected rows" or box.left() <= c-1 <= box.right()) for box in ranges):
                    result.append(tuple(change))
        return result

    def detail(self, index):
        ref = f"{get_column_letter(index.column()+1)}{index.row()+1}"
        name = self.names[self.tabs.currentIndex()]
        rows = [r for r in self.changes if r[2] == name + "!" + ref]
        values = [t.model().sheet["cells"].get(ref, {}) for t in self.tables]
        self.info.setText(f"{name}!{ref}  |  {', '.join(r[1] + ': ' + r[0] for r in rows)}\nPrevious: {values[0].get('raw', '')}\nCurrent: {values[1].get('raw', '')}")

    def navigate(self, delta):
        if not self.changes:
            return
        self.position = (self.position + delta) % len(self.changes)
        row = self.changes[self.position]
        name, _, ref = row[2].rpartition("!")
        name = name or row[2]
        if name in self.names:
            self.tabs.setCurrentIndex(self.names.index(name))
            if row[1] in ("Cell", "Cell formatting"):
                r, c = coordinate_to_tuple(ref)
                for table in self.tables:
                    index = table.model().index(r-1, c-1)
                    table.setCurrentIndex(index)
                    table.scrollTo(index)
                self.detail(index)
                return
        self.info.setText(" | ".join(row))
