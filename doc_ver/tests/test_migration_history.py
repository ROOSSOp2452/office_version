"""Exercise both released author-field histories against independent databases."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class MigrationHistoryTests(unittest.TestCase):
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
