"""Virtual native spreadsheet comparison (only visible indexes are painted)."""
from PySide6.QtCore import QAbstractTableModel, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QPen
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableView,
                              QTabBar, QLabel, QPushButton, QComboBox, QSplitter,
                              QStyledItemDelegate, QStyleOptionViewItem, QCheckBox, QLineEdit, QSizePolicy)
from openpyxl.utils import get_column_letter, range_boundaries, coordinate_to_tuple
from .excel import preview

COLORS = {"Added": "#165d3c", "Deleted": "#7c2934", "Modified": "#735015",
          "Moved": "#354d70", "Cell formatting": "#204f80", "Conflict": "#633863"}
EDGES = {"Added": "#5ce3a0", "Deleted": "#ff8491", "Modified": "#ffcb61",
         "Moved": "#a4bcec", "Cell formatting": "#78baff", "Conflict": "#eea0ee"}
MARKERS = {"Added": "+", "Deleted": "−", "Modified": "~", "Moved": "↔",
           "Cell formatting": "F", "Conflict": "!"}


def change_kind(change):
    return "Cell formatting" if change[1] == "Cell formatting" else change[0]


def luminance(color):
    channels = [v / 255 for v in (color.red(), color.green(), color.blue())]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))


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
        change = model.change_at(index.row(), index.column())
        opt = QStyleOptionViewItem(option)
        if change:
            # Reserve a marker gutter so right-aligned numbers stay readable.
            painter.fillRect(option.rect, model.data(index, Qt.ItemDataRole.BackgroundRole))
            opt.rect = option.rect.adjusted(0, 0, -14, -3)
        super().paint(painter, opt, index)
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
        if change:
            kind = change_kind(change)
            painter.setPen(QPen(QColor(EDGES.get(kind, "#ffcb61")), 2))
            painter.drawRect(rect.adjusted(1, 1, -1, -1))
            painter.fillRect(rect.right()-12, rect.top()+1, 12, 13, QColor(COLORS.get(kind, "#735015")))
            painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            painter.drawText(rect.adjusted(0, 0, -2, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                             MARKERS.get(kind, "~"))
        painter.restore()


class SheetModel(QAbstractTableModel):
    def __init__(self, sheet, changes, parent=None):
        super().__init__(parent)
        self.sheet = sheet
        self.sheet_change = next((r for r in changes if r[2] == sheet["name"] and r[0] in ("Added", "Deleted")), None)
        self.changes = {r[2].rsplit("!", 1)[1]: r for r in sorted(changes, key=lambda r: r[1] == "Cell")
                        if "!" in r[2] and r[2].rsplit("!", 1)[0] == sheet["name"]}

        self.changed_rows, self.changed_columns = set(), set()
        for ref in self.changes:
            try:
                r, c = coordinate_to_tuple(ref)
                self.changed_rows.add(r-1)
                self.changed_columns.add(c-1)
            except ValueError:
                if ref.isdecimal():
                    self.changed_rows.add(int(ref)-1)
                elif ref.isalpha():
                    from openpyxl.utils import column_index_from_string
                    self.changed_columns.add(column_index_from_string(ref)-1)

    def change_at(self, row, column):
        return (self.changes.get(f"{get_column_letter(column+1)}{row+1}") or
                self.changes.get(str(row+1)) or self.changes.get(get_column_letter(column+1)) or self.sheet_change)

    def rowCount(self, parent=None):
        return self.sheet["rows"]

    def columnCount(self, parent=None):
        return self.sheet["columns"]

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        changed = section in (self.changed_columns if orientation == Qt.Orientation.Horizontal else self.changed_rows)
        if role == Qt.ItemDataRole.ForegroundRole and changed:
            return QColor("#ffcb61")
        if role == Qt.ItemDataRole.ToolTipRole and changed:
            return "Contains changes"
        if role == Qt.ItemDataRole.DisplayRole:
            return get_column_letter(section + 1) if orientation == Qt.Orientation.Horizontal else str(section + 1)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        ref = f"{get_column_letter(index.column()+1)}{index.row()+1}"
        cell = self.sheet["cells"].get(ref, {})
        change = self.change_at(index.row(), index.column())
        if role == Qt.ItemDataRole.DisplayRole:
            return cell.get("value", "") or (change[3] if change and change[0] == "Deleted" and change[1] == "Cell" else "")
        if role == Qt.ItemDataRole.ToolTipRole:
            if change:
                return f"{change[0]} · {change[1]} · {ref}\nOriginal: {change[3]}\nRevised: {change[4]}"
            return cell.get("formula") or cell.get("raw", "")
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return f"{ref}: {cell.get('value', '')}" + (f"; {change_kind(change)}; original {change[3]}; revised {change[4]}" if change else "")
        if role == Qt.ItemDataRole.BackgroundRole:
            background = cell.get("background", "#ffffff")
            return QColor(COLORS.get(change_kind(change), "#735015") if change else
                          "#20252b" if background.lower() in ("#ffffff", "#000000") else background)
        if role == Qt.ItemDataRole.ForegroundRole:
            background = self.data(index, Qt.ItemDataRole.BackgroundRole)
            bg = luminance(background)
            foreground = QColor(cell.get("color", "#e4e9ee"))
            fg = luminance(foreground)
            if not change and (max(bg, fg) + .05) / (min(bg, fg) + .05) >= 4.5:
                return foreground
            return QColor("#ffffff" if bg < .179 else "#000000")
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
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        bar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["Unified changes", "Side by side"])
        self.mode.currentIndexChanged.connect(self.set_mode)
        bar.addWidget(self.mode)
        self.filter_toggle = QPushButton("Filters")
        self.filter_toggle.setCheckable(True)
        bar.addWidget(self.filter_toggle)
        self.selection_toggle = QPushButton("Selection actions")
        self.selection_toggle.setCheckable(True)
        bar.addWidget(self.selection_toggle)
        bar.addStretch()
        for title, delta in (("Previous", -1), ("Next", 1)):
            control = QPushButton(title)
            control.setToolTip(title + " difference (" + ("Shift+F7" if delta < 0 else "F7") + ")")
            control.setShortcut("Shift+F7" if delta < 0 else "F7")
            control.clicked.connect(lambda checked=False, d=delta: self.navigate(d))
            bar.addWidget(control)
        layout.addLayout(bar)
        self.filters = QWidget()
        bar = QHBoxLayout(self.filters)
        bar.setContentsMargins(0, 0, 0, 0)
        self.filter = QComboBox()
        self.filter.addItems(["All changes", "Added", "Deleted", "Modified", "Moved", "Formatting"])
        self.filter.currentTextChanged.connect(self.refresh_tabs)
        bar.addWidget(self.filter)
        self.unchanged = QCheckBox("Show unchanged sheets")
        self.unchanged.setChecked(True)
        self.unchanged.toggled.connect(self.refresh_tabs)
        bar.addWidget(self.unchanged)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find value or cell…")
        self.search.setClearButtonEnabled(True)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self.refresh_tabs)
        self.search.textChanged.connect(lambda: self.search_timer.start(180))
        bar.addWidget(self.search, 1)
        reset = QPushButton("Reset")
        reset.clicked.connect(self.reset_filters)
        bar.addWidget(reset)
        self.filters.hide()
        self.filter_toggle.toggled.connect(self.filters.setVisible)
        layout.addWidget(self.filters)
        self.chips = QWidget()
        self.chip_layout = QHBoxLayout(self.chips)
        self.chip_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.chips)
        self.selection_actions = QWidget()
        self.selection_actions.hide()
        self.selection_toggle.toggled.connect(self.selection_actions.setVisible)
        bar = QHBoxLayout(self.selection_actions)
        bar.setContentsMargins(0, 0, 0, 0)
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
        layout.addWidget(self.selection_actions)
        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(False)
        self.info.setMaximumHeight(24)
        self.info.setMinimumWidth(0)
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        split = QSplitter()
        self.split = split
        split.setHandleWidth(5)
        split.setChildrenCollapsible(False)
        self.tables = [QTableView(), QTableView()]
        for side, table in enumerate(self.tables):
            table.setItemDelegate(CellDelegate(table))
            table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
            table.clicked.connect(self.detail)
            table.setHorizontalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
            table.setVerticalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
            pane = QWidget()
            column = QVBoxLayout(pane)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(2)
            column.addWidget(QLabel("Original · before" if side == 0 else "Revised · after"))
            column.addWidget(table)
            split.addWidget(pane)
        for first, second in ((self.tables[0], self.tables[1]), (self.tables[1], self.tables[0])):
            first.verticalScrollBar().valueChanged.connect(second.verticalScrollBar().setValue)
            first.horizontalScrollBar().valueChanged.connect(second.horizontalScrollBar().setValue)
        layout.addWidget(split, 1)
        from .diff_table import DiffTable
        from .diff_delegate import DiffDelegate
        self.unified = QTableView()
        self.unified_model = DiffTable(self.unified)
        self.unified_model.dark = True
        self.unified.setModel(self.unified_model)
        delegate = DiffDelegate(self.unified)
        delegate.dark = True
        self.unified.setItemDelegateForColumn(3, delegate)
        self.unified.horizontalHeader().setStretchLastSection(True)
        self.unified.horizontalHeader().hide()
        self.unified.verticalHeader().hide()
        self.unified.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.unified.setColumnWidth(0, 35)
        self.unified.setColumnWidth(1, 35)
        self.unified.setColumnWidth(2, 30)
        self.unified.setToolTip("Unified changes: − original, + revised. Switch to Side by side for selection actions.")
        self.unified.doubleClicked.connect(self.unified_detail)
        layout.addWidget(self.unified, 1)
        self.mode.setCurrentIndex(1)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self.show_sheet)
        layout.addWidget(self.tabs)
        legend = QLabel("  ".join(f'<span style="color:{EDGES[k]}">{MARKERS[k]} {k.replace("Cell ", "").title()}</span>' for k in COLORS))
        legend.setToolTip("Green: added · Red: deleted · Amber: modified · Blue: formatting")
        layout.addWidget(legend)
        layout.addWidget(self.info)

    def set_mode(self, index):
        self.split.setVisible(bool(index))
        self.unified.setVisible(not index)
        self.selection_toggle.setEnabled(bool(index))
        if not index:
            self.selection_toggle.setChecked(False)

    def unified_detail(self, index):
        from PySide6.QtWidgets import QMessageBox
        source = self.unified_model.lines[index.row()][0]
        action, kind, location, before, after = self.unified_model.rows[source]
        dialog = QMessageBox(self)
        dialog.setWindowTitle(f"{action} · {kind} · {location}")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"Original\n{before}\n\nRevised\n{after}")
        dialog.exec()

    def reset_filters(self):
        self.filter.setCurrentIndex(0)
        self.unchanged.setChecked(True)
        self.search.clear()
        self.refresh_tabs()

    def update_chips(self):
        while self.chip_layout.count():
            item = self.chip_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        active = []
        if self.filter.currentIndex():
            active.append((self.filter.currentText(), lambda: self.filter.setCurrentIndex(0)))
        if self.search.text():
            active.append(("Find: " + self.search.text(), self.search.clear))
        if not self.unchanged.isChecked():
            active.append(("Changed sheets", lambda: self.unchanged.setChecked(True)))
        for text, reset in active:
            chip = QPushButton(text + " ×")
            chip.setMaximumWidth(240)
            chip.setToolTip(text + " — click to remove")
            chip.clicked.connect(reset)
            self.chip_layout.addWidget(chip)
        self.chip_layout.addStretch()
        self.chips.setVisible(bool(active))
        self.filter_toggle.setText(f"Filters ({len(active)})" if active else "Filters")


    def display_async(self, before, after, changes):
        from .office_view import _workers
        if self.future:
            self.future.cancel()
        self.info.setText("Preparing spreadsheet preview…")
        self.preview_restore_enabled = self.restore_button.isEnabled()
        self.restore_button.setEnabled(False)
        self.changes = []
        self.unified_model.show_rows([])
        self.unified.setEnabled(False)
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
            self.unified.setEnabled(True)
            for table in self.tables:
                table.setEnabled(True)
        except Exception as error:
            self.info.setText(f"Spreadsheet preview unavailable: {error}")

    def display(self, before, after, changes, books=None):
        self.books, self.original_changes = books if books is not None else prepare_preview(before, after, changes)
        self.changes = changes
        self.position = -1
        self.refresh_tabs()
        warnings = " ".join(dict.fromkeys(w for b in self.books for w in b["warnings"]))
        if warnings:
            self.info.setText(warnings)
        self.info.setToolTip(warnings)

    def filtered_changes(self):
        from .comparison import category
        selected = self.filter.currentText()
        query = self.search.text().casefold().strip()
        return [r for r in self.changes if (selected == "All changes" or category(r) == selected)
                and (not query or query in " ".join(r).casefold())]

    def refresh_tabs(self):
        self.position = -1
        self.update_chips()
        if not self.books:
            return
        changes = self.filtered_changes()
        self.unified_model.show_rows(changes)
        self.info.setText(f"{len(changes)} of {len(self.changes)} changes · Select a cell for original / revised values")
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
                self.tabs.setTabTextColor(self.tabs.count()-1, QColor("#ffcb61"))
        self.tabs.blockSignals(False)
        if self.names:
            self.tabs.setCurrentIndex(0)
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
            filtered = self.filtered_changes()
            included = {tuple(r) for r in filtered}
            rows = filtered if side else [self.original_changes[i] for i, r in enumerate(self.changes) if tuple(r) in included]
            if source_name != name:
                rows = [[r[0], r[1], source_name + r[2][len(name):] if r[2] == name or r[2].startswith(name+"!") else r[2], *r[3:]] for r in rows]
            rows = [r for r in rows if r[0] != ("Added" if side == 0 else "Deleted")]
            if previous:
                for key in previous.sheet.get("heights", {}):
                    table.setRowHidden(int(key)-1, False)
                    table.setRowHeight(int(key)-1, 20)
                for key in previous.sheet.get("widths", {}):
                    table.setColumnHidden(int(key)-1, False)
                    table.setColumnWidth(int(key)-1, 96)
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
        self.info.setText(f"{name}!{ref}  |  {', '.join(r[1] + ': ' + r[0] for r in rows)} | Original: {original} | Revised: {modified}")
        self.info.setToolTip(self.info.text())

    def navigate(self, delta):
        changes = self.filtered_changes()
        if not changes:
            return
        self.position = (self.position + delta) % len(changes)
        if self.mode.currentIndex() == 0:
            line = next(i for i, entry in enumerate(self.unified_model.lines) if entry[0] == self.position)
            index = self.unified_model.index(line, 3)
            self.unified.setCurrentIndex(index)
            self.unified.scrollTo(index)
            self.info.setText(f"Change {self.position+1} of {len(changes)} · " + " | ".join(changes[self.position]))
            return
        row = changes[self.position]
        name, _, ref = row[2].rpartition("!")
        name = name or row[2]
        if name in self.names:
            self.tabs.setCurrentIndex(self.names.index(name))
            if row[1] in ("Row", "Column"):
                from openpyxl.utils import column_index_from_string
                for side, table in enumerate(self.tables):
                    mapped = row if side else self.original_changes[self.changes.index(row)]
                    coordinate = mapped[2].rsplit("!", 1)[-1]
                    r, c = (int(coordinate)-1, 0) if row[1] == "Row" else (0, column_index_from_string(coordinate)-1)
                    index = table.model().index(r, c)
                    table.setCurrentIndex(index)
                    table.scrollTo(index)
            if row[1] in ("Cell", "Cell formatting"):
                r, c = coordinate_to_tuple(ref)
                original = self.original_changes[self.changes.index(row)]
                old_r, old_c = coordinate_to_tuple(original[2].rsplit("!", 1)[1])
                for side, table in enumerate(self.tables):
                    index = table.model().index((r if side else old_r)-1, (c if side else old_c)-1)
                    table.setCurrentIndex(index)
                    table.scrollTo(index)
                self.detail(index)
                self.info.setText(f"Change {self.position+1} of {len(changes)} · " + self.info.text())
                return
        self.info.setText(f"Change {self.position+1} of {len(changes)} · " + " | ".join(row))
