"""Exercise a real installed editor against a disposable repo, then reopen restored bytes."""
import argparse
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

parser=argparse.ArgumentParser()
parser.add_argument("editor",nargs="?")
parser.add_argument("--format",choices=["docx","xlsx","pptx"],default="docx")
options=parser.parse_args()
editor=options.editor or {"docx":"Word.Application","xlsx":"Excel.Application","pptx":"PowerPoint.Application"}[options.format]

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    os.environ["FOLIO_HOME"] = str(Path(temp)/"store")
    os.environ["DJANGO_SETTINGS_MODULE"] = "folio.settings"
    import django
    django.setup()
    from django.core.management import call_command
    from django.db import connections
    from docx import Document
    from folio import service
    from folio.monitor import observe
    call_command("migrate",verbosity=0)
    root = Path(temp)/"documents"
    root.mkdir()
    path = root/("Editor check."+options.format)
    if options.format=="xlsx":
        from openpyxl import Workbook
        doc=Workbook()
        doc.active["A1"]="Original text"
    elif options.format=="pptx":
        from pptx import Presentation
        doc=Presentation()
        slide=doc.slides.add_slide(doc.slide_layouts[1])
        slide.shapes.title.text="Original text"
    else:
        doc = Document()
        doc.add_paragraph("Original text")
        doc.add_paragraph("")
    doc.save(path)
    original = path.read_bytes()
    repo = service.initialize(root)
    baseline = repo.commit_set.get()
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    args = [str(shell),"-NoProfile","-ExecutionPolicy","Bypass","-File",
            str(Path(__file__).with_suffix(".ps1")),str(path),editor]
    event = threading.Event()
    observer = observe(root,event.set)
    try:
        subprocess.run(args,check=True,timeout=90)
        assert event.wait(8)
        rows = service.scan(repo)
        assert any("Editor revision" in r[4] for r in rows[0]["pending"])
        service.record(repo,"Editor revision",service.signature(rows))
        service.restore(baseline,path.name)
        assert path.read_bytes() == original
        subprocess.run(args+["-Verify"],check=True,timeout=90)
        print("Editor save detected, committed, restored and reopened.")
    finally:
        observer.stop()
        observer.join()
        connections.close_all()
