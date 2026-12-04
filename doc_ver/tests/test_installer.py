"""Check uninstall directory safety without touching an installed application."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


@unittest.skipUnless(os.name == "nt", "Windows installer")
class UninstallTests(unittest.TestCase):
    def test_version_selection_and_junction_rejection(self):
        root = Path(__file__).resolve().parents[1]
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with TemporaryDirectory() as temp:
            temp = Path(temp)
            harness = temp / "Check.cs"
            harness.write_text('''
using System;
using System.IO;
class Check {
    static int Main(string[] args) {
        try {
            var folders = Uninstall.VersionFolders(args[0]);
            if (args[1] == "linked") return 1;
            return folders.Length == 1 && Path.GetFileName(folders[0]) ==
                "app-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" ? 0 : 2;
        } catch (IOException) { return args[1] == "linked" ? 0 : 3; }
    }
}
''', encoding="utf-8")
            executable = temp / "Check.exe"
            subprocess.run([str(compiler), "/nologo", "/target:exe", "/main:Check",
                            "/reference:System.Windows.Forms.dll", "/out:" + str(executable),
                            str(harness), str(root / "packaging_hooks/Uninstall.cs")], check=True)
            install = temp / "installation"
            version = install / ("app-" + "a" * 32)
            version.mkdir(parents=True)
            (install / "documents").mkdir()
            (install / "app-not-a-version").mkdir()
            subprocess.run([str(executable), str(install), "normal"], check=True)
            outside = temp / "history"
            outside.mkdir()
            sentinel = outside / "keep.txt"
            sentinel.write_text("history", encoding="utf-8")
            junction = version / "linked"
            subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                           check=True, capture_output=True)
            try:
                subprocess.run([str(executable), str(install), "linked"], check=True)
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "history")
            finally:
                junction.rmdir()
