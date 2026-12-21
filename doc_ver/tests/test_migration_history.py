"""Exercise both released author-field histories against independent databases."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class MigrationHistoryTests(unittest.TestCase):
    def test_server_clone_identity_backfills_distinct_existing_repositories(self):
        code = '''
import django
django.setup()
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
targets = [("user", "0011_reserve_existing_namespaces"), ("folio", "0007_merge_author_history")]
executor = MigrationExecutor(connection)
executor.migrate(targets)
apps = executor.loader.project_state(targets).apps
Account = apps.get_model("user", "Account")
Repo = apps.get_model("user", "ManagedRepository")
owner = Account.objects.create(username="writer", email="writer@example.test", mobile="+919123456789")
first = Repo.objects.create(owner=owner, name="First", name_key="first", root_path="remote/first")
second = Repo.objects.create(owner=owner, name="Second", name_key="second", root_path="remote/second")
executor = MigrationExecutor(connection)
executor.migrate(executor.loader.graph.leaf_nodes())
from user.models import ManagedRepository
saved = list(ManagedRepository.objects.order_by("pk"))
assert len(saved) == 2
assert saved[0].clone_identity and saved[1].clone_identity
assert saved[0].clone_identity != saved[1].clone_identity
assert saved[0].name == "First" and saved[0].root_path == "remote/first"
assert saved[1].owner_id == owner.pk
connection.close()
'''
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, DJANGO_SETTINGS_MODULE='doc_ver.settings', DJANGO_SECRET_KEY='isolated-migration-test',
                       DOCVER_SQLITE_PATH=str(Path(home) / 'server.sqlite3'), DOCVER_INTERNAL_STORAGE=str(Path(home) / 'objects'))
            subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1], env=env, check=True, timeout=120)

    def check_history(self, branch):
        code = '''
import django
django.setup()
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
import sys
target = ("folio", sys.argv[1])
executor = MigrationExecutor(connection)
executor.migrate([target])
apps = executor.loader.project_state([target]).apps
repo = apps.get_model("folio", "Repository").objects.create(root_path="preserved-documents", name="Original")
commit = apps.get_model("folio", "Commit").objects.create(repository=repo, commit_message="Preserved",
    author_name="Original author", author_email="author@example.com")
executor = MigrationExecutor(connection)
executor.migrate(executor.loader.graph.leaf_nodes())
from folio.models import Commit
saved = Commit.objects.get(pk=commit.pk)
assert saved.author_name == "Original author"
assert saved.author_email == "author@example.com"
assert saved.repository.root_path == "preserved-documents"
connection.close()
'''
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, DJANGO_SETTINGS_MODULE="folio.settings", DOCVER_HOME=home, FOLIO_HOME=home)
            subprocess.run([sys.executable, "-c", code, branch], cwd=Path(__file__).resolve().parents[1],
                           env=env, check=True, timeout=120)

    def test_upgrade_from_custom_author_migration(self):
        self.check_history("0006_commit_author")

    def test_upgrade_from_generated_author_migration(self):
        self.check_history("0006_commit_author_email_commit_author_name")
