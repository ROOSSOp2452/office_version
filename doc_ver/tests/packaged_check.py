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
        from openpyxl import Workbook
        from openpyxl.styles import PatternFill
        workbook = Workbook()
        workbook.active.title = "Budget"
        workbook.active.append(["Item", "Amount", "Status"])
        workbook.active.append(["Design", 100, "Draft"])
        spreadsheet = docs / "Budget.xlsx"
        workbook.save(spreadsheet)
        repo = service.initialize(docs)
        paragraph.text = "Baseline\nExternal revision"
        document.save(path)
        workbook.active["B2"] = 150
        workbook.active["C2"] = None
        workbook.active["A2"].fill = PatternFill("solid", fgColor="4472C4")
        workbook.active["D1"] = "Owner"
        workbook.save(spreadsheet)
        subprocess.run(args, check=True, timeout=40)
        rows = service.changes(repo)
        assert len(rows) == 2, rows
        word = next(r for r in rows if r["file_path"].endswith(".docx"))
        assert [r for r in word["pending"] if r[1] != "Package part"] == [
            ["Modified", "Line", "2 → 2", "Second line", "External revision"]], rows
        excel = next(r for r in rows if r["file_path"].endswith(".xlsx"))
        changes = {(r[0], r[1], r[2]) for r in excel["pending"]}
        assert {("Modified", "Cell", "Budget!B2"), ("Deleted", "Cell", "Budget!C2"),
                ("Added", "Cell", "Budget!D1"), ("Modified", "Cell formatting", "Budget!A2")} <= changes, changes
        connections.close_all()
        print("Packaged Windows application initialized, reopened, and detected Word and Excel edits (added, deleted, modified and formatting).")


if __name__ == "__main__":
    run()
