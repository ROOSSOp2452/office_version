import logging
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QMainWindow, QMessageBox, QPushButton, QSplitter, QTabWidget,
    QTableView, QVBoxLayout, QWidget)
from .diff_table import DiffTable

from .actions import DesktopActions
from . import branches, service
from .models import Commit, Repository
from .monitor import observe


def panel():
    widget = QWidget()
    return widget, QVBoxLayout(widget)


def button(label, slot):
    widget = QPushButton(label)
    widget.clicked.connect(slot)
    return widget


class Comparison(QWidget):
    def __init__(self, staging=False):
        super().__init__()
        self.staging = staging
        layout = QVBoxLayout(self)
        self.files = QListWidget()
        self.summary = QLabel("No changes")
        self.summary.setWordWrap(True)
        self.grid = QTableView()
        self.model = DiffTable(self.grid)
        self.grid.setModel(self.model)
        self.grid.verticalHeader().setDefaultSectionSize(68)
        self.grid.doubleClicked.connect(self.detail)
        self.grid.verticalHeader().hide()
        for col in (2, 3):
            self.grid.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        split = QSplitter()
        split.addWidget(self.files)
        right, parts = panel()
        parts.addWidget(self.summary)
        parts.addWidget(self.grid)
        split.addWidget(right)
        split.setSizes([265, 740])
        layout.addWidget(split)
        self.rows = []
        self.files.currentRowChanged.connect(self.select)

    def display(self, rows):
        if rows == self.rows:
            return
        previous = self.files.currentRow()
        excluded = {r["file_path"] for i, r in enumerate(self.rows)
                    if self.staging and self.files.item(i).checkState() == Qt.CheckState.Unchecked}
        self.files.clear()
        self.rows = rows
        for row in rows:
            name = row["file_path"]
            if row["previous_path"]:
                name = f"{row['previous_path']} → {name}"
            self.files.addItem(f"{row['status']}   {name}")
            if self.staging:
                item = self.files.item(self.files.count()-1)
                item.setCheckState(Qt.CheckState.Unchecked if row["file_path"] in excluded else Qt.CheckState.Checked)
        if rows:
            self.files.setCurrentRow(min(max(0, previous), len(rows)-1))
        else:
            self.select(-1)

    def select(self, index):
        diff = self.rows[index]["pending"] if 0 <= index < len(self.rows) else []
        counts = Counter(f"{kind.lower()} {action.lower()}" for action, kind, *_ in diff)
        self.summary.setText("  ·  ".join(f"{n} {label}" for label,n in counts.items()) or
                             ("No line, table or media differences." if index >= 0 else "No changes"))
        self.model.show_rows(diff)

    def detail(self, index):
        action, kind, loc, a, b = self.model.rows[index.row()]
        dialog = QMessageBox(self)
        dialog.setWindowTitle(f"{action} · {kind} {loc}")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText("Original\n" + a + "\n\nRevised\n" + b)
        dialog.exec()


class Window(DesktopActions, QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Folio History")
        self.resize(1170, 720)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = self.observer = self.repo = None
        self.dirty = threading.Event()
        self.deadline = self.next_scan = 0
        self.rows = []
        self.prefs = QSettings("FolioHistory", "Desktop")
        base, layout = panel()
        self.setCentralWidget(base)
        top = QHBoxLayout()
        top.addWidget(QLabel("Repository"))
        self.repos = QComboBox()
        top.addWidget(self.repos, 1)
        top.addWidget(button("Create repository", self.create_repo))
        top.addWidget(button("Remote sync", self.graph_sync))
        top.addWidget(button("Account", self.account))
        self.branch_button = button("Branches", self.branch_actions)
        top.addWidget(self.branch_button)
        top.addWidget(button("Add folder…", self.add_repo))
        self.settings_btn = button("Settings…", self.settings)
        top.addWidget(self.settings_btn)
        layout.addLayout(top)
        self.welcome, welcome_layout = panel()
        welcome_layout.addStretch()
        title = QLabel("Track an existing document")
        title.setStyleSheet("font-size:22pt; font-weight:600;")
        welcome_layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)
        welcome_layout.addWidget(QLabel("Choose a folder containing Word, Excel or PowerPoint documents. Edit them in Office or WPS."),
                                 alignment=Qt.AlignmentFlag.AlignCenter)
        self.choose_folder = button("Choose document folder…", self.add_repo)
        self.choose_folder.setStyleSheet("background:#1859a9; color:white; border-radius:4px; padding:9px 18px;")
        welcome_layout.addWidget(self.choose_folder, alignment=Qt.AlignmentFlag.AlignCenter)
        welcome_layout.addStretch()
        layout.addWidget(self.welcome, 1)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        page, parts = panel()
        self.working = Comparison(staging=True)
        parts.addWidget(self.working)
        bar = QHBoxLayout()
        self.message = QLineEdit()
        self.message.setPlaceholderText("Describe this commit")
        bar.addWidget(self.message, 1)
        self.description = QLineEdit()
        self.description.setPlaceholderText("Optional description")
        bar.addWidget(self.description, 1)
        self.commit_btn = button("Commit selected", self.commit)
        bar.addWidget(self.commit_btn)
        parts.addLayout(bar)
        self.tabs.addTab(page, "Changes")
        history, parts = panel()
        bar = QHBoxLayout()
        self.left, self.right = QComboBox(), QComboBox()
        for label, box in (("From",self.left),("To",self.right)):
            bar.addWidget(QLabel(label))
            bar.addWidget(box, 1)
        bar.addWidget(button("Compare", self.compare))
        parts.addLayout(bar)
        self.historical = Comparison()
        self.commit_files = QComboBox()
        self.commit_files.setToolTip("Files changed by the selected destination commit")
        parts.addWidget(self.commit_files)
        parts.addWidget(self.historical)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Document at selected “To” commit"))
        self.versions = QComboBox()
        bar.addWidget(self.versions,1)
        bar.addWidget(button("Restore document…", self.restore))
        parts.addLayout(bar)
        self.tabs.addTab(history,"History")
        self.status = QLabel("Select a document folder to begin.")
        layout.addWidget(self.status)
        self.setStyleSheet("QWidget {font:10pt 'Segoe UI';}"
                           "QPushButton,QLineEdit,QComboBox {padding:6px;} QTabBar::tab {padding:8px 20px;}"
                           "QListWidget::item {padding:7px;} QHeaderView::section {padding:5px;}")
        self.right.currentIndexChanged.connect(self.fill_versions)
        self.repos.currentIndexChanged.connect(self.switch)
        self.reload_repos(self.prefs.value("repository",0,type=int))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(200)

    def reload_repos(self, selected):
        self.repos.blockSignals(True)
        self.repos.clear()
        for repo in Repository.objects.order_by("name"):
            self.repos.addItem(f"{repo.name}   ·   {repo.root_path}", repo.pk)
        self.repos.setCurrentIndex(max(0,self.repos.findData(selected)))
        self.repos.blockSignals(False)
        self.switch()

    def switch(self):
        if self.future and not self.modal:
            self.done = lambda _: None
        if self.observer:
            self.observer.stop()
            self.observer.join()
            self.observer = None
        self.repo = Repository.objects.filter(pk=self.repos.currentData()).first()
        self.rows = []
        self.working.display([])
        self.commit_btn.setEnabled(False)
        self.tabs.setVisible(self.repo is not None)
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
        self.centralWidget().setEnabled(False)
        self.status.setText(label)
        self.done, self.modal, self.future = done, modal, self.pool.submit(work)

    def tick(self):
        if self.future and self.future.done():
            job, self.future = self.future, None
            self.centralWidget().setEnabled(True)
            try:
                outcome = job.result()
                self.done(outcome)
            except Exception as error:
                logging.exception("Repository operation failed")
                self.status.setText(str(error))
                if self.modal:
                    QMessageBox.warning(self,"Repository operation",str(error))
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

    def scanned(self, rows):
        self.rows = rows
        self.working.display(rows)
        self.status.setText(f"{len(rows)} pending document(s)" if rows else "Unmodified · All documents match the latest commit")
        self.commit_btn.setEnabled(bool(rows))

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
        parent = QFileDialog.getExistingDirectory(self,"Choose parent folder")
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

    def commit(self):
        repo, msg, expected = self.repo, self.message.text(), service.signature(self.rows)
        selected = {r["file_path"] for i, r in enumerate(self.rows)
                    if self.working.files.item(i).checkState() == Qt.CheckState.Checked}
        description = self.description.text()
        def finished(_):
            self.description.clear()
            self.message.clear()
            self.history()
            self.next_scan = 0
        if repo:
            self.run_job(lambda: service.record(repo,msg,expected,selected=selected,description=description),finished,"Creating commit…")

    def history(self):
        commits = branches.history(service.current_branch(self.repo).head)
        self.branch_button.setText("Branch: " + self.repo.active_branch)
        for box in (self.left,self.right):
            box.blockSignals(True)
            box.clear()
            for c in commits:
                box.addItem(f"#{c.pk}  {c.commit_message}  ·  {c.created_at.astimezone():%Y-%m-%d %H:%M}",c.pk)
                box.setItemData(box.count()-1,c.description,Qt.ItemDataRole.ToolTipRole)
            box.blockSignals(False)
        self.left.setCurrentIndex(min(1,len(commits)-1))
        self.fill_versions()
        self.historical.display([])

    def fill_versions(self):
        self.versions.clear()
        self.commit_files.clear()
        if self.right.currentData():
            c = Commit.objects.get(pk=self.right.currentData())
            for entry in c.commitfile_set.exclude(change_type="Unmodified").select_related("file"):
                self.commit_files.addItem(f"{entry.change_type}   {entry.file.file_path}")
            self.versions.addItems(sorted(service.manifest(c)))
            self.historical.display([])

    def compare(self):
        a,b = self.left.currentData(), self.right.currentData()
        if a and b:
            self.run_job(lambda: service.compare_commits(Commit.objects.get(pk=a),Commit.objects.get(pk=b)),
                         self.compared,"Comparing snapshots…")

    def compared(self, rows):
        self.historical.display(rows)
        self.status.setText(f"{len(rows)} changed document(s) between selected commits")

    def restore(self):
        path = self.versions.currentText()
        if path and QMessageBox.question(self,"Restore document",f"Restore {path} from commit #{self.right.currentData()}?") == QMessageBox.StandardButton.Yes:
            c = Commit.objects.get(pk=self.right.currentData())
            def finished(_):
                self.tabs.setCurrentIndex(0)
                self.next_scan = 0
            self.run_job(lambda: service.restore(c,path),finished,"Restoring snapshot…")

    def closeEvent(self,event):
        self.timer.stop()
        if self.observer:
            self.observer.stop()
            self.observer.join()
        self.pool.shutdown(wait=True)
        event.accept()
