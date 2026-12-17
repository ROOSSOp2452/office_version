"""Toolchain contract tests that do not require Docker or Wine."""
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
POLICY = runpy.run_path(str(ROOT / "docker/bundle-policy.py"))
ICU = runpy.run_path(str(ROOT / "docker/icu-forwarder.py"))


class BuilderTests(unittest.TestCase):
    def test_forwarders_are_derived_and_missing_exports_fail(self):
        names = {f"ucnv_test{i}" for i in range(20)}
        qt = SimpleNamespace(DIRECTORY_ENTRY_IMPORT=[SimpleNamespace(
            dll=b"ICUUC.dll", imports=[SimpleNamespace(name=name.encode()) for name in names])])
        required = ICU["required_symbols"](qt)
        self.assertEqual(required, names)
        definition = ICU["forwarding_definition"](required, names | {"unused"})
        self.assertEqual(definition.count("=icuuc74."), 20)
        with self.assertRaisesRegex(ValueError, "Missing ICU exports"):
            ICU["forwarding_definition"](required, names - {"ucnv_test0"})
        qt.DIRECTORY_ENTRY_IMPORT[0].imports.pop()
        with self.assertRaisesRegex(ValueError, "expected 20"):
            ICU["required_symbols"](qt)
        qt.DIRECTORY_ENTRY_IMPORT[0].imports.append(SimpleNamespace(name=None))
        with self.assertRaisesRegex(ValueError, "Ordinal"):
            ICU["required_symbols"](qt)

    def test_filter_checks_source_and_destination_without_removing_qt(self):
        keep = [("PySide6/Qt6Core.dll", "C:/Python/Qt6Core.dll", "BINARY")]
        entries = keep + [("nested/" + name.upper(), "C:/system32/" + name, "BINARY")
                          for name in POLICY["FORBIDDEN"]]
        entries += [("renamed.dll", "C:\\windows\\system32\\ICUUC.dll", "BINARY")]
        self.assertEqual(POLICY["filter_toc"](entries), keep)

    def test_public_directory_and_onefile_archives_reject_leaks(self):
        from PyInstaller.archive.writers import CArchiveWriter
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = root / "fixture"
            data.write_bytes(b"test data")
            bundle = root / "bundle"
            bundle.mkdir()
            (bundle / "qwindows.dll").write_bytes(b"plugin")
            self.assertIn("qwindows.dll", POLICY["verify_payload"](bundle))
            archive = root / "payload.pkg"
            CArchiveWriter(str(archive), [("qwindows.dll", str(data), True, "b")], "python313.dll")
            self.assertIn("qwindows.dll", POLICY["verify_payload"](archive))
            for name in POLICY["FORBIDDEN"]:
                with self.subTest(name=name):
                    leak = bundle / name.upper()
                    leak.write_bytes(b"leak")
                    with self.assertRaisesRegex(ValueError, "compatibility DLLs"):
                        POLICY["verify_payload"](bundle)
                    leak.unlink()
                    CArchiveWriter(str(archive), [("_internal/" + name, str(data), True, "b")], "python313.dll")
                    with self.assertRaisesRegex(ValueError, "compatibility DLLs"):
                        POLICY["verify_payload"](archive)

    def test_context_allowlist_and_source_contract_cover_all_inputs(self):
        prepare = runpy.run_path(str(ROOT / "scripts/prepare-builder.py"))
        files = set(prepare["CONTEXT_FILES"])
        allowed = {line[1:] for line in (ROOT / "docker/.dockerignore").read_text().splitlines() if line.startswith("!")}
        self.assertEqual(files, allowed)
        verifier = (ROOT / "scripts/verify-source.py").read_text()
        for name in files:
            self.assertTrue((ROOT / "docker" / name).is_file())
            self.assertIn('"docker/' + name + '"', verifier)
        for line in (ROOT / "docker/Dockerfile").read_text().splitlines():
            if line.startswith("COPY ") and "--from=" not in line:
                self.assertTrue(set(line.split()[1:-1]) <= files, line)
        contents = {name: (ROOT / "docker" / name).read_bytes() for name in files}
        fingerprint = prepare["toolchain_fingerprint"]
        original = fingerprint({"APT_SNAPSHOT": "fixed"}, contents)
        for name in files:
            changed = dict(contents, **{name: contents[name] + b"changed"})
            self.assertNotEqual(original, fingerprint({"APT_SNAPSHOT": "fixed"}, changed), name)
        self.assertNotEqual(original, fingerprint({"APT_SNAPSHOT": "different"}, contents))


if __name__ == "__main__":
    unittest.main()
