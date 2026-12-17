"""Build-time gates; deliberately never create a QApplication under Wine."""
import ctypes
import importlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def main():
    windows = sys.platform == "win32"
    expected = (3, 13, 5) if windows else (3, 12, 3)
    if sys.version_info[:3] != expected:
        raise RuntimeError(f"Unexpected Python: {sys.version}; expected {expected}")
    for args in (("--version",), ("-m", "pip", "--version"), ("-m", "pip", "check"), ("-m", "PyInstaller", "--version")):
        subprocess.run([sys.executable, *args], check=True, timeout=120)
    if windows:
        icu = ctypes.WinDLL("icuuc.dll")
        icu.ucnv_countAvailable.argtypes = []
        icu.ucnv_countAvailable.restype = ctypes.c_int32
        converters = icu.ucnv_countAvailable()
        if converters != 232:
            raise RuntimeError(f"Expected full ICU data (232 converters), got {converters}")
        print("ICU converters:", converters, flush=True)
    for module in ("PySide6.QtCore", "PySide6.QtWidgets", "PySide6.QtPdf", "PySide6.QtWebEngineWidgets",
                   "django", "lxml.etree", "docx", "pptx", "openpyxl", "cryptography", "keyring", "watchdog"):
        importlib.import_module(module)
    if not windows:
        importlib.import_module("secretstorage")
    tools = Path(__file__).resolve().parent
    policy = runpy.run_path(str(tools / "bundle-policy.py"))
    with tempfile.TemporaryDirectory(prefix="docver-smoke-") as temporary:
        root = Path(temporary)
        (root / "smoke.py").write_text(
            "from PySide6 import QtCore, QtWidgets\nprint('Qt smoke:', QtCore.qVersion())\n", encoding="utf-8")
        env = dict(os.environ, DOCVER_SMOKE_ROOT=str(root), PYINSTALLER_CONFIG_DIR=str(root / "cache"))
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", str(root / "dist"),
                        "--workpath", str(root / "build"), str(tools / "smoke.spec")], env=env, check=True, timeout=600)
        bundle = root / "dist/qt-smoke"
        if windows:
            names = policy["verify_payload"](bundle)
            if not any(Path(name).name.lower() == "qwindows.dll" for name in names):
                raise RuntimeError("Missing Qt Windows platform plugin")
            installer = root / "smoke.iss"
            installer.write_text('[Setup]\nAppName=DocVer smoke\nAppVersion=1.0\n'
                                 'DefaultDirName={tmp}\\DocVer-smoke\nPrivilegesRequired=lowest\n'
                                 'Uninstallable=no\n[Files]\nSource: "' + str(bundle / '*') +
                                 '"; DestDir: "{app}"; Flags: recursesubdirs\n', encoding="utf-8")
            subprocess.run(["C:/InnoSetup/ISCC.exe", "/O" + str(root / "installer"), str(installer)], check=True, timeout=300)
        else:
            subprocess.run([str(bundle / "qt-smoke")], check=True, timeout=120)


if __name__ == "__main__":
    main()
