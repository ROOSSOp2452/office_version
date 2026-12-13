"""Start the Linux bundle with an isolated store and no display requirement."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    if sys.platform != "linux":
        raise SystemExit("Run this check on Ubuntu 24.04 with an extracted Docker artifact.")
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m tests.linux_packaged_check /path/to/DocVer-linux-x64")
    executable = Path(sys.argv[1]).resolve(strict=True)
    with executable.open("rb") as stream:
        assert stream.read(4) == b"\x7fELF", "Expected a native Linux ELF executable"
    with TemporaryDirectory(prefix="folio-linux-check-") as temporary:
        env = dict(os.environ, DOCVER_HOME=temporary, FOLIO_HOME=temporary, QT_QPA_PLATFORM="offscreen")
        subprocess.run([str(executable), "--smoke-test"], cwd=temporary,
                       env=env, check=True, timeout=120)
        with sqlite3.connect(Path(temporary) / "history.sqlite3") as database:
            assert database.execute("SELECT COUNT(*) FROM django_migrations").fetchone()[0] > 0
    print("Linux executable started and initialized its history database successfully.")


if __name__ == "__main__":
    main()
