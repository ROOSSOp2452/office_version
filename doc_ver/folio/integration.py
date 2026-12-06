"""Optional per-user desktop link registration for portable distributions."""
import os
from pathlib import Path
import subprocess
import sys


def desktop_entry(executable):
    value = str(executable)
    if any(c in value for c in ("\n", "\r", "\x00", "=")):
        raise ValueError("Move the application to a folder without control characters or '=' before registering links.")
    # Escape Exec quoting first, then the desktop-entry string-value escaping.
    value = value.replace("%", "%%")
    value = "".join("\\" + c if c in '\\"`$' else c for c in value).replace("\\", "\\\\")
    return ("[Desktop Entry]\nType=Application\nName=Doc-Ver\n"
            f'Exec="{value}" %u\nTerminal=false\nCategories=Office;\nMimeType=x-scheme-handler/docver;\n')


def register():
    if not getattr(sys, "frozen", False):
        raise ValueError("Desktop link registration is available in packaged applications. Install the executable in its permanent folder first.")
    executable = Path(sys.executable).resolve()
    if sys.platform == "win32":
        import winreg
        root = r"Software\Classes\docver"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, root) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:Doc-Ver")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, root + r"\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f'"{executable}" "%1"')
    elif sys.platform == "linux":
        applications = Path(os.getenv("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "applications"
        applications.mkdir(parents=True, exist_ok=True)
        target = applications / "docver.desktop"
        target.write_text(desktop_entry(executable), encoding="utf-8")
        target.chmod(0o644)
        subprocess.run(["xdg-mime", "default", target.name, "x-scheme-handler/docver"], check=True, timeout=15)
    else:
        raise ValueError("Desktop registration supports Windows and Linux.")


def show_registration(window):
    from PySide6.QtWidgets import QMessageBox
    if QMessageBox.question(window, "Desktop links", "Use this installed copy of Doc-Ver to open docver:// links for your account?") != QMessageBox.StandardButton.Yes:
        return
    try:
        register()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        QMessageBox.warning(window, "Desktop links", str(error))
    else:
        QMessageBox.information(window, "Desktop links", "Desktop links are registered. Register again if you move the application to another folder.")
