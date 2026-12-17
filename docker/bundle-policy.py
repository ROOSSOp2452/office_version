"""Wine-only compatibility libraries must never enter a public payload."""
from pathlib import Path

FORBIDDEN = frozenset({"icuuc.dll", "icuuc74.dll", "icudt74.dll", "icuin74.dll",
                       "libgcc_s_seh-1.dll", "libstdc++-6.dll"})


def forbidden(name):
    return str(name).replace("\\", "/").rsplit("/", 1)[-1].lower() in FORBIDDEN


def filter_toc(entries):
    return [entry for entry in entries if not forbidden(entry[0]) and not forbidden(entry[1])]


def verify_payload(path):
    path = Path(path)
    if path.is_dir():
        names = [str(item.relative_to(path)) for item in path.rglob("*") if item.is_file()]
    else:
        from PyInstaller.archive.readers import CArchiveReader
        names = list(CArchiveReader(str(path)).toc)
    leaked = [name for name in names if forbidden(name)]
    if leaked:
        raise ValueError("Wine compatibility DLLs in public payload: " + ", ".join(leaked))
    return names
