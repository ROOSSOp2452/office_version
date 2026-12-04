"""Build a standalone Linux executable on the target Linux architecture."""
from pathlib import Path
import subprocess
import sys


def main():
    if sys.platform != "linux":
        raise SystemExit("Run this build on Linux (or inside WSL), using Linux Python.")
    root = Path(__file__).resolve().parent
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile",
        "--name", "FolioHistory", "--distpath", "dist/linux",
        "--workpath", "build/linux", "--specpath", "build/linux",
        "--additional-hooks-dir", str(root / "packaging_hooks"),
        "--collect-submodules", "folio", "--collect-data", "pptx",
        "--collect-data", "docx", "--collect-submodules", "django.templatetags",
        "--collect-submodules", "django.template", "--collect-data", "django",
        "--hidden-import", "watchdog.observers.inotify",
        "--hidden-import", "keyring.backends.SecretService",
        "--collect-submodules", "secretstorage",
        "--add-data", str(root / "folio/migrations") + ":folio/migrations",
        "--exclude-module", "tkinter", str(root / "launch.py"),
    ], cwd=root, check=True)
    print("Linux executable: " + str(root / "dist/linux/FolioHistory"))


if __name__ == "__main__":
    main()
