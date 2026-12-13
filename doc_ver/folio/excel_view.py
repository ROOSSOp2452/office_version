"""Virtual native spreadsheet comparison (only visible indexes are painted)."""
from PySide6.QtCore import QAbstractTableModel, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QPen, QTextDocument
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableView,
                              QTabBar, QLabel, QPushButton, QComboBox, QSplitter,
                              QStyledItemDelegate, QStyleOptionViewItem, QStyle, QCheckBox)
from openpyxl.utils import get_column_letter, range_boundaries, coordinate_to_tuple
from .excel import preview

COLORS = {"Added": "#dafbe1", "Deleted": "#ffebe9", "Modified": "#fff8c5",
          "Moved": "#ddf4ff", "Cell formatting": "#fbefff", "Conflict": "#fbefff"}


def prepare_preview(before, after, changes):
    """Project revised cell locations back onto the original grid."""
    from .excel import open_book, cells, axis_map
    books = [preview(before), preview(after)]
    original_rows = [list(row) for row in changes]
    a = b = None
    try:
        a, b = open_book(before), open_book(after)
        if a and b:
            aliases = {r[3]: r[4] for r in changes if r[1] == "Worksheet name"}
            mappings = {}
            for old in a.worksheets:
                name = aliases.get(old.title, old.title)
                if name not in b.sheetnames:
                    continue
                ac, bc = cells(old), cells(b[name])
                rm, _, _ = axis_map(ac, bc, 0)
                cm, _, _ = axis_map(ac, bc, 1)
                mappings[name] = ({v: k for k, v in rm.items()}, {v: k for k, v in cm.items()})
            for row in original_rows:
                name, _, ref = row[2].rpartition("!")
                if name not in mappings:
                    continue
                rm, cm = mappings[name]
                if row[1] in ("Cell", "Cell formatting"):
                    r, c = coordinate_to_tuple(ref)
                    row[2] = f"{name}!{get_column_letter(cm.get(c, c))}{rm.get(r, r)}"
                elif row[0] == "Moved" and row[1] in ("Row", "Column"):
                    row[2] = f"{name}!{row[3] if row[1] == 'Row' else get_column_letter(int(row[3]))}"
        return books, original_rows
    finally:
        for book in (a, b):
            if book:
                book.close()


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
        self.future = None
        self.preview_timer = QTimer(self)
        self.preview_timer.timeout.connect(self.poll_preview)
        self.position = -1
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["Unified", "Side by side"])
        self.mode.currentIndexChanged.connect(lambda i: self.tables[0].setVisible(bool(i)))
        bar.addWidget(self.mode)
        self.filter = QComboBox()
        self.filter.addItems(["All changes", "Added", "Deleted", "Modified", "Moved", "Formatting"])
        self.filter.currentTextChanged.connect(self.refresh_tabs)
        bar.addWidget(self.filter)
        self.unchanged = QCheckBox("Show unchanged sheets")
        self.unchanged.setChecked(True)
        self.unchanged.toggled.connect(self.refresh_tabs)
        bar.addWidget(self.unchanged)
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
        self.mode.setCurrentIndex(1)
        layout.addWidget(split)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self.show_sheet)
        layout.addWidget(self.tabs)
        layout.addWidget(QLabel("Green: added · Red: deleted · Yellow: value/formula · Blue: moved · Purple: formatting/conflict"))

    def display_async(self, before, after, changes):
        from .office_view import _workers
        if self.future:
            self.future.cancel()
        self.info.setText("Preparing spreadsheet preview…")
        self.preview_restore_enabled = self.restore_button.isEnabled()
        self.restore_button.setEnabled(False)
        self.changes = []
        for table in self.tables:
            table.setEnabled(False)
        self.pending_changes = changes
        self.future = _workers.submit(prepare_preview, before, after, changes)
        self.preview_timer.start(50)

    def poll_preview(self):
        if not self.future or not self.future.done():
            return
        self.preview_timer.stop()
        future, self.future = self.future, None
        try:
            self.display(None, None, self.pending_changes, books=future.result())
            self.restore_button.setEnabled(self.preview_restore_enabled)
            for table in self.tables:
                table.setEnabled(True)
        except Exception as error:
            self.info.setText(f"Spreadsheet preview unavailable: {error}")

    def display(self, before, after, changes, books=None):
        self.books, self.original_changes = books if books is not None else prepare_preview(before, after, changes)
        self.changes = changes
        self.position = -1
        self.refresh_tabs()
        self.info.setText(" ".join(dict.fromkeys(w for b in self.books for w in b["warnings"])))

    def filtered_changes(self):
        from .comparison import category
        selected = self.filter.currentText()
        return [r for r in self.changes if selected == "All changes" or category(r) == selected]

    def refresh_tabs(self):
        if not self.books:
            return
        changes = self.filtered_changes()
        names = list(dict.fromkeys(s["name"] for book in reversed(self.books) for s in book["sheets"]))
        # Renamed worksheets are a paired tab, not a deleted and added sheet.
        aliases = {r[3]: r[4] for r in self.changes if r[1] == "Worksheet name"}
        names = list(dict.fromkeys(aliases.get(name, name) for name in names))
        self.names = [name for name in names if self.unchanged.isChecked() or
                      any(r[2] == name or r[2].rsplit("!", 1)[0] == name for r in changes)]
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        for name in self.names:
            count = sum(r[2] == name or r[2].rsplit("!", 1)[0] == name for r in changes)
            self.tabs.addTab(f"{name} ({count})" if count else name)
            if count:
                self.tabs.setTabTextColor(self.tabs.count()-1, QColor("#9a6700"))
        self.tabs.blockSignals(False)
        if self.names:
            self.show_sheet(0)
        else:
            for table in self.tables:
                table.setModel(SheetModel(dict(name="", rows=0, columns=0, cells={}), [], table))

    def show_sheet(self, index):
        if not self.names or index < 0:
            return
        name = self.names[index]
        for side, (table, book) in enumerate(zip(self.tables, self.books)):
            source_name = next((r[3] for r in self.changes if r[1] == "Worksheet name" and r[4] == name), name) if side == 0 else name
            sheet = next((s for s in book["sheets"] if s["name"] == source_name),
                         dict(name=name, rows=30, columns=12, cells={}, heights={}, widths={}, merges=[]))
            previous = table.model()
            from .comparison import category
            rows = self.filtered_changes() if side else [r for r in self.original_changes if self.filter.currentText() == "All changes" or category(r) == self.filter.currentText()]
            if source_name != name:
                rows = [[r[0], r[1], source_name + r[2][len(name):] if r[2] == name or r[2].startswith(name+"!") else r[2], *r[3:]] for r in rows]
            rows = [r for r in rows if r[0] != ("Added" if side == 0 else "Deleted")]
            table.setModel(SheetModel(sheet, rows, table))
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
        if self.future or not self.names:
            return []
        name = self.names[self.tabs.currentIndex()]
        ranges = self.tables[1].selectionModel().selection()
        scope = self.scope.currentText()
        result = []
        for change in self.filtered_changes():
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
        source = self.original_changes if index.model() is self.tables[0].model() else self.changes
        rows = [self.changes[i] for i, r in enumerate(source) if r[2] == name + "!" + ref]
        values = [t.model().sheet["cells"].get(ref, {}) for t in self.tables]
        cell = next((r for r in rows if r[1] == "Cell"), None)
        original, modified = cell[3:] if cell else (values[0].get('raw', ''), values[1].get('raw', ''))
        self.info.setText(f"{name}!{ref}  |  {', '.join(r[1] + ': ' + r[0] for r in rows)}\nPrevious: {original}\nCurrent: {modified}")

    def navigate(self, delta):
        changes = self.filtered_changes()
        if not changes:
            return
        self.position = (self.position + delta) % len(changes)
        row = changes[self.position]
        name, _, ref = row[2].rpartition("!")
        name = name or row[2]
        if name in self.names:
            self.tabs.setCurrentIndex(self.names.index(name))
            if row[1] in ("Cell", "Cell formatting"):
                r, c = coordinate_to_tuple(ref)
                original = self.original_changes[self.changes.index(row)]
                old_r, old_c = coordinate_to_tuple(original[2].rsplit("!", 1)[1])
                for side, table in enumerate(self.tables):
                    index = table.model().index((r if side else old_r)-1, (c if side else old_c)-1)
                    table.setCurrentIndex(index)
                    table.scrollTo(index)
                self.detail(index)
                return
        self.info.setText(" | ".join(row))
