"""Brand-neutral configuration with non-destructive legacy migration."""
import os
from pathlib import Path


def data_directory(root):
    explicit = os.environ.get("DOCVER_HOME") or os.environ.get("FOLIO_HOME")
    if explicit:
        return Path(explicit).resolve()
    # Existing snapshots contain absolute paths. Reuse the old store in place,
    # rather than split history or copy a live SQLite database during upgrade.
    legacy = root / "FolioHistory"
    return legacy if legacy.exists() else root / "Doc-Ver"


def migrate_preferences(prefs):
    from PySide6.QtCore import QSettings
    if prefs.value("legacy_migrated", False, type=bool):
        return
    old = QSettings("FolioHistory", "Desktop")
    for key in old.allKeys():
        if not prefs.contains(key):
            prefs.setValue(key, old.value(key))
    prefs.setValue("legacy_migrated", True)
    prefs.sync()


def default_server():
    from .build_config import SERVER_URL
    return os.environ.get("DOCVER_SERVER_URL", SERVER_URL or 'https://doc-ver.roosso.website').strip()
