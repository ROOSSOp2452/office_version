import os
import time
from pathlib import Path
from queue import Empty

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer


from .office_names import OFFICE_SUFFIXES, is_internal_recovery_name


def supported(path):
    return (path.suffix.lower() in OFFICE_SUFFIXES and not path.name.startswith(("~", "."))
            and not is_internal_recovery_name(path.name))


def inventory(root):
    def fail(error):
        raise error
    found = {}
    for directory, folders, files in os.walk(root, onerror=fail):
        parent = Path(directory)
        folders[:] = [f for f in folders if f.casefold() not in {".git", ".folio", ".svn"} and not (parent/f).is_symlink() and not (parent/f).is_junction()]
        for name in files:
            path = parent / name
            if supported(path) and not path.is_symlink():
                stat = path.stat()
                found[path.relative_to(root).as_posix()] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    return found


def stable_files(root):
    before = inventory(root)
    time.sleep(0.45)
    if before != inventory(root):
        raise OSError("Documents are being saved. Waiting for a stable copy.")
    return before


class Events(FileSystemEventHandler):
    def __init__(self, notify):
        self.notify = notify

    def on_any_event(self, event):
        if event.event_type in {"created", "modified", "deleted", "moved"} and (
            event.is_directory or any(supported(Path(p)) for p in
                                      (event.src_path, getattr(event, "dest_path", "")))):
            self.notify()


def observe(root, notify):
    # Missing/removable working folders must fall back to scans, not crash startup.
    if not Path(root).is_dir():
        raise FileNotFoundError(f"Working folder is unavailable: {root}")
    observer = Observer()
    observer.schedule(Events(notify), str(root), recursive=True)
    try:
        observer.start()
    except (OSError, Empty) as error:
        observer.stop()
        if observer.is_alive():
            observer.join(timeout=5)
        raise OSError(f"Cannot start filesystem monitor: {root}") from error
    return observer
