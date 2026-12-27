import re
from pathlib import PureWindowsPath

OFFICE_SUFFIXES = {".docx", ".xlsx", ".xlsm", ".pptx"}


def is_internal_recovery_name(name):
    """Return whether a basename belongs to the atomic-restore protocol."""
    return (name.startswith(".folio-restore-") and name.endswith((".pending", ".journal")) or
            name.startswith(".folio-recovery-") and name.endswith(".pending"))


def safe_folder(folder):
    if not folder:
        return True
    parts = folder.split("/")
    return len(folder) <= 180 and all(
        re.fullmatch(r"[\w -]{1,60}", part) and part == part.strip() and not PureWindowsPath(part).is_reserved()
        for part in parts)


def safe_document_name(name):
    path = PureWindowsPath(name)
    return (bool(name) and len(name) <= 180 and path.name == name and
            path.suffix.lower() in OFFICE_SUFFIXES and not path.is_reserved() and
            not name.startswith((".", "~$")) and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name))
