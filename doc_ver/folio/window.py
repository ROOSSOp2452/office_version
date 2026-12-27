import logging
import os
import getpass
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QSettings, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QMainWindow, QMessageBox, QPushButton, QSplitter, QTabWidget,
    QTableView, QVBoxLayout, QWidget, QStackedWidget, QPlainTextEdit, QMenu, QCheckBox, QSizePolicy)
from .desktop_style import STYLE, ToolbarButton, error_message, ui_label
from .diff_table import DiffTable

from .actions import DesktopActions
from . import branches, graph_sync, service, working_copy
from .configuration import default_server
from .models import Commit, Repository
from .monitor import observe


def panel():
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    return widget, layout


def button(label, slot):
    widget = QPushButton(label)
    widget.clicked.connect(slot)
    return widget


def local_author_name():
    try:
        return getpass.getuser().strip() or "Local user"
    except (OSError, KeyError):
        return "Local user"


class Comparison(QWidget):
    def __init__(self, staging=False):
        super().__init__()
        self.staging = staging
        self.partial = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.files = QListWidget()
        self.summary = QLabel("No changes")
        self.summary.setWordWrap(True)
        self.summary.setMinimumHeight(24)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.grid = QTableView()
        self.model = DiffTable(self.grid)
        self.grid.setModel(self.model)
        from .diff_delegate import DiffDelegate
        self.diff_delegate = DiffDelegate(self.grid)
        self.grid.setItemDelegateForColumn(3, self.diff_delegate)
        self.grid.setStyleSheet("QTableView { font: 10pt 'Consolas'; selection-background-color: #315e68; selection-color: #ffffff; }")
        self.grid.setShowGrid(False)
        self.grid.setWordWrap(True)
        self.grid.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.grid.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.grid.doubleClicked.connect(self.detail)
        vertical = self.grid.verticalHeader()
        vertical.hide()
        vertical.setMinimumSectionSize(20)
        vertical.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header = self.grid.horizontalHeader()
        header.hide()
        header.setMinimumSectionSize(18)
        for col, width in enumerate((44, 44, 24)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.grid.setColumnWidth(col, width)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        # Wrapped paragraphs need a new height when the sidebar or window moves.
        self.reflow = QTimer(self)
        self.reflow.setSingleShot(True)
        self.reflow.timeout.connect(self.grid.resizeRowsToContents)
        header.sectionResized.connect(lambda col, old, new: self.reflow.start(50) if col == 3 else None)
        self.summary.setObjectName("strip")
        if not staging:
            self.files.setMaximumHeight(78)
            layout.addWidget(self.files)
        layout.addWidget(self.summary)
        self.formatting = QCheckBox("Show formatting and package details")
        self.formatting.toggled.connect(lambda: self.select(self.files.currentRow()))

        navigation = QHBoxLayout()
        granularity = QComboBox()
        granularity.addItems(["Word changes", "Character changes"])
        def set_granularity(index):
            self.diff_delegate.characters = bool(index)
            self.grid.viewport().update()
            self.grid.resizeRowsToContents()
        granularity.currentIndexChanged.connect(set_granularity)
        navigation.setContentsMargins(4, 3, 4, 3)
        navigation.addWidget(granularity)
        navigation.addWidget(self.formatting)
        text_mode = button("Side by side", self.side_by_side)
        navigation.addWidget(text_mode)
        navigation.addStretch()
        previous = button("Previous change", lambda: self.navigate(-1))
        following = button("Next change", lambda: self.navigate(1))
        navigation.addWidget(previous)
        navigation.addWidget(following)
        self.text_controls = (granularity, text_mode, previous, following)
        self.preview_toggle = QCheckBox("Page preview")
        self.preview_toggle.setChecked(True)
        self.preview_toggle.toggled.connect(lambda: self.select(self.files.currentRow()))
        navigation.addWidget(self.preview_toggle)
        self.navigation = QWidget()
        self.navigation.setLayout(navigation)
        layout.addWidget(self.navigation)
        layout.addWidget(self.grid, 3)
        from .excel_view import ExcelView
        self.excel = ExcelView(staging, self)
        self.excel.hide()
        self.excel.staged.connect(self.stage_excel)
        self.excel.unstaged.connect(self.unstage_excel)
        self.excel.restoreSelected.connect(self.restore_excel)
        layout.addWidget(self.excel, 3)
        from .office_view import OfficeView
        self.office = OfficeView(self)
        self.office.hide()
        layout.addWidget(self.office, 4)
        self.rows = []
        self.files.currentRowChanged.connect(self.select)
        self.model.lineToggled.connect(self.toggle_line)
        if staging:
            self.files.itemChanged.connect(self.file_checked)

    def navigate(self, direction):
        if self.excel.isVisible():
            self.excel.navigate(direction)
            return
        if not self.model.lines:
            return
        current = self.grid.currentIndex().row()
        source = self.model.lines[current][0] if current >= 0 else -1
        for step in range(1, len(self.model.lines) + 1):
            row = (current + direction * step) % len(self.model.lines)
            if self.model.lines[row][0] != source:
                self.grid.setCurrentIndex(self.model.index(row, 3))
                self.grid.scrollTo(self.model.index(row, 3))
                break

    def side_by_side(self):
        if self.excel.isVisible():
            self.excel.mode.setCurrentIndex(1)
            return
        from PySide6.QtWidgets import QDialog, QTextBrowser
        from .text_diff import html_diff
        from html import escape
        dialog = QDialog(self)
        dialog.setWindowTitle("Document comparison · Doc-Ver")
        dialog.resize(1000, 650)
        layout = QHBoxLayout(dialog)
        split = QSplitter()
        layout.addWidget(split)
        for revised, heading in ((False, "Original"), (True, "Revised")):
            browser = QTextBrowser()
            browser.setOpenExternalLinks(False)
            body = [f"<h2>{heading}</h2>"]
            for action, kind, location, before, after in self.model.rows:
                body.append(f"<h4>{escape(kind)} {escape(location)}</h4>" +
                            html_diff(before, after, revised, self.diff_delegate.characters))
            browser.setHtml("".join(body).replace('#24292f', '#e4e9ee').replace('#acf2bd', '#165d3c').replace('#ffb8b0', '#7c2934'))
            split.addWidget(browser)
        dialog.exec()

    def file_checked(self, item):
        index = self.files.row(item)
        if index >= 0 and item.checkState() != Qt.CheckState.PartiallyChecked:
            self.partial.pop(self.rows[index]["file_path"], None)
            if index == self.files.currentRow():
                self.select(index)

    def toggle_line(self, line, included):
        index = self.files.currentRow()
        row = self.rows[index]
        item = self.files.item(index)
        choices = set(self.model.checked)
        (choices.add if included else choices.discard)(line)
        path = row["file_path"]
        if choices:
            self.partial[path] = choices
            item.setCheckState(Qt.CheckState.PartiallyChecked)
        else:
            self.partial.pop(path, None)
            item.setCheckState(Qt.CheckState.Unchecked)
        self.select(index)

    def display(self, rows):
        if rows == self.rows:
            return
        previous = self.files.currentRow()
        old = {r["file_path"]: r for r in self.rows}
        previous_partial = set(self.partial)
        self.partial = {r["file_path"]: self.partial[r["file_path"]] for r in rows
                        if r["file_path"] in self.partial and r == old.get(r["file_path"])}
        excluded = {r["file_path"] for i, r in enumerate(self.rows)
                    if self.staging and self.files.item(i).checkState() == Qt.CheckState.Unchecked}
        excluded.update(previous_partial - self.partial.keys())
        self.files.clear()
        self.rows = rows
        for row in rows:
            name = row["file_path"]
            if row["previous_path"]:
                name = f"{row['previous_path']} → {name}"
            status = row["status"]
            self.files.addItem(f"{name}   {status}")
            self.files.item(self.files.count() - 1).setToolTip(f"{status}: {name}")
            if self.staging:
                item = self.files.item(self.files.count()-1)
                state = Qt.CheckState.Unchecked if row["file_path"] in excluded else Qt.CheckState.Checked
                item.setCheckState(Qt.CheckState.PartiallyChecked if row["file_path"] in self.partial else state)
        if rows:
            self.files.setCurrentRow(min(max(0, previous), len(rows)-1))
        else:
            self.select(-1)

    def select(self, index):
        diff = self.rows[index]["pending"] if 0 <= index < len(self.rows) else []
        is_excel = 0 <= index < len(self.rows) and self.rows[index]["file_path"].lower().endswith((".xlsx", ".xlsm"))
        row = self.rows[index] if 0 <= index < len(self.rows) else {}
        suffix = Path(row.get("file_path", "")).suffix.lower()
        is_office = suffix in (".docx", ".pptx") and bool(row.get("before_hash") or row.get("current_hash"))
        self.preview_toggle.setVisible(is_office)
        self.office.setVisible(is_office and self.preview_toggle.isChecked())
        for control in self.text_controls:
            control.setVisible(not (is_office and self.preview_toggle.isChecked()))
        if is_office:
            from . import storage
            try:
                self.office.display(suffix,
                    storage.load(row["before_hash"]) if row.get("before_hash") else None,
                    storage.load(row["current_hash"]) if row.get("current_hash") else None, diff)
            except (ValueError, OSError) as error:
                self.office.info.setText(f"Preview unavailable: {error}")
        self.grid.setVisible(not is_excel and not (is_office and self.preview_toggle.isChecked()))
        self.navigation.setVisible(not is_excel)
        self.excel.setVisible(is_excel)
        if is_excel:
            from . import storage
            row = self.rows[index]
            self.excel.restore_button.setEnabled(row["status"] != "Conflict")
            try:
                self.excel.display_async(storage.load(row["before_hash"]) if row.get("before_hash") else None,
                                   storage.load(row["current_hash"]) if row.get("current_hash") else None, diff)
            except (ValueError, OSError, KeyError) as error:
                self.excel.hide()
                self.grid.show()
                QMessageBox.warning(self, "Excel preview", str(error))
        counts = Counter(f"{kind.lower()} {action.lower()}" for action, kind, *_ in diff)
        summary = ("  ·  ".join(f"{n} {label}" for label,n in counts.items()) or
                             ("No line, table or media differences." if index >= 0 else "No changes"))
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setText(f"{self.rows[index]['file_path']}    ·    {summary}" if index >= 0 else summary)
        self.summary.setToolTip(self.summary.text())
        details = {"Run formatting", "Paragraph formatting", "Text formatting", "Cell formatting", "Package part", "Section"}
        if any(r[1] == "Package part" for r in diff):
            self.summary.setText(self.summary.text() + "\nPackage details may include unsupported elements; these require whole-document staging.")
        self.formatting.setVisible(not is_excel and not (is_office and self.preview_toggle.isChecked()) and any(row[1] in details for row in diff))
        visible = [row for row in diff if row[1] not in details or self.formatting.isChecked()]
        if self.formatting.isChecked():
            # Old snapshots also contain locations sorted as strings.
            visible.sort(key=lambda r: (r[1] in details, r[1] if r[1] in details else "",
                                        int(r[2]) if r[1] in details and r[2].isdecimal() else 0))
        checked = None
        if self.staging and index >= 0 and self.rows[index]["status"] in ("Modified", "Untracked", "Deleted"):
            path = self.rows[index]["file_path"]
            if path.lower().endswith(".docx"):
                full = self.files.item(index).checkState() == Qt.CheckState.Checked
                checked = self.partial.get(path, {tuple(r) for r in diff if full and r[1] == "Line"})
        self.model.show_rows(visible, checked)

    def stage_excel(self, selected):
        if not selected:
            return
        index = self.files.currentRow()
        row = self.rows[index]
        from . import excel, storage
        try:
            excel.select(storage.load(row["before_hash"]) if row.get("before_hash") else None,
                         storage.load(row["current_hash"]) if row.get("current_hash") else None, selected)
        except ValueError as error:
            QMessageBox.warning(self, "Stage Excel changes", str(error))
            return
        self.partial[row["file_path"]] = self.partial.get(row["file_path"], set()) | set(selected)
        self.files.item(index).setCheckState(Qt.CheckState.PartiallyChecked)

    def restore_excel(self, selected):
        if self.excel.future or not self.excel.names:
            return
        row = self.rows[self.files.currentRow()]
        window = self.window()
        target = row.get("before_hash") if self.staging else row.get("current_hash")
        scope = self.excel.scope.currentText().replace("Selected ", "").title()
        sheet = self.excel.names[self.excel.tabs.currentIndex()]
        ranges = [(box.top(), box.left(), box.bottom(), box.right())
                  for box in self.excel.tables[1].selectionModel().selection()]
        if not ranges and scope not in ("Worksheet", "Workbook"):
            return
        from .working_copy import restore_excel_selection
        window.run_job(lambda: restore_excel_selection(window.repo, row["file_path"], target, selected,
                                                       row.get("current_hash") if self.staging else None, scope, sheet, ranges),
                       lambda result: setattr(window, "next_scan", 0), "Restoring Excel selection…")

    def unstage_excel(self, selected):
        index = self.files.currentRow()
        row = self.rows[index]
        path = row["file_path"]
        item = self.files.item(index)
        current = self.partial.get(path, {tuple(r) for r in row["pending"]} if item.checkState() == Qt.CheckState.Checked else set())
        remaining = current - set(selected)
        if remaining:
            self.partial[path] = remaining
            item.setCheckState(Qt.CheckState.PartiallyChecked)
        else:
            self.partial.pop(path, None)
            item.setCheckState(Qt.CheckState.Unchecked)

    def detail(self, index):
        source = self.model.lines[index.row()][0]
        action, kind, loc, a, b = self.model.rows[source]
        dialog = QMessageBox(self)
        dialog.setWindowTitle(f"{action} · {kind} {loc}")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText("Original\n" + a + "\n\nRevised\n" + b)
        dialog.exec()


class Window(DesktopActions, QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Doc-Ver")
        self.resize(1170, 720)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = self.observer = self.repo = None
        self.dirty = threading.Event()
        self.deadline = self.next_scan = 0
        self.rows = []
        self.prefs = QSettings("Doc-Ver", "Desktop")
        from .configuration import migrate_preferences
        migrate_preferences(self.prefs)
        base, layout = panel()
        self.setCentralWidget(base)
        self.setStyleSheet(STYLE)
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction("Create Project…", self.create_repo)
        file_menu.addAction("Add Project Folder…", self.add_repo)
        file_menu.addAction("Download Project…", self.clone_remote)
        file_menu.addSeparator()
        file_menu.addAction("Exit", self.close)
        view = self.menuBar().addMenu("&View")
        view.addAction("Changes", lambda: self.tabs.setCurrentIndex(0), "Ctrl+1")
        view.addAction("Version History", lambda: self.tabs.setCurrentIndex(1), "Ctrl+2")
        sidebar_action = view.addAction("Document sidebar")
        sidebar_action.setCheckable(True)
        sidebar_action.setChecked(True)
        sidebar_action.setShortcut("Ctrl+B")
        sidebar_action.toggled.connect(lambda visible: self.tabs.setVisible(visible))
        repository = self.menuBar().addMenu("&Project")
        repository.addAction("Cloud options…", self.graph_sync)
        self.settings_btn = repository.addAction("Project settings…", self.settings)
        branch = self.menuBar().addMenu("&Working Copy")
        self.manage_branches = branch.addAction("Manage working copies…", self.branch_actions)
        tools = self.menuBar().addMenu("&Tools")
        from .integration import show_registration
        tools.addAction("Register desktop links...", lambda: show_registration(self))
        tools.addAction("Settings…", self.account_settings)
        tools.addAction("Create account…", lambda: self.account_settings(register=True))
        from .onboarding import show as configure
        tools.addAction("Author name and project folders…", lambda: configure(self, force=True))
        help_menu = self.menuBar().addMenu("&Help")
        from .updates import show_update_dialog
        help_menu.addAction("Check for updates...", lambda: show_update_dialog(self))
        help_menu.addAction("About Doc-Ver", lambda: QMessageBox.about(
            self, "About Doc-Ver", "Doc-Ver tracks changes to Word, Excel and PowerPoint documents."))

        toolbar = QWidget()
        toolbar.setObjectName("toolbar")
        top = QHBoxLayout(toolbar)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(0)
        brand = QLabel("DOC·VER")
        brand.setObjectName("brand")
        brand.setContentsMargins(10, 0, 10, 0)
        top.addWidget(brand)
        self.repo_button = ToolbarButton("repository", "Current Project", "Select project", True)
        self.repo_button.setMinimumWidth(180)
        self.repo_menu = QMenu(self)
        self.repo_button.clicked.connect(lambda: self.repo_menu.popup(
            self.repo_button.mapToGlobal(self.repo_button.rect().bottomLeft())))
        self.branch_button = ToolbarButton("branch", "Working Copy", "—", True)
        self.branch_button.setMinimumWidth(120)
        self.branch_button.clicked.connect(self.show_branch_menu)
        self.sync_button = ToolbarButton("sync", "Online Workspace", "Publish Workspace")
        self.sync_button.setObjectName("syncPrimary")
        self.sync_button.setMinimumWidth(230)
        self.sync_ahead = self.sync_behind = 0
        self.sync_next = "Fetch"
        self.sync_failed = False
        self.sync_offline = False
        self.sync_running = False
        self.sync_button.clicked.connect(self.sync_workspace)
        for control in (self.repo_button, self.branch_button, self.sync_button):
            top.addWidget(control)
        top.addStretch()
        top.addWidget(button("Account", self.account_settings))
        layout.addWidget(toolbar)
        self.welcome, welcome_layout = panel()
        welcome_layout.setSpacing(10)
        welcome_layout.addStretch()
        title = QLabel("Welcome to Doc-Ver")
        title.setObjectName("heading")
        welcome_layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)
        for label, slot in (("Sign in through your browser…", self.account_settings),
                            ("Create an account…", lambda: self.account_settings(register=True)),
                            ("Download a cloud project…", self.clone_remote),
                            ("Create a project…", self.create_repo),
                            ("Add a project folder…", self.add_repo)):
            control = button(label, slot)
            control.setFixedWidth(260)
            welcome_layout.addWidget(control, alignment=Qt.AlignmentFlag.AlignCenter)
        self.choose_folder = control
        welcome_layout.addStretch()
        layout.addWidget(self.welcome, 1)

        self.workspace = QSplitter()
        self.workspace.setHandleWidth(5)
        self.workspace.setChildrenCollapsible(False)
        layout.addWidget(self.workspace, 1)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(True)
        self.workspace.addWidget(self.tabs)
        self.tabs.setMinimumWidth(190)
        changes, parts = panel()
        self.count_label = QCheckBox("0 changed files")
        self.count_label.clicked.connect(self.toggle_all_files)
        self.count_label.setObjectName("strip")
        parts.addWidget(self.count_label)
        self.working = Comparison(staging=True)
        parts.addWidget(self.working.files, 1)
        composer, form = panel()
        composer.setObjectName("composer")
        form.setContentsMargins(10, 10, 10, 10)
        form.setSpacing(6)
        self.message = QLineEdit()
        self.message.setPlaceholderText("Change Summary (required)")
        self.message.setAccessibleName("Change Summary, required")
        form.addWidget(self.message)
        self.description = QPlainTextEdit()
        self.description.setFixedHeight(72)
        self.description.setPlaceholderText("Additional Notes (optional)")
        self.description.hide()
        description_toggle = QCheckBox("Add Additional Notes")
        description_toggle.toggled.connect(self.description.setVisible)
        form.addWidget(description_toggle)
        form.addWidget(self.description)
        office_hint = QLabel("Save the document in Word, Excel or PowerPoint first. Save Version records the selected changes in Doc-Ver on this computer.")
        office_hint.setWordWrap(True)
        office_hint.setObjectName("caption")
        form.addWidget(office_hint)
        self.commit_btn = button(ui_label("commit"), self.commit)
        self.commit_btn.setShortcut("Ctrl+Return")
        self.sync_button.setShortcut("Ctrl+Shift+F")
        self.commit_btn.setObjectName("primary")
        self.working.files.itemChanged.connect(self.update_selection)
        form.addWidget(self.commit_btn)
        changes_button = QPushButton("Manage changes")
        changes_menu = QMenu(changes_button)
        self.stash_action = changes_menu.addAction("Save selected changes for later", lambda: self.manage_changes(True))
        self.discard_action = changes_menu.addAction("Undo selected changes…", lambda: self.manage_changes(False))
        changes_menu.addAction("Resume saved changes…", self.restore_stash)
        changes_button.setMenu(changes_menu)
        form.addWidget(changes_button)
        parts.addWidget(composer)
        self.tabs.addTab(changes, "Changes")
        self.commit_list = QListWidget()
        self.tabs.addTab(self.commit_list, "Version History")
        self.details = QStackedWidget()
        self.workspace.addWidget(self.details)
        self.workspace.setStretchFactor(1, 1)
        self.workspace.setSizes([210, 960])
        self.changes_detail = QStackedWidget()
        self.details.addWidget(self.changes_detail)
        empty, empty_layout = panel()
        empty_layout.setSpacing(8)
        empty_layout.addStretch()
        title = QLabel("No local changes")
        title.setObjectName("heading")
        empty_layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(QLabel("Edit a document in your workspace to see changes here."),
                               alignment=Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(button("Show in Explorer", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(self.repo.root_path))), alignment=Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch()
        self.changes_detail.addWidget(empty)
        self.changes_detail.addWidget(self.working)
        history, parts = panel()
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 6, 8, 6)
        self.left, self.right = QComboBox(), QComboBox()
        for label, box in (("From", self.left), ("To", self.right)):
            bar.addWidget(QLabel(label))
            box.setMinimumWidth(60)
            bar.addWidget(box, 1)
        bar.addWidget(button("Compare", self.compare))
        self.revert_btn = button(ui_label("revert commit") + "…", self.revert_commit)
        bar.addWidget(self.revert_btn)
        parts.addLayout(bar)
        self.historical = Comparison()
        self.historical.files.currentRowChanged.connect(self.sync_restore_document)
        parts.addWidget(self.historical, 1)
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 6, 8, 6)
        self.versions = QComboBox()
        bar.addWidget(QLabel("Restore document"))
        bar.addWidget(self.versions, 1)
        bar.addWidget(button("Restore Version…", self.restore))
        parts.addLayout(bar)
        self.details.addWidget(history)
        self.tabs.currentChanged.connect(self.details.setCurrentIndex)
        self.commit_list.currentRowChanged.connect(self.select_commit)
        self.status = QLabel()
        self.status.setContentsMargins(8, 2, 8, 2)
        layout.addWidget(self.status)
        self.right.currentIndexChanged.connect(self.fill_versions)
        self.reload_repos(self.prefs.value("repository",0,type=int))
        self.username = self.email = ""
        server = self.prefs.value("server", "")
        if server:
            self.restore_account(server)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(200)
        self.set_theme(True)

    def set_theme(self, dark):
        from .desktop_style import apply_theme
        from PySide6.QtWidgets import QApplication
        dark = True
        apply_theme(QApplication.instance())
        self.prefs.setValue("dark_theme", True)
        for comparison in (self.working, self.historical):
            comparison.model.dark = dark
            comparison.diff_delegate.dark = dark
            comparison.grid.viewport().update()

    def bring_to_front(self):
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def reload_repos(self, selected):
        self.repo_menu.clear()
        repositories = list(Repository.objects.order_by("name"))
        for repo in repositories:
            action = self.repo_menu.addAction(repo.name)
            action.setToolTip(repo.root_path)
            action.triggered.connect(lambda checked=False, pk=repo.pk: self.switch(pk))
        self.repo_menu.addSeparator()
        self.repo_menu.addAction("Add local workspace…", self.add_repo)
        self.repo_menu.addAction("New workspace…", self.create_repo)
        if repositories and selected not in {r.pk for r in repositories}:
            selected = repositories[0].pk
        self.switch(selected)

    def show_branch_menu(self):
        menu = QMenu(self)
        for name in self.repo.branch_set.order_by("name").values_list("name", flat=True):
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == self.repo.active_branch)
            action.triggered.connect(lambda checked=False, branch=name: self.branch_actions("Switch", branch))
        menu.addSeparator()
        menu.addAction("New workspace line…", lambda: self.branch_actions("Create"))
        menu.addAction("Manage lines…", self.branch_actions)
        menu.exec(self.branch_button.mapToGlobal(self.branch_button.rect().bottomLeft()))
        menu.deleteLater()

    def switch(self, selected):
        if self.future and not self.modal:
            self.done = lambda _: None
        if self.observer:
            self.observer.stop()
            self.observer.join()
            self.observer = None
        self.repo = Repository.objects.filter(pk=selected).first()
        self.sync_ahead = self.sync_behind = 0
        self.sync_failed = False
        self.sync_offline = False
        self.sync_running = False
        self.sync_due = 0
        self.sync_error = ""
        self.rows = []
        self.working.display([])
        self.commit_btn.setEnabled(False)
        self.changes_detail.setCurrentIndex(0)
        self.update_selection()
        self.status.clear()
        self.repo_button.set_value(self.repo.name if self.repo else "Select repository")
        self.sync_button.setEnabled(bool(self.repo))
        self.manage_branches.setEnabled(bool(self.repo))
        self.workspace.setVisible(self.repo is not None)
        self.welcome.setVisible(self.repo is None)
        self.branch_button.setEnabled(self.repo is not None)
        self.settings_btn.setEnabled(self.repo is not None)
        self.description.clear()
        self.message.clear()
        self.historical.display([])
        if self.repo:
            self.prefs.setValue("repository",self.repo.pk)
            try:
                self.observer = observe(self.repo.root_path, self.dirty.set)
            except OSError:
                logging.exception("Watcher unavailable; using periodic scans")
            self.history()
            self.next_scan = 0

    def run_job(self, work, done, label, modal=True):
        if self.future and self.modal:
            return
        if modal:
            self.menuBar().setEnabled(False)
            self.centralWidget().setEnabled(False)
        self.status.setText(label)
        self.done, self.modal, self.future = done, modal, self.pool.submit(work)

    def tick(self):
        if self.future and self.future.done():
            job, self.future = self.future, None
            if self.modal:
                self.menuBar().setEnabled(True)
                self.centralWidget().setEnabled(True)
            try:
                outcome = job.result()
                self.done(outcome)
            except Exception as error:
                logging.exception("Repository operation failed")
                self.status.setText(error_message(error))
                if self.sync_running:
                    self.sync_running = False
                    self.sync_failed = True
                    self.sync_offline = isinstance(error, (OSError, TimeoutError, ConnectionError))
                    self.sync_error = str(error)
                    self.update_sync_button()
                if self.modal:
                    QMessageBox.warning(self, "Project operation", error_message(error))
                self.next_scan = time.monotonic() + 4
        now = time.monotonic()
        if self.dirty.is_set():
            self.dirty.clear()
            self.deadline = now + 0.75
        if self.repo and not self.future and (now >= self.next_scan or 0 < self.deadline <= now):
            self.deadline = 0
            self.next_scan = now + self.prefs.value(f"scan/{self.repo.pk}",20,type=int)
            # Keep typing and navigation responsive during automatic scans.
            self.future = self.pool.submit(service.scan,self.repo)
            self.done, self.modal = self.scanned, False
        if self.repo and self.repo.remote_url and not self.future and not self.sync_running:
            interval = self.prefs.value("sync/interval", 300, type=int)
            if not self.sync_due or now >= self.sync_due:
                self.start_background_check(interval)

    def start_background_check(self, interval=None):
        if not self.repo or not self.repo.remote_url or self.sync_running or self.future:
            return
        repo = self.repo
        server = self.prefs.value("server", default_server())
        interval = interval or self.prefs.value("sync/interval", 300, type=int)
        self.sync_due = time.monotonic() + max(30, interval)
        self.sync_running = True
        self.sync_button.set_value("Checking for updates...")
        self.sync_button.setEnabled(False)

        def work():
            return graph_sync.synchronize(repo, graph_sync.client(
                repo.remote_url, trusted_server=server, identity=repo.remote_identity), "Fetch")

        self.future = self.pool.submit(work)
        self.done, self.modal = self.background_check_done, False

    def background_check_done(self, message):
        import re
        match = re.search(r"(\d+) ahead, (\d+) behind", message)
        self.sync_ahead, self.sync_behind = map(int, match.groups()) if match else (0, 0)
        self.sync_running = False
        self.sync_failed = self.sync_offline = False
        self.sync_error = ""
        from datetime import datetime
        self.prefs.setValue(f"sync/last-success/{self.repo.pk}", datetime.now().astimezone().strftime("%d %b %Y, %H:%M"))
        self.update_sync_button()

    def scanned(self, rows):
        self.rows = rows
        if rows != self.working.rows:
            self.working.files.blockSignals(True)
            self.working.display(rows)
            self.working.files.blockSignals(False)
            self.working.select(self.working.files.currentRow())
        self.update_selection()
        self.changes_detail.setCurrentIndex(int(bool(rows)))
        self.status.setText(f"{len(rows)} pending document(s)" if rows else "Unmodified · All documents match the latest saved version")

    def update_selection(self):
        files = self.working.files
        total = files.count()
        checked = sum(files.item(i).checkState() == Qt.CheckState.Checked for i in range(total))
        state = Qt.CheckState.Unchecked
        partial = bool(self.working.partial)
        if checked or partial:
            state = Qt.CheckState.Checked if checked == total else Qt.CheckState.PartiallyChecked
        self.count_label.setTristate(state == Qt.CheckState.PartiallyChecked)
        self.count_label.setCheckState(state)
        self.count_label.setEnabled(bool(total))
        self.count_label.setText(f"{total} changed file" + ("" if total == 1 else "s"))
        self.commit_btn.setEnabled(bool(checked) or partial)
        self.stash_action.setEnabled(bool(checked) and not partial)
        self.discard_action.setEnabled(bool(checked) and not partial)

    def toggle_all_files(self, checked):
        files = self.working.files
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        files.blockSignals(True)
        self.working.partial.clear()
        for index in range(files.count()):
            files.item(index).setCheckState(state)
        files.blockSignals(False)
        self.working.select(files.currentRow())
        self.update_selection()

    def remote_sync(self):
        from PySide6.QtWidgets import QInputDialog
        from .remote import Remote, synchronize
        mode, ok = QInputDialog.getItem(self, "Remote sync", "Operation", ["Clone", "Status", "Pull", "Push"], 0, False)
        if not ok:
            return
        folder = QFileDialog.getExistingDirectory(self, "Choose working copy folder")
        if not folder:
            return
        url, ok = QInputDialog.getText(self, "Remote sync", "Repository API URL from the clone page")
        if not ok:
            return
        token, ok = QInputDialog.getText(self, "Remote sync", "One-hour desktop token", QLineEdit.EchoMode.Password)
        if ok and token:
            self.run_job(lambda: synchronize(folder, Remote(url, token), mode),
                         lambda message: QMessageBox.information(self, mode, message), "Synchronizing documents…")

    def add_repo(self):
        folder = QFileDialog.getExistingDirectory(self,"Initialize or reopen a repository")
        if folder:
            self.open_folder(folder)

    def settings(self):
        from PySide6.QtWidgets import QInputDialog
        from django.conf import settings
        key = f"scan/{self.repo.pk}"
        interval, ok = QInputDialog.getInt(self, "Repository settings",
            f"History storage: {service.storage_usage(self.repo)[1]:,} of {20*1024**2:,} bytes used\nDocuments: {self.repo.root_path}\nHistory store: {settings.DATA}\n\nFull rescan interval (seconds)",
            self.prefs.value(key,20,type=int), 5, 3600)
        if ok:
            self.prefs.setValue(key,interval)
            self.next_scan = 0

    def create_repo(self):
        from PySide6.QtWidgets import QInputDialog
        parent = QFileDialog.getExistingDirectory(self,"Choose parent folder", self.prefs.value("repository_location", ""))
        if parent:
            if Repository.objects.count() >= 10:
                QMessageBox.warning(self,"Repository limit","You can create up to 10 repositories.")
                return
            name, ok = QInputDialog.getText(self,"Create repository","New folder name")
            if ok and name.strip():
                folder = Path(parent) / name.strip()
                try:
                    if folder.parent != Path(parent) or folder.resolve().parent != Path(parent).resolve():
                        raise ValueError("Enter a single folder name.")
                    description, ok = QInputDialog.getText(self,"Create repository","Description (optional)")
                    if not ok:
                        return
                    visibility, ok = QInputDialog.getItem(self,"Create repository","Visibility when published",["Private","Public"],0,False)
                    if not ok:
                        return
                    folder.mkdir()
                    def create():
                        repo = service.initialize(folder)
                        repo.desktop_description = description
                        repo.publish_public = visibility=="Public"
                        repo.save(update_fields=["desktop_description","publish_public"])
                        return repo
                    self.run_job(create,lambda r:self.reload_repos(r.pk),"Creating repository...")
                except (OSError,ValueError) as error:
                    QMessageBox.warning(self,"Create repository",str(error))

    def open_folder(self, folder):
        self.run_job(lambda: service.initialize(folder),lambda r: self.reload_repos(r.pk),"Creating baseline…")

    def selected_paths(self):
        return {r["file_path"] for i, r in enumerate(self.rows)
                if self.working.files.item(i).checkState() == Qt.CheckState.Checked}

    def changes_finished(self, _):
        self.history()
        self.next_scan = 0

    def manage_changes(self, stash):
        repo, selected = self.repo, self.selected_paths()
        expected = service.signature(self.rows)
        head_id = service.current_branch(repo).head_id
        if not stash:
            message = (f"Discard changes to {len(selected)} selected document(s)? "
                       "This removes selected new documents and restores tracked documents "
                       "to their last committed versions.")
            if QMessageBox.question(self, "Discard changes", message,
                                    defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        self.run_job(lambda: working_copy.selected_changes(repo, selected, expected, head_id, stash=stash),
                     self.changes_finished, "Stashing changes…" if stash else "Discarding changes…")

    def restore_stash(self):
        from PySide6.QtWidgets import QInputDialog
        repo = self.repo
        choices = {f"#{s.pk}  {s.branch_name}  ·  {s.created_at.astimezone():%d %b %Y, %H:%M}": s.pk
                   for s in repo.stash_set.order_by("-pk")}
        if not choices:
            QMessageBox.information(self, "Resume saved changes", "This workspace has no saved changes to resume.")
            return
        choice, ok = QInputDialog.getItem(self, "Resume saved changes", "Restore as pending changes",
                                          list(choices), 0, False)
        if ok:
            self.run_job(lambda: working_copy.restore_stash(repo, choices[choice]),
                         self.changes_finished, "Resuming saved changes…")

    def revert_commit(self):
        repo, commit_id = self.repo, self.right.currentData()
        if commit_id and QMessageBox.question(self, "Undo saved version",
                f"Save a new version that reverses #{commit_id} on {repo.active_branch}? "
                "For combined versions, this uses the first version as the starting point.",
                defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.run_job(lambda: working_copy.revert(repo, commit_id),
                         self.changes_finished, "Saving the reversed version…")

    def commit(self):
        repo, msg, expected = self.repo, self.message.text(), service.signature(self.rows)
        if not msg.strip():
            QMessageBox.information(self, "Change Summary required", "Enter a short summary of the document changes before saving this version.")
            self.message.setFocus()
            return
        selected_lines = {path: set(lines) for path, lines in self.working.partial.items()}
        selected = self.selected_paths() | selected_lines.keys()
        description = self.description.toPlainText()
        author_name = self.prefs.value("author_name", "") or local_author_name()
        author_email = self.prefs.value("author_email", "")
        def work():
            service.record(repo, msg, expected, selected=selected, description=description,
                           selected_lines=selected_lines, author_name=author_name,
                           author_email=author_email)
            return None

        def finished(error):
            self.description.clear()
            self.message.clear()
            self.history()
            self.next_scan = 0
            message = "Version saved on this computer. Upload your changes to make them available to others."
            self.status.setText(message)
            self.statusBar().showMessage(message, 15000)
            self.sync_due = 0
        if repo:
            self.run_job(work, finished, "Saving version on this computer…")

    def history(self):
        commits = branches.history(service.current_branch(self.repo).head)
        self.branch_button.set_value(self.repo.active_branch)
        self.update_sync_button()
        self.commit_list.blockSignals(True)
        self.commit_list.clear()
        for commit in commits:
            self.commit_list.addItem(f"{commit.commit_message}\n{commit.author_name or local_author_name()} · {commit.created_at.astimezone():%d %b %Y, %H:%M}")
        self.commit_list.setCurrentRow(0)
        self.commit_list.blockSignals(False)
        for box in (self.left,self.right):
            box.blockSignals(True)
            box.clear()
            for c in commits:
                box.addItem(f"#{c.pk}  {c.commit_message}  ·  {c.created_at.astimezone():%Y-%m-%d %H:%M}",c.pk)
                box.setItemData(box.count()-1,c.description,Qt.ItemDataRole.ToolTipRole)
            box.blockSignals(False)
        self.left.setCurrentIndex(min(1,len(commits)-1))
        self.fill_versions()

    def update_sync_button(self):
        if not self.repo:
            label, action = "Check for Updates", "Fetch"
        elif not self.repo.remote_url:
            label, action = "Publish Project", "Publish repository"
        elif self.sync_offline:
            label, action = "Retry Connection", self.sync_next
        elif self.sync_failed:
            label, action = "Retry Connection", self.sync_next
        elif self.sync_ahead and self.sync_behind:
            label, action = f"Sync Changes ({self.sync_ahead}↑ {self.sync_behind}↓)", "Sync"
        elif self.sync_ahead:
            label, action = f"Upload Changes ({self.sync_ahead})", "Push"
        elif self.sync_behind:
            label, action = f"Download Updates ({self.sync_behind})", "Pull"
        else:
            label, action = "Check for Updates", "Fetch"
        self.sync_next = action
        self.sync_button.set_value(label)
        self.sync_button.caption.setText("Cloud Project")
        self.sync_button.set_symbol({"Pull": "download", "Sync": "sync", "Fetch": "refresh"}.get(action, "upload"))
        self.sync_button.setProperty("attention", action in ("Publish repository", "Push", "Pull", "Sync"))
        self.sync_button.style().unpolish(self.sync_button)
        self.sync_button.style().polish(self.sync_button)
        self.sync_button.setEnabled(bool(self.repo) and not self.sync_running)
        last = self.prefs.value(f"sync/last-success/{self.repo.pk}", "") if self.repo else ""
        if self.sync_running:
            detail = "Checking for updates..."
        elif self.sync_failed or self.sync_offline:
            detail = "Unable to connect to the cloud. " + (self.sync_error or "Select to retry.")
        elif action == "Push":
            detail = f"{self.sync_ahead} saved version(s) ready to upload."
        elif action == "Pull":
            detail = f"{self.sync_behind} new version(s) available."
        elif action == "Sync":
            detail = f"{self.sync_behind} incoming and {self.sync_ahead} outgoing version(s)."
        elif last:
            detail = f"Last checked {last}. No known pending changes."
        else:
            detail = "Check for updates without changing project documents."
        self.sync_button.setToolTip(detail)

    def sync_workspace(self):
        if not self.repo:
            return
        if not self.repo.remote_url:
            self.graph_sync("Publish repository")
            return
        action = self.sync_next
        self.sync_running = True
        progress = {"Fetch": "Checking for updates...", "Push": "Uploading changes...",
                    "Pull": "Downloading updates...", "Sync": "Synchronizing changes..."}
        self.sync_button.set_value(progress.get(action, "Synchronizing changes..."))
        self.sync_button.set_symbol({"Fetch": "refresh", "Push": "upload", "Pull": "download", "Sync": "sync"}.get(action, "refresh"))
        self.sync_button.setEnabled(False)
        if action == "Fetch":
            def checked(message):
                import re
                counts = re.search(r"(\d+) ahead, (\d+) behind", message)
                self.sync_ahead, self.sync_behind = map(int, counts.groups()) if counts else (0, 0)
                self.sync_failed = False
                self.sync_offline = False
                self.sync_error = ""
                from datetime import datetime
                self.prefs.setValue(f"sync/last-success/{self.repo.pk}", datetime.now().astimezone().strftime("%d %b %Y, %H:%M"))
                self.sync_running = False
                self.sync_due = time.monotonic() + self.prefs.value("sync/interval", 300, type=int)
                self.update_sync_button()
                self.statusBar().showMessage("Update check completed.", 8000)
            self.graph_sync("Fetch", sync_done=checked, modal=False)
        elif action == "Sync":
            def fetched(_message):
                source = "remote:" + self.repo.active_branch
                repo = self.repo

                def upload_after_merge():
                    self.sync_running = True
                    self.sync_button.set_value("Uploading changes...")
                    self.sync_button.setEnabled(False)
                    self.graph_sync("Push", sync_done=lambda result: self.sync_completed(result, "Push"), modal=False)

                self.run_job(lambda: branches.plan(repo, source),
                    lambda plan: self.resolve_merge(repo, source, plan,
                        after_merge=upload_after_merge),
                    "Combining document changes...", modal=False)
            self.graph_sync("Fetch", sync_done=fetched, modal=False)
        else:
            self.graph_sync(action, sync_done=lambda message: self.sync_completed(message, action), modal=False)

    def sync_completed(self, message, action):
        self.sync_running = False
        self.sync_failed = False
        self.sync_offline = False
        self.sync_error = ""
        if action in ("Push", "Pull", "Sync"):
            self.sync_ahead = self.sync_behind = 0
            self.sync_due = time.monotonic() + self.prefs.value("sync/interval", 300, type=int)
            from datetime import datetime
            self.prefs.setValue(f"sync/last-success/{self.repo.pk}", datetime.now().astimezone().strftime("%d %b %Y, %H:%M"))
        self.update_sync_button()
        office_message = {"Push": "Your changes have been uploaded.",
                          "Pull": "Your project is up to date.",
                          "Sync": "Your project has been synchronized."}.get(action, message)
        self.statusBar().showMessage(office_message, 10000)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.sync_due = 0

    def select_commit(self, row):
        if row >= 0:
            self.right.setCurrentIndex(row)
            commit = Commit.objects.get(pk=self.right.currentData())
            parent_index = self.left.findData(commit.parent_commit_id)
            self.left.setCurrentIndex(parent_index if parent_index >= 0 else row)

    def fill_versions(self):
        self.commit_list.blockSignals(True)
        self.commit_list.setCurrentRow(self.right.currentIndex())
        self.commit_list.blockSignals(False)
        self.versions.clear()
        self.revert_btn.setEnabled(False)
        if self.right.currentData():
            c = Commit.objects.get(pk=self.right.currentData())
            self.revert_btn.setEnabled(c.parent_commit_id is not None)
            entries = c.commitfile_set.exclude(change_type="Unmodified").select_related(
                "file").prefetch_related("documentchange_set").order_by("file__file_path")
            rows = []
            for entry in entries:
                previous = service.manifest(c.parent_commit).get(entry.previous_path or entry.file.file_path)
                rows.append(dict(file_path=entry.file.file_path, previous_path=entry.previous_path,
                                 before_hash=previous.content_hash if previous else "",
                                 current_hash=entry.snapshot.content_hash if entry.snapshot else "",
                                 status=entry.change_type, pending=[
                                     (change.change_type, change.element_type, change.element_location,
                                      change.old_content, change.new_content)
                                     for change in entry.documentchange_set.all()]))
            self.versions.addItems(sorted(service.manifest(c)))
            self.historical.display(rows)
            self.sync_restore_document(self.historical.files.currentRow())

    def sync_restore_document(self, index):
        if not hasattr(self, "versions") or not 0 <= index < len(self.historical.rows):
            return
        path = self.historical.rows[index]["file_path"]
        match = self.versions.findText(path)
        if match >= 0:
            self.versions.setCurrentIndex(match)

    def compare(self):
        a,b = self.left.currentData(), self.right.currentData()
        if a and b:
            self.historical.display([])
            self.run_job(lambda: service.compare_commits(Commit.objects.get(pk=a),Commit.objects.get(pk=b)),
                         self.compared,"Comparing snapshots…")

    def compared(self, rows):
        self.historical.display(rows)
        self.status.setText(f"{len(rows)} changed document(s) between selected commits")

    def restore(self):
        path = self.versions.currentText()
        commit_id = self.right.currentData()
        if not path or not commit_id:
            return
        c = Commit.objects.get(pk=commit_id)
        if path not in service.manifest(c):
            QMessageBox.warning(self, "Restore Version", "That document is not present in the selected version.")
            self.fill_versions()
            return
        if os.name == "nt":
            warning = ("Windows will leave the current document in place and create a separate restored copy beside it. "
                       "Close the document before manually replacing the original with that copy. "
                       "Other saved versions remain in Version History.")
        else:
            warning = ("This replaces the selected document with the saved version. Unsaved changes to that document may be lost. "
                       "Other saved versions remain in Version History.")
        if self.rows:
            warning = "This project has unsaved document changes. " + warning
        if QMessageBox.question(self, "Restore Version", f"Restore {path} from version #{self.right.currentData()}?\n\n{warning}",
                                defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            def finished(restored):
                self.tabs.setCurrentIndex(0)
                self.next_scan = 0
                if os.name == "nt" and restored and Path(restored) != Path(self.repo.root_path) / path:
                    self.status.setText(f"Restored copy created: {restored}")
            self.run_job(lambda: service.restore(c,path),finished,"Restoring snapshot…")

    def closeEvent(self,event):
        self.timer.stop()
        if self.observer:
            self.observer.stop()
            self.observer.join()
        self.pool.shutdown(wait=True)
        event.accept()
