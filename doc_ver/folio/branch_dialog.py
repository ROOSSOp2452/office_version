"""Native branch picker and action panel for the desktop client."""

from PySide6.QtCore import Qt
from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QPushButton, QToolButton, QVBoxLayout,
)


class BranchDialog(QDialog):
    """Search and select a branch, then return an existing branch operation."""

    def __init__(self, parent, repo):
        super().__init__(parent)
        self.repo = repo
        self.action = None
        self.branch_name = None
        self.start_commit_id = None
        self.setWindowTitle("Branches")
        self.setMinimumSize(560, 430)
        self.resize(620, 500)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title = QLabel("Manage project branches")
        title.setObjectName("heading")
        layout.addWidget(title)
        self.current = QLabel(f"Current branch  ·  {repo.active_branch}")
        self.current.setObjectName("branchCurrent")
        layout.addWidget(self.current)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search branches")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        self.list.currentItemChanged.connect(self._selection_changed)
        layout.addWidget(self.list, 1)
        self._populate()

        self.create_panel = QHBoxLayout()
        self.create_panel.setSpacing(8)
        self.create_name = QLineEdit()
        self.create_name.setPlaceholderText("New branch name")
        self.create_base = QComboBox()
        self.create_base.setMinimumWidth(210)
        self._populate_bases()
        self.create_confirm = QPushButton("Create")
        self.create_confirm.setObjectName("primary")
        self.create_confirm.clicked.connect(self._create_branch)
        self.create_panel.addWidget(self.create_name, 1)
        self.create_panel.addWidget(self.create_base, 1)
        self.create_panel.addWidget(self.create_confirm)
        self.create_name.hide()
        self.create_base.hide()
        self.create_confirm.hide()
        layout.addLayout(self.create_panel)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.create_button = QPushButton("Create branch…")
        self.create_button.clicked.connect(self._toggle_create)
        actions.addWidget(self.create_button)
        actions.addStretch(1)
        self.switch_button = QPushButton("Switch")
        self.rename_button = QPushButton("Rename…")
        self.delete_button = QPushButton("Delete…")
        self.merge_button = QPushButton("Merge into current…")
        for button, action in ((self.switch_button, "Switch"), (self.rename_button, "Rename"),
                               (self.delete_button, "Delete"), (self.merge_button, "Merge")):
            button.clicked.connect(lambda checked=False, value=action: self._finish(value, self._selected_name()))
            actions.addWidget(button)
        self.more = QToolButton()
        self.more.setText("More")
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_menu = QMenu(self.more)
        self.more.setMenu(self.more_menu)
        self.more_menu.addAction("Compare with current", lambda: self._finish("Compare", self._selected_name()))
        self.more_menu.addAction("Revert latest version", lambda: self._finish("Revert latest commit", None))
        if repo.remote_url:
            self.more_menu.addSeparator()
            self.compare_remote = self.more_menu.addAction(
                "Compare published version",
                lambda: self._finish("Compare", "remote:" + (self._selected_name() or "")),
            )
            self.merge_remote = self.more_menu.addAction(
                "Merge published version into current…",
                lambda: self._finish("Merge", "remote:" + (self._selected_name() or "")),
            )
            self.rename_remote = self.more_menu.addAction(
                "Rename published branch…",
                lambda: self._finish("Rename remote branch", self._selected_name()),
            )
            self.delete_remote = self.more_menu.addAction(
                "Delete published branch…",
                lambda: self._finish("Delete remote branch", self._selected_name()),
            )
        actions.addWidget(self.more)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._selection_changed(self.list.currentItem(), None)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _populate(self):
        local = {name: head for name, head in self.repo.branch_set.values_list("name", "head_id")}
        remote = self.repo.remote_refs or {}
        names = sorted(set(local) | {name for name, key in remote.items() if key})
        from . import branches, service
        current_history = {commit.pk for commit in branches.history(service.current_branch(self.repo).head)}
        for name in names:
            is_local, is_remote = name in local, bool(remote.get(name))
            badges = []
            if name == self.repo.active_branch:
                badges.append("CURRENT")
            if name == "main":
                badges.append("DEFAULT")
            if is_local and is_remote:
                kind = "Local · Published"
            elif is_remote:
                kind = "Published branch"
            else:
                kind = "Local branch"
            if is_local:
                head_id = local[name]
                head = self.repo.commit_set.filter(pk=head_id).first() if head_id else None
            else:
                head = self.repo.commit_set.filter(wire_key=remote[name]).first()
            details = kind
            if is_local and head:
                details += "  ·  " + ("Integrated" if head.pk in current_history else "Not integrated")
            if is_local and is_remote and head and remote.get(name):
                published = self.repo.commit_set.filter(wire_key=remote[name]).first()
                if published:
                    local_history = {commit.pk for commit in branches.history(head)}
                    published_history = {commit.pk for commit in branches.history(published)}
                    details += f"  ·  {len(local_history - published_history)} ahead"
                    details += f"  ·  {len(published_history - local_history)} behind"
            if head:
                details += f"  ·  {head.commit_message}"
                if head.author_name:
                    details += f"  ·  {head.author_name}"
                details += f"  ·  {head.created_at.astimezone():%d %b %Y}"
            label = f"{'  ·  '.join(badges)}\n{name}\n{details}" if badges else f"{name}\n{details}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setData(Qt.ItemDataRole.UserRole + 1, is_local)
            item.setData(Qt.ItemDataRole.UserRole + 2, is_remote)
            item.setSizeHint(QSize(0, 58))
            self.list.addItem(item)

    def _selected_name(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _selection_changed(self, current, previous):
        selected = current is not None
        name = self._selected_name()
        is_local = bool(current and current.data(Qt.ItemDataRole.UserRole + 1))
        is_remote = bool(current and current.data(Qt.ItemDataRole.UserRole + 2))
        self.switch_button.setEnabled(selected and name != self.repo.active_branch)
        self.rename_button.setEnabled(is_local and name != "main")
        self.delete_button.setEnabled(is_local and name not in ("main", self.repo.active_branch))
        self.merge_button.setEnabled((is_local or is_remote) and name != self.repo.active_branch)
        if self.repo.remote_url:
            self.compare_remote.setEnabled(is_remote)
            self.merge_remote.setEnabled(is_remote and name != self.repo.active_branch)
            self.rename_remote.setEnabled(is_remote and name != "main")
            self.delete_remote.setEnabled(is_remote and name not in ("main", self.repo.active_branch))

    def _populate_bases(self):
        from . import branches, service
        seen = set()
        for branch in self.repo.branch_set.select_related("head").order_by("name"):
            if branch.head_id and branch.head_id not in seen:
                self.create_base.addItem(f"Branch · {branch.name}", branch.head_id)
                seen.add(branch.head_id)
                if branch.name == self.repo.active_branch:
                    self.create_base.setCurrentIndex(self.create_base.count() - 1)
        commits = {}
        for branch in self.repo.branch_set.select_related("head"):
            commits.update({commit.pk: commit for commit in branches.history(branch.head)})
        for commit in sorted(commits.values(), key=lambda value: value.pk, reverse=True):
            if commit.pk not in seen:
                self.create_base.addItem(f"Version #{commit.pk} · {commit.commit_message}", commit.pk)
                seen.add(commit.pk)

    def _toggle_create(self):
        visible = not self.create_name.isVisible()
        for widget in (self.create_name, self.create_base, self.create_confirm):
            widget.setVisible(visible)
        self.create_button.setText("Cancel create" if visible else "Create branch…")
        if visible:
            self.create_name.setFocus()

    def _create_branch(self):
        name = self.create_name.text().strip()
        if not name:
            self.create_name.setFocus()
            return
        self.action, self.branch_name = "Create", name
        self.start_commit_id = self.create_base.currentData()
        self.accept()

    def _filter(self, text):
        needle = text.casefold().strip()
        self.list.setCurrentRow(-1)
        for index in range(self.list.count()):
            item = self.list.item(index)
            item.setHidden(needle not in item.text().casefold())
        for index in range(self.list.count()):
            if not self.list.item(index).isHidden():
                self.list.setCurrentRow(index)
                break

    def _finish(self, action, name):
        if action != "Create" and not name:
            return
        item = self.list.currentItem()
        if (action in ("Merge", "Compare") and item
                and not name.startswith("remote:")
                and not item.data(Qt.ItemDataRole.UserRole + 1)):
            name = "remote:" + name
        self.action, self.branch_name = action, name
        self.accept()

