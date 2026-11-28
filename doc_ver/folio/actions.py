from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
from . import branches, graph_sync, service, session, storage
from .models import Branch, Commit
from .office_diff import compare_file


class DesktopActions:
    def show_account(self, username):
        if username:
            self.prefs.setValue("username", username)
        else:
            self.prefs.remove("username")
        self.account_button.set_value(username or "Signed out")

    def restore_account(self, server):
        username = self.prefs.value("username", "")
        def restored(name):
            self.show_account(name)
            self.status.clear()

        self.run_job(lambda: session.saved_username(server, username), restored,
                     "Checking desktop account…", modal=False)

    def account(self):
        action, ok = QInputDialog.getItem(
            self, "Desktop account", "Account", ["Sign in", "Sign out"], 0, False
        )
        if not ok:
            return
        server, ok = QInputDialog.getText(
            self,
            action,
            "Folio server address",
            text=self.prefs.value("server", "http://127.0.0.1:8000"),
        )
        if not ok:
            return
        try:
            server = session.origin(server)
        except ValueError as error:
            QMessageBox.warning(self, action, str(error))
            return

        def done(result):
            self.prefs.setValue("server", server)
            self.show_account(result["username"] if result else "")
            self.status.setText("Signed in as " + result["username"] if result else "Signed out.")
            if result:
                self.bring_to_front()

        self.run_job(
            lambda: session.login(server) if action == "Sign in" else session.logout(server),
            done,
            action,
        )

    def open_uri(self, uri):
        parts = urlsplit(uri)
        args = parse_qs(parts.query)
        if parts.scheme == "foliohistory" and parts.netloc == "clone" and args.get("url"):
            self.clone_remote(args["url"][0])

    def clone_remote(self, url=None):
        if not url:
            url, ok = QInputDialog.getText(self, "Clone repository", "Repository API URL")
            if not ok:
                return
        folder = QFileDialog.getExistingDirectory(self, "Clone into an empty folder")
        if folder:
            self.run_job(
                lambda: graph_sync.clone(folder, url),
                lambda r: self.reload_repos(r.pk),
                "Cloning repository...",
            )

    def graph_sync(self, action=None):
        repo = self.repo
        options = ["Clone", "Legacy working copy"]
        if repo:
            options = (
                ["Publish repository"] + options
                if not repo.remote_url
                else ["Status", "Fetch", "Pull", "Push", "Sync"] + options
            )
        if not action:
            action, ok = QInputDialog.getItem(self, "Remote repositories", "Operation", options, 0, False)
            if not ok:
                return
        if action == "Clone":
            self.clone_remote()
            return
        if action == "Legacy working copy":
            self.remote_sync()
            return
        if action == "Publish repository":
            description, ok = QInputDialog.getText(self, action, "Repository description",text=repo.desktop_description)
            if not ok:
                return
            visibility, ok = QInputDialog.getItem(
                self, action, "Visibility", ["Private", "Public"], int(repo.publish_public), False
            )
            if not ok:
                return
            server = session.origin(self.prefs.value("server", "http://127.0.0.1:8000"))
            work = lambda: graph_sync.publish(repo, server, description, visibility == "Public")
        else:
            work = lambda: graph_sync.synchronize(repo, graph_sync.client(repo.remote_url), action)

        def done(message):
            self.history()
            self.status.setText(message)
            self.next_scan = 0
            QMessageBox.information(self, action, message)

        self.run_job(work, done, action)

    def branch_actions(self, action=None, name=None):
        repo = self.repo
        if not repo:
            return
        actions = ["Create", "Switch", "Compare", "Merge", "Rename", "Delete", "Revert latest commit"]
        if repo.remote_url:
            actions.extend(["Rename remote branch", "Delete remote branch"])
        if not action:
            action, ok = QInputDialog.getItem(
                self, "Branches", f"Current branch: {repo.active_branch}", actions, 0, False
            )
            if not ok:
                return
        names = list(repo.branch_set.order_by("name").values_list("name", flat=True))
        if action == "Create":
            name, ok = QInputDialog.getText(self, "Create branch", "Branch name")
            if not ok:
                return
            starts = list(repo.commit_set.order_by("-pk"))
            label, ok = QInputDialog.getItem(
                self,
                "Branch starting point",
                "Commit",
                [f"{c.pk}  {c.commit_message}" for c in starts],
                0,
                False,
            )
            if not ok:
                return
            start = next(c for c in starts if str(c.pk) == label.split()[0])
            work = lambda: branches.create(repo, name, start)
        elif action in ("Rename remote branch", "Delete remote branch"):
            names = [n for n in repo.remote_refs if n != "main"]
            if not names:
                QMessageBox.information(self, action, "Fetch a published non-default branch first.")
                return
            name, ok = QInputDialog.getItem(self, action, "Published branch", names, 0, False)
            if not ok:
                return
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

                remote = graph_sync.client(repo.remote_url)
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

            def work():
                branches.materialize(repo, branches.hashes(head), branches.hashes(head.parent_commit))
                service.record(
                    repo,
                    "Revert " + head.commit_message[:230],
                    expected_files=branches.hashes(head.parent_commit),
                )

        else:
            if action == "Switch":
                names += [n for n, k in repo.remote_refs.items() if k and n not in names]
            if action in ("Compare", "Merge"):
                names.extend(
                    "remote:" + name for name in sorted(repo.remote_refs) if repo.remote_refs[name]
                )
            if name is None:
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

    def resolve_merge(self, repo, name, plan):
        left, right, _, conflicts = plan
        decisions = {}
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
            comparison.display(
                [
                    dict(
                        file_path=path,
                        previous_path="",
                        status="Conflict",
                        pending=compare_file(path, old, new),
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
                return
            if choice[0] == "Resolve text changes":

                def choose(part, index, original, current, incoming):
                    label, ok = QInputDialog.getItem(
                        self,
                        "Resolve text change",
                        f"{part}, element {index}\nBase: {original}\nCurrent: {current}\nIncoming: {incoming}",
                        ["Current", "Incoming"],
                        0,
                        False,
                    )
                    if not ok:
                        raise InterruptedError()
                    return current if label == "Current" else incoming

                try:
                    merged = (
                        merge_package(path, storage.load(base.content_hash), old, new, choose)
                        if base and old and new
                        else None
                    )
                except InterruptedError:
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
                    return
                data = Path(file).read_bytes()
                compare_file(path, None, data)
                decisions[path] = storage.store(data)
            else:
                decisions[path] = ours if choice[0] == "Current" else theirs
        self.run_job(
            lambda: branches.merge(repo, name, (left.pk, right.pk), decisions),
            lambda _: self.reload_repos(repo.pk),
            "Merging branches...",
        )
