"""Run web and desktop suites in separate processes with disposable stores."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1] / "doc_ver"
with tempfile.TemporaryDirectory(prefix="docver-tests-") as temporary:
    env = dict(os.environ, DJANGO_SETTINGS_MODULE="doc_ver.settings", QT_QPA_PLATFORM="offscreen",
               PYTHONDONTWRITEBYTECODE="1", DJANGO_SECRET_KEY="isolated-test-secret-not-for-production",
               DOCVER_SQLITE_PATH=str(Path(temporary) / "empty.sqlite3"),
               DOCVER_INTERNAL_STORAGE=str(Path(temporary) / "server-history"),
               FOLIO_TEST_DATABASE=str(Path(temporary) / "web-tests.sqlite3"))
    for name in ("POSTGRES_HOST", "DOCVER_HOME", "FOLIO_HOME"):
        env.pop(name, None)
    commands = [
        [str(root.parent / "scripts/test-builder.py")],
        ["manage.py", "check"],
        ["manage.py", "makemigrations", "--check", "--dry-run"],
        ["manage.py", "test", "--noinput"],
        ["-m", "unittest", "discover", "-s", "tests", "-t", "."],
    ]
    failures = []
    for command in commands:
        print("RUN:", sys.executable, *command, flush=True)
        result = subprocess.run([sys.executable, *command], cwd=root, env=env)
        if result.returncode:
            failures.append(command)
    if failures:
        raise SystemExit("Failed checks: " + repr(failures))
