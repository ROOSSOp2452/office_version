from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parent
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--onedir",
                "--name", "Doc-Ver", "--icon", str(root.parent / "desktop/docver.ico"), "--additional-hooks-dir", "packaging_hooks",
                "--collect-submodules", "folio", "--collect-data", "pptx", "--collect-data", "docx",
                "--collect-submodules", "django.templatetags",
                "--collect-submodules", "django.template",
                "--collect-data", "django",
                "--hidden-import", "watchdog.observers.read_directory_changes",
                "--add-data", "folio/migrations/*.py:folio/migrations",
                "--exclude-module", "tkinter", "launch.py"], cwd=root, check=True)

from packaging_hooks.installer import build
build(root)
