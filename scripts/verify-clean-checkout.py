"""Test a separate candidate Git commit/archive without changing the real index.

Includes tracked and nonignored new files. Does not commit/push the user's branch.
Uses the invoking interpreter; dependency isolation is reported separately.
"""
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="docver-clean-") as directory:
        base = Path(directory)
        repo = base / "candidate"
        repo.mkdir()
        names = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"]).decode().split("\0")
        for name in sorted(set(filter(None, names))):
            source = root / name
            if not source.exists():
                continue
            if source.is_symlink():
                raise SystemExit("Review source symlink before export: " + name)
            target = repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args])
        git("init", "--quiet")
        git("add", ".")
        git("-c", "user.name=DocVer validation", "-c", "user.email=validation@invalid", "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "Temporary candidate validation")
        commit = git("rev-parse", "HEAD").decode().strip()
        subprocess.run([sys.executable, str(repo / "scripts/verify-source.py")], check=True)
        archive = base / "archive"
        archive.mkdir()
        with tarfile.open(fileobj=io.BytesIO(git("archive", "HEAD"))) as bundle:
            bundle.extractall(archive, filter="data")
        print("Testing independent candidate archive:", commit, flush=True)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", DJANGO_SECRET_KEY="isolated-export-validation",
                   DJANGO_SETTINGS_MODULE="doc_ver.settings", BUILD_SOURCE_REPOSITORY=str(repo),
                   DOCVER_INTERNAL_STORAGE=str(base / "history"), DOCVER_SQLITE_PATH=str(base / "fresh.sqlite3"))
        for name in ("PYTHONPATH", "POSTGRES_HOST", "FOLIO_HOME", "DOCVER_HOME"):
            env.pop(name, None)
        # Use the actual worker exporter against the candidate commit, not a mock.
        code = """
import django, sys
from pathlib import Path
django.setup()
from releases.worker import export_source
destination = Path(sys.argv[2])
export_source(sys.argv[1], destination)
for path in ('folio/office_view.py', 'folio/powerpoint.py', 'folio/comparison.py', 'folio/migration_operations.py', 'folio/migrations/0007_merge_author_history.py'):
    assert (destination / 'doc_ver' / path).is_file(), path
assert not (destination / 'doc_ver/doc_ver/settings.py').exists()
assert not (destination / '.env').exists()
assert (destination / 'docker/bundle-policy.py').is_file()
print('Real committed-source worker export passed')
"""
        subprocess.run([sys.executable, "-c", code, commit, str(base / "worker-source")],
                       cwd=archive / "doc_ver", env=env, check=True)
        subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], cwd=archive / "doc_ver", env=env, check=True)
        subprocess.run([sys.executable, str(archive / "scripts/test-all.py")], cwd=archive, env=env, check=True)
        print("PASS: independent Git archive, fresh SQLite migrations, real source export and complete suites")


if __name__ == "__main__":
    main()
