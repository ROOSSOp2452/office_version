"""Linux integration checks. Run as root with backend dependencies installed.

Uses disposable storage, never /opt/docver. Missing service accounts/group are
created for the checks and removed afterwards; existing accounts are untouched.
"""
import grp
import importlib.util
import os
from pathlib import Path
import pwd
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("provision", ROOT / "scripts/provision-host.py")
provision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provision)


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="docver-sqlite-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o755)
        for name in ("config", "secrets", "data"):
            (self.root / name).mkdir(mode=0o755)
            (self.root / name).chmod(0o755)
        self.database = self.root / "data/database/db.sqlite3"

    def provision(self):
        def relocated(value):
            value = str(value)
            return self.root / value.removeprefix("/opt/docver/") if value.startswith("/opt/docver/") else Path(value)
        with patch.object(provision, "Path", side_effect=relocated), patch.object(provision, "DATABASE", self.database):
            provision.main()

    def test_fresh_and_repeated_provisioning(self):
        self.provision()
        files = [self.root / name for name in ("config/web.env", "config/worker.env",
                 "secrets/release-signing.pem", "config/update-public-key.pem")]
        original = [p.read_bytes() for p in files]
        self.provision()
        self.assertEqual(original, [p.read_bytes() for p in files])
        self.assertEqual(self.database.stat().st_mode & 0o777, 0o660)
        self.assertEqual(self.database.parent.stat().st_mode & 0o7777, 0o2770)
        with sqlite3.connect(self.database) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_existing_database_and_secrets_preserved(self):
        self.database.parent.mkdir()
        with sqlite3.connect(self.database) as db:
            db.execute("CREATE TABLE sentinel (value TEXT)")
            db.execute("INSERT INTO sentinel VALUES ('existing production data')")
        inode = self.database.stat().st_ino
        self.provision()
        secret_line = "SMTP_PASSWORD='keep spaces # and dollar $ literally'\n"
        for name in ("web.env", "worker.env"):
            path = self.root / "config" / name
            with path.open("a") as stream:
                stream.write(secret_line + "POSTGRES_HOST=obsolete\nPOSTGRES_PASSWORD=obsolete\n")
        key = (self.root / "secrets/release-signing.pem").read_bytes()
        self.provision()
        for name in ("web.env", "worker.env"):
            text = (self.root / "config" / name).read_text()
            self.assertIn(secret_line, text)
            self.assertNotIn("POSTGRES_", text)
            self.assertEqual(text.count("DOCVER_SQLITE_PATH="), 1)
        self.assertEqual(key, (self.root / "secrets/release-signing.pem").read_bytes())
        self.assertEqual(inode, self.database.stat().st_ino)
        with sqlite3.connect(self.database) as db:
            self.assertEqual(db.execute("SELECT value FROM sentinel").fetchone()[0], "existing production data")

    def test_missing_signer_is_not_rotated(self):
        self.provision()
        (self.root / "secrets/release-signing.pem").unlink()
        with self.assertRaisesRegex(SystemExit, "restore its private-key"):
            self.provision()
        self.assertFalse((self.root / "secrets/release-signing.pem").exists())

    def test_mismatched_key_is_rejected(self):
        self.provision()
        public = self.root / "config/update-public-key.pem"
        public.write_text("mismatched public key")
        with self.assertRaisesRegex(SystemExit, "mismatch"):
            self.provision()
        self.assertEqual(public.read_text(), "mismatched public key")

    def test_migrations_accounts_and_concurrent_transactions(self):
        self.provision()
        env = dict(os.environ, DJANGO_SETTINGS_MODULE="doc_ver.settings",
                   DJANGO_SECRET_KEY="disposable-test-secret", DOCVER_SQLITE_PATH=str(self.database),
                   PYTHONDONTWRITEBYTECODE="1")
        subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"],
                       cwd=ROOT / "doc_ver", env=env, check=True, stdout=subprocess.DEVNULL)
        with sqlite3.connect(self.database) as db:
            db.execute("CREATE TABLE concurrency_probe (value INTEGER)")
            db.execute("INSERT INTO concurrency_probe VALUES (0)")
        code = '''
import os, django
os.umask(0o007)
django.setup()
from django.db import connection, transaction
with connection.cursor() as cursor:
    assert cursor.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    assert cursor.execute('PRAGMA busy_timeout').fetchone()[0] == 30000
assert connection.settings_dict['OPTIONS']['transaction_mode'] == 'IMMEDIATE'
for _ in range(20):
    with transaction.atomic():
        with connection.cursor() as cursor:
            value = cursor.execute('SELECT value FROM concurrency_probe').fetchone()[0]
            cursor.execute('UPDATE concurrency_probe SET value=%s', [value + 1])
connection.close()
'''
        # Hold the write lock while both accounts connect. WAL readers still work,
        # and waiting writers must finish without lost updates or lock failures.
        holder = sqlite3.connect(self.database, isolation_level=None)
        processes = []
        try:
            holder.execute("BEGIN IMMEDIATE")
            processes = [subprocess.Popen(["runuser", "-u", account, "--", sys.executable, "-c", code],
                         cwd=ROOT / "doc_ver", env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                         for account in ("docver-web", "docver-build")]
            time.sleep(1)
            for account in ("docver-web", "docver-build"):
                read = "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute('SELECT value FROM concurrency_probe').fetchone()[0] == 0; c.close()"
                subprocess.run(["runuser", "-u", account, "--", sys.executable, "-c", read, str(self.database)], check=True)
            holder.execute("COMMIT")
            for process in processes:
                out, error = process.communicate(timeout=60)
                self.assertEqual(process.returncode, 0, out + error)
            self.assertEqual(holder.execute("SELECT value FROM concurrency_probe").fetchone()[0], 40)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(self.database) + suffix)
                self.assertEqual(sidecar.stat().st_gid, grp.getgrnam("docver-db").gr_gid)
                self.assertEqual(sidecar.stat().st_mode & 0o777, 0o660)
        finally:
            holder.close()
            for process in processes:
                process.communicate(timeout=60)
        # Exercise creation/reopening by each identity, including rollback journals.
        probe = self.database.parent / "account-probe.sqlite3"
        provision.provision_database(probe)
        for mode in ("DELETE", "WAL"):
            for account in ("docver-web", "docver-build", "docver-web"):
                code = '''
import os, sqlite3, sys
os.umask(0o007)
c = sqlite3.connect(sys.argv[1])
c.execute('PRAGMA journal_mode=' + sys.argv[2])
c.execute('CREATE TABLE IF NOT EXISTS probe (value INTEGER)')
c.execute('INSERT INTO probe VALUES (1)')
suffixes = ('-journal',) if sys.argv[2] == 'DELETE' else ('-wal', '-shm')
for suffix in suffixes:
    assert os.stat(sys.argv[1] + suffix).st_mode & 0o660 == 0o660
c.commit()
c.close()
'''
                subprocess.run(["runuser", "-u", account, "--", sys.executable, "-c", code, str(probe), mode], check=True)

    def test_shell_syntax_and_systemd_units(self):
        scripts = sorted(ROOT.glob("scripts/*.sh")) + sorted(ROOT.glob("docker/*.sh"))
        for script in scripts:
            subprocess.run(["sh", "-n", str(script)], check=True)
        # Verify untouched unit text in a disposable systemd root. Executables
        # and docker.service are stubs: this checks definitions, not startup.
        unit_dir = self.root / "etc/systemd/system"
        unit_dir.mkdir(parents=True)
        executable_dir = self.root / "opt/docver/worker-venv/bin"
        executable_dir.mkdir(parents=True)
        for name in ("python", "gunicorn"):
            executable = executable_dir / name
            executable.write_text("#!/bin/sh\nexit 0\n")
            executable.chmod(0o755)
        (unit_dir / "sysinit.target").write_text("[Unit]\nDescription=Test sysinit\n")
        (unit_dir / "docker.service").write_text("[Service]\nExecStart=/opt/docver/worker-venv/bin/python\n")
        units = [ROOT / "deploy/docver-gunicorn.service", ROOT / "docker/docver-build-worker.service"]
        for unit in units:
            (unit_dir / unit.name).write_bytes(unit.read_bytes())
            (unit_dir / unit.name).chmod(0o644)
        subprocess.run(["systemd-analyze", "verify", "--man=no", "--root=" + str(self.root),
                        *(str(unit_dir / unit.name) for unit in units)], check=True)


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit("Run as root on a Linux test host; only disposable storage is used")
    created_users = []
    created_group = False
    try:
        try:
            grp.getgrnam("docver-db")
        except KeyError:
            subprocess.run(["groupadd", "--system", "docver-db"], check=True)
            created_group = True
        for account in ("docver-web", "docver-build"):
            try:
                user = pwd.getpwnam(account)
            except KeyError:
                subprocess.run(["useradd", "--system", "--user-group", "--no-create-home",
                                "--shell", "/usr/sbin/nologin", "--groups", "docver-db", account], check=True)
                created_users.append(account)
            else:
                if grp.getgrnam("docver-db").gr_gid not in os.getgrouplist(account, user.pw_gid):
                    raise SystemExit(f"Existing {account} lacks docver-db; run setup first")
        unittest.main(verbosity=2)
    finally:
        for account in reversed(created_users):
            subprocess.run(["userdel", account], check=True)
        if created_group:
            subprocess.run(["groupdel", "docver-db"], check=True)
