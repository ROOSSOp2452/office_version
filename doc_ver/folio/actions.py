from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)
from . import branches, graph_sync, service, session, storage, working_copy
from .models import Branch, Commit
from .office_diff import compare_file
from .configuration import default_server


class DesktopActions:
    def show_account(self, identity):
        self.username = identity.get("username", "")
        self.email = identity.get("email", "")
        for key, value in (("username", self.username), ("email", self.email)):
            if value:
                self.prefs.setValue(key, value)
            else:
                self.prefs.remove(key)

    def restore_account(self, server):
        username = self.prefs.value("username", "")
        email = self.prefs.value("email", "")
        def restored(identity):
            self.show_account(identity)
            self.status.clear()

        self.run_job(lambda: session.saved_identity(server, username, email), restored,
                     "Checking desktop account…")

    def account_settings(self, register=False):
        dialog = QDialog(self)
        dialog.setWindowTitle("Settings")
        dialog.setMinimumWidth(390)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        layout.addLayout(form)
        address = QLineEdit(self.prefs.value("server", default_server()))
        address.setReadOnly(bool(self.username))
        address.setMinimumWidth(245)
        address.setClearButtonEnabled(not bool(self.username))
        address.setToolTip("Select and copy the server address" if self.username else "Enter the Doc-Ver server address")
        address_row = QHBoxLayout()
        address_row.setSpacing(8)
        address_row.addWidget(address, 1)
        copy_address = QPushButton("Copy")
        copy_address.setToolTip("Copy server address")
        copy_address.clicked.connect(lambda: self._copy_server_address(address))
        address_row.addWidget(copy_address)
        form.addRow("Doc-Ver server", address_row)
        if self.username:
            email = QLabel(self.email or "Unavailable")
            email.setTextFormat(Qt.TextFormat.PlainText)
            email.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow("Signed-in email", email)
        action = "Sign out" if self.username else "Create account" if register else "Sign in"
        control = QPushButton(action)
        control.clicked.connect(dialog.accept)
        form.addRow("", control)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if not dialog.exec():
            return
        try:
            server = session.origin(address.text())
        except ValueError as error:
            QMessageBox.warning(self, action, str(error))
            return

        def done(result):
            self.prefs.setValue("server", server)
            self.show_account(result or {})
            self.status.setText("Signed in." if result else "Signed out.")
            if result:
                self.bring_to_front()
                self.graph_sync("Browse repositories")

        self.run_job(
            lambda: session.logout(server) if action == "Sign out" else session.login(server, register=True) if register else session.login(server),
            done,
            action,
        )

    def _copy_server_address(self, address):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(address.text())
        self.statusBar().showMessage("Server address copied", 2500)

    def open_uri(self, uri):
        if uri in ('docver://open', 'foliohistory://open'):
            return
        from .repository_urls import clone_uri
        try:
            url = clone_uri(uri, self.prefs.value('server', default_server()))
        except ValueError as error:
            QMessageBox.warning(self, 'Clone repository', str(error))
            return
        self.clone_remote(url)

    def clone_remote(self, url=None):
        if self.future and self.modal:
            return
        if not url:
            url, ok = QInputDialog.getText(self, "Clone repository", "HTTPS repository URL")
            if not ok:
                return
        from .repository_urls import parse_url
        server = self.prefs.value('server', default_server())
        try:
            parse_url(url, server)
        except ValueError as error:
            QMessageBox.warning(self, 'Clone repository', str(error))
            return
        folder = QFileDialog.getExistingDirectory(self, "Clone into an empty folder")
        if folder:
            if QMessageBox.question(self, 'Confirm clone', f'Clone {url}\ninto {folder}?') != QMessageBox.StandardButton.Yes:
                return
            from queue import Queue, Empty
            from threading import Event
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QProgressDialog
            cancelled, finished, updates = Event(), Event(), Queue()
            dialog = QProgressDialog('Resolving repository', 'Cancel', 0, 0, self)
            dialog.setWindowTitle('Clone repository')
            dialog.setMinimumDuration(0)
            dialog.canceled.connect(cancelled.set)
            timer = QTimer(dialog)
            def refresh():
                try:
                    while True:
                        dialog.setLabelText(updates.get_nowait())
                except Empty:
                    pass
                if finished.is_set():
                    timer.stop()
                    dialog.close()
                    dialog.deleteLater()
            timer.timeout.connect(refresh)
            timer.start(100)
            def work():
                try:
                    return graph_sync.clone(folder, url, trusted_server=server,
                        progress=updates.put, cancelled=cancelled.is_set)
                finally:
                    finished.set()
            self.run_job(work, lambda r: self.reload_repos(r.pk), 'Cloning repository...')

    def graph_sync(self, action=None, sync_done=None, modal=True):
        repo = self.repo
        options = ["Browse repositories", "Clone", "Legacy working copy"]
        if repo:
            options = (
                ["Publish repository"] + options
                if not repo.remote_url
                else ["Status", "Fetch", "Pull", "Push", "Sync", "Repository settings", "Merge requests"] + options
            )
        if not action:
            action, ok = QInputDialog.getItem(self, "Remote repositories", "Operation", options, 0, False)
            if not ok:
                return
        if action == "Browse repositories":
            server = session.origin(self.prefs.value("server", default_server()))
            def choose(data):
                namespaces = ["All accounts"] + sorted({r["namespace"] for r in data["repositories"]} | {o["organization__slug"] for o in data["organizations"]})
                chooser = QDialog(self)
                chooser.setWindowTitle("Choose an account")
                chooser.setMinimumWidth(390)
                chooser_layout = QVBoxLayout(chooser)
                chooser_layout.setContentsMargins(18, 16, 18, 14)
                chooser_layout.setSpacing(12)
                prompt = QLabel("Choose a personal or organization account to browse.")
                chooser_layout.addWidget(prompt)
                account = QComboBox()
                account.addItems(namespaces)
                account.setMinimumHeight(32)
                chooser_layout.addWidget(account)
                chooser_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                chooser_buttons.accepted.connect(chooser.accept)
                chooser_buttons.rejected.connect(chooser.reject)
                chooser_layout.addWidget(chooser_buttons)
                ok = chooser.exec()
                namespace = account.currentText()
                if not ok:
                    return
                rows = [r for r in data["repositories"] if namespace == "All accounts" or r["namespace"] == namespace]
                if not rows:
                    QMessageBox.information(self, "Repositories", "No accessible repositories in this account.")
                    return
                labels = [f"{r['namespace']}/{r['name']} ({r['role']}; {r['category']})" for r in rows]
                label, ok = QInputDialog.getItem(self, "Repositories", "Select repository to clone", labels, 0, False)
                if ok:
                    row = rows[labels.index(label)]
                    self.clone_remote(server + row.get('clone_path', row['api_url']))
            self.run_job(lambda: graph_sync.collaboration_listing(server), choose, "Loading authorized repositories...")
            return
        if action in ("Repository settings", "Merge requests"):
            import webbrowser
            parts = urlsplit(repo.remote_url)
            pk = repo.remote_identity.get('repository') or parts.path.rstrip("/").split("/")[-1]
            suffix = "collaboration" if action == "Repository settings" else "branches"
            webbrowser.open(f"{parts.scheme}://{parts.netloc}/repositories/{pk}/{suffix}/")
            return
        if action == "Clone":
            self.clone_remote()
            return
        if action == "Legacy working copy":
            self.remote_sync()
            return
        if action == "Publish repository":
            self.publish_to_owner(repo)
            return
        work = lambda: graph_sync.synchronize(repo, graph_sync.client(repo.remote_url,
            trusted_server=self.prefs.value('server', default_server()), identity=repo.remote_identity), action)

        def done(message):
            self.history()
            self.status.setText(message)
            self.next_scan = 0
            if sync_done:
                sync_done(message)
            elif action == "Fetch":
                self.statusBar().showMessage(message, 8000)
            else:
                QMessageBox.information(self, action, message)

        self.run_job(work, done, action, modal=modal)

    def branch_actions(self, action=None, name=None):
        repo = self.repo
        if not repo:
            return
        start_commit_id = None
        if not action:
            from .branch_dialog import BranchDialog
            dialog = BranchDialog(self, repo)
            if not dialog.exec():
                return
            action, name = dialog.action, dialog.branch_name
            start_commit_id = dialog.start_commit_id
        names = list(repo.branch_set.order_by("name").values_list("name", flat=True))
        if action == "Create":
            if start_commit_id:
                start = repo.commit_set.get(pk=start_commit_id)
            else:
                name, ok = QInputDialog.getText(self, "Create branch", "Branch name")
                if not ok:
                    return
                starts = list(repo.commit_set.order_by("-pk"))
                label, ok = QInputDialog.getItem(
                    self, "Branch starting point", "Commit",
                    [f"{c.pk}  {c.commit_message}" for c in starts], 0, False,
                )
                if not ok:
                    return
                start = next(c for c in starts if str(c.pk) == label.split()[0])
            work = lambda: branches.create(repo, name, start)
        elif action in ("Rename remote branch", "Delete remote branch"):
            remote_name = name
            names = [n for n in repo.remote_refs if n != "main"]
            if not names:
                QMessageBox.information(self, action, "Fetch a published non-default branch first.")
                return
            if not remote_name:
                remote_name, ok = QInputDialog.getItem(self, action, "Published branch", names, 0, False)
                if not ok:
                    return
            name = remote_name
            payload = dict(branch=name, base=repo.remote_refs[name])
            if action == "Rename remote branch":
                target, ok = QInputDialog.getText(self, action, "New remote branch name")
                if not ok:
                    return
                payload.update(operation="rename", target=target)
            else:
                if (
                    QMessageBox.question(self, action, "Delete published branch " + name + "?")
                    != QMessageBox.StandardButton.Yes
                ):
                    return
                payload["operation"] = "delete"

            def work():
                import json

                remote = graph_sync.client(repo.remote_url, trusted_server=self.prefs.value('server', default_server()), identity=repo.remote_identity)
                graph = json.loads(
                    remote.request("graph/", json.dumps(payload).encode(), "application/json")
                )
                repo.remote_refs = graph["refs"]
                repo.save(update_fields=["remote_refs"])

        elif action == "Revert latest commit":
            head = service.current_branch(repo).head
            if not head or not head.parent_commit:
                QMessageBox.information(self, action, "Select a branch with a non-baseline commit.")
                return
            if (
                QMessageBox.question(self, action, "Reverse " + head.commit_message + "?")
                != QMessageBox.StandardButton.Yes
            ):
                return

            work = lambda: working_copy.revert(repo, head.pk)

        else:
            if action == "Switch":
                names += [n for n, k in repo.remote_refs.items() if k and n not in names]
            if action in ("Compare", "Merge"):
                names.extend(
                    "remote:" + name for name in sorted(repo.remote_refs) if repo.remote_refs[name]
                )
            if name is None and action != "Revert latest commit":
                name, ok = QInputDialog.getItem(self, action, "Branch", names, 0, False)
                if not ok:
                    return
            if action == "Delete":
                if (
                    QMessageBox.question(self, action, "Delete branch " + name + "?")
                    != QMessageBox.StandardButton.Yes
                ):
                    return
                work = lambda: branches.remove(repo, name)
            elif action == "Rename":
                new, ok = QInputDialog.getText(self, action, "New name")
                if not ok:
                    return
                work = lambda: branches.rename(repo, name, new)
            elif action == "Switch":

                def work():
                    from django.db import transaction

                    with transaction.atomic():
                        if not repo.branch_set.filter(name=name).exists():
                            branches.create(
                                repo, name, repo.commit_set.get(wire_key=repo.remote_refs[name])
                            )
                        branches.checkout(repo, name)

            elif action == "Compare":
                head = (
                    repo.commit_set.get(wire_key=repo.remote_refs[name[7:]])
                    if name.startswith("remote:")
                    else Branch.objects.get(repository=repo, name=name).head
                )
                self.tabs.setCurrentIndex(1)
                self.run_job(
                    lambda: service.compare_commits(service.current_branch(repo).head, head),
                    self.compared,
                    "Comparing branches...",
                )
                return
            else:
                self.run_job(
                    lambda: branches.plan(repo, name),
                    lambda plan: self.resolve_merge(repo, name, plan),
                    "Reviewing merge...",
                )
                return
        self.run_job(work, lambda _: self.reload_repos(repo.pk), action)

    def resolve_merge(self, repo, name, plan, after_merge=None):
        left, right, _, conflicts = plan
        from PySide6.QtWidgets import QAbstractItemView, QHeaderView
        from .window import Comparison

        left_files = service.manifest(left)
        _, _, result_files, _ = plan
        affected = []
        for path in sorted(left_files.keys() | result_files.keys() | conflicts.keys()):
            before = left_files.get(path)
            after = result_files.get(path)
            if before == after and path not in conflicts:
                continue
            if path in conflicts:
                kind = "Conflict"
            elif before is None:
                kind = "Added"
            elif after is None:
                kind = "Deleted"
            else:
                kind = "Modified"
            after_hash = conflicts[path][1] if path in conflicts else after or ""
            affected.append((path, kind, before.content_hash if before else "", after_hash))

        review = QDialog(self)
        review.setWindowTitle("Review branch merge")
        review.setMinimumSize(680, 440)
        review.resize(780, 520)
        review_layout = QVBoxLayout(review)
        review_layout.setContentsMargins(20, 18, 20, 16)
        review_layout.setSpacing(12)
        heading = QLabel(f"{name}  →  {repo.active_branch}")
        heading.setObjectName("heading")
        review_layout.addWidget(heading)
        summary = QLabel(
            f"Review {len(affected)} affected document(s). "
            f"{len(conflicts)} need a resolution." if conflicts else
            f"{len(affected)} document(s) can be merged automatically into {repo.active_branch}."
        )
        summary.setWordWrap(True)
        review_layout.addWidget(summary)
        table = QTableWidget(len(affected), 2)
        table.setHorizontalHeaderLabels(["Document", "Change"])
        table.verticalHeader().hide()
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        for row, (path, kind, _, _) in enumerate(affected):
            table.setItem(row, 0, QTableWidgetItem(path))
            table.setItem(row, 1, QTableWidgetItem(kind))
        if affected:
            table.selectRow(0)
        review_layout.addWidget(table, 1)
        controls = QHBoxLayout()
        inspect = QPushButton("Compare selected document")
        inspect.setEnabled(bool(affected))
        controls.addWidget(inspect)
        controls.addStretch(1)
        review_layout.addLayout(controls)

        def inspect_selected():
            row = table.currentRow()
            if row < 0:
                return
            path, kind, before_hash, after_hash = affected[row]
            before = storage.load(before_hash) if before_hash else None
            after = storage.load(after_hash) if after_hash else None
            comparison_dialog = QDialog(review)
            comparison_dialog.setWindowTitle(f"Compare document · {path}")
            comparison_dialog.setMinimumSize(760, 460)
            comparison_dialog.resize(980, 600)
            comparison_layout = QVBoxLayout(comparison_dialog)
            comparison = Comparison()
            comparison.display([dict(
                file_path=path, previous_path="", status=kind,
                before_hash=before_hash, current_hash=after_hash,
                pending=compare_file(path, before, after),
            )])
            comparison_layout.addWidget(comparison)
            close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            close.rejected.connect(comparison_dialog.reject)
            comparison_layout.addWidget(close)
            comparison_dialog.exec()

        inspect.clicked.connect(inspect_selected)
        review_buttons = QDialogButtonBox()
        proceed = review_buttons.addButton(
            "Resolve conflicts…" if conflicts else "Merge documents",
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        proceed.setObjectName("primary")
        cancel = review_buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        proceed.clicked.connect(review.accept)
        cancel.clicked.connect(review.reject)
        review_layout.addWidget(review_buttons)
        if not review.exec():
            if after_merge and hasattr(self, "sync_running"):
                self.sync_running = False
                self.update_sync_button()
            return

        decisions = {}

        def cancel_resolution():
            if after_merge and hasattr(self, "sync_running"):
                self.sync_running = False
                self.update_sync_button()

        for path, (ours, theirs) in conflicts.items():
            old = storage.load(ours) if ours else None
            new = storage.load(theirs) if theirs else None
            from PySide6.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox
            from .window import Comparison

            dialog = QDialog(self)
            dialog.setWindowTitle("Resolve " + path)
            dialog.resize(900, 500)
            layout = QVBoxLayout(dialog)
            comparison = Comparison()
            excel_conflicts = set()
            if path.lower().endswith((".xlsx", ".xlsm")) and old and new:
                ancestor_ids = {c.pk for c in branches.history(left)}
                ancestor = next((c for c in branches.history(right) if c.pk in ancestor_ids), None)
                base_snapshot = service.manifest(ancestor).get(path)
                if base_snapshot:
                    original = storage.load(base_snapshot.content_hash)
                    current_changes = {(r[1], r[2]): r[4] for r in compare_file(path, original, old)}
                    excel_conflicts = {(r[1], r[2]) for r in compare_file(path, original, new)
                                       if (r[1], r[2]) in current_changes and current_changes[r[1], r[2]] != r[4]}
            comparison_rows = compare_file(path, old, new)
            for row in comparison_rows:
                if (row[1], row[2]) in excel_conflicts:
                    row[0] = "Conflict"
            comparison.display(
                [
                    dict(
                        file_path=path,
                        previous_path="",
                        status="Conflict",
                        before_hash=ours or "", current_hash=theirs or "",
                        pending=comparison_rows,
                    )
                ]
            )
            layout.addWidget(comparison)
            buttons = QDialogButtonBox()
            choice = []
            options = ["Current", "Incoming", "Choose merged document"]
            from .merging import merge_package

            ancestor_ids = {c.pk for c in branches.history(left)}
            ancestor = next((c for c in branches.history(right) if c.pk in ancestor_ids), None)
            base = service.manifest(ancestor).get(path)
            if (
                base
                and old
                and new
                and merge_package(
                    path, storage.load(base.content_hash), old, new, lambda part, i, a, b, c: b
                )
            ):
                options.insert(2, "Resolve text changes")
            for label in options:
                btn = buttons.addButton(label, QDialogButtonBox.ButtonRole.ActionRole)
                btn.clicked.connect(lambda checked=False, v=label: (choice.append(v), dialog.accept()))
            buttons.addButton(QDialogButtonBox.StandardButton.Cancel).clicked.connect(dialog.reject)
            layout.addWidget(buttons)
            if not dialog.exec():
                cancel_resolution()
                return
            if choice[0] == "Resolve text changes":

                def choose(part, index, original, current, incoming):
                    label, ok = QInputDialog.getItem(
                        self,
                        "Resolve text change",
                        f"{part}, element {index}\nBase: {original}\nCurrent: {current}\nIncoming: {incoming}",
                        ["Current", "Incoming", "Manual value"] if path.lower().endswith((".xlsx", ".xlsm")) else ["Current", "Incoming"],
                        0,
                        False,
                    )
                    if not ok:
                        raise InterruptedError()
                    if label == "Manual value":
                        value, ok = QInputDialog.getText(self, "Resolve Excel cell", "Value (prefix = for formula, apostrophe for text)")
                        if not ok:
                            raise InterruptedError()
                        return value
                    return current if label == "Current" else incoming

                try:
                    merged = (
                        merge_package(path, storage.load(base.content_hash), old, new, choose)
                        if base and old and new
                        else None
                    )
                except InterruptedError:
                    cancel_resolution()
                    return
                if merged is None:
                    QMessageBox.information(
                        self,
                        "Manual resolution",
                        "Structure or formatting changed. Choose a complete version or a manually merged document.",
                    )
                    return
                decisions[path] = storage.store(merged)
            elif choice[0] == "Choose merged document":
                file, _ = QFileDialog.getOpenFileName(
                    self,
                    "Select resolved document",
                    filter="Office document (*" + Path(path).suffix + ")",
                )
                if not file:
                    cancel_resolution()
                    return
                data = Path(file).read_bytes()
                compare_file(path, None, data)
                decisions[path] = storage.store(data)
            else:
                decisions[path] = ours if choice[0] == "Current" else theirs
        def merged(_):
            self.reload_repos(repo.pk)
            if after_merge:
                after_merge()

        self.run_job(
            lambda: branches.merge(repo, name, (left.pk, right.pk), decisions),
            merged,
            "Combining changes...",
        )

    def publish_to_owner(self, repo):
        server = session.origin(self.prefs.value("server", default_server()))
        def choose(data):
            organizations = [o for o in data["organizations"] if o["can_create"]]
            labels = ["Personal account"] + [o["organization__name"] for o in organizations]
            label, ok = QInputDialog.getItem(self, "Publish repository", "Repository owner", labels, 0, False)
            if not ok:
                return
            index = labels.index(label)
            organization = organizations[index - 1]["organization_id"] if index else None
            description, ok = QInputDialog.getText(self, "Publish repository", "Description", text=repo.desktop_description)
            if not ok:
                return
            visibility, ok = QInputDialog.getItem(self, "Publish repository", "Visibility", ["Private", "Public"], int(repo.publish_public), False)
            if not ok:
                return
            def published(message):
                self.history()
                self.status.setText(message)
            self.run_job(lambda: graph_sync.publish(repo, server, description, visibility == "Public", organization), published, "Publishing repository...")
        self.run_job(lambda: graph_sync.collaboration_listing(server), choose, "Loading repository owners...")
