"""Smoke-test the shipped Windows binary with a clean profile and an external save."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def run():
    exe = (Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else
           Path(__file__).resolve().parents[1] / "dist/Doc-Ver/Doc-Ver.exe")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        profile = Path(temp) / "profile"
        os.environ["FOLIO_HOME"] = str(profile)
        os.environ["DJANGO_SETTINGS_MODULE"] = "folio.settings"
        args = [str(exe), "--smoke-test"]
        subprocess.run(args, check=True, timeout=40)
        assert (profile / "history.sqlite3").is_file()
        import django
        django.setup()
        from django.db import connections
        from docx import Document
        from folio import service
        docs = Path(temp) / "Documents"
        docs.mkdir()
        path = docs / "Packaged workflow.docx"
        document = Document()
        paragraph = document.add_paragraph("Baseline\nSecond line")
        document.save(path)
        repo = service.initialize(docs)
        paragraph.text = "Baseline\nExternal revision"
        document.save(path)
        subprocess.run(args, check=True, timeout=40)
        rows = service.changes(repo)
        assert len(rows) == 1 and [r for r in rows[0]["pending"] if r[1] != "Package part"] == [
            ["Modified", "Line", "2 → 2", "Second line", "External revision"]], rows
        connections.close_all()
        print("Packaged Windows application initialized, reopened, and detected the external edit.")


if __name__ == "__main__":
    run()
