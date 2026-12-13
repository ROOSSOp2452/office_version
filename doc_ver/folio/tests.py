from pathlib import Path
import tempfile

from django.conf import settings
from django.test import TestCase, override_settings

from . import service


class StorageBoundaryTests(TestCase):
    def test_server_has_an_explicit_internal_storage_path(self):
        self.assertIsInstance(settings.DATA, Path)
        self.assertTrue(settings.DATA.is_absolute())

    def test_internal_store_ancestors_and_children_are_not_repositories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            store = root / "internal"
            child = store / "objects"
            child.mkdir(parents=True)
            with override_settings(DATA=store):
                for path in (root, store, child):
                    with self.subTest(path=path), self.assertRaisesRegex(ValueError, "separate from the history store"):
                        service.initialize(path)
                external = root / "documents"
                external.mkdir()
                repo = service.initialize(external)
                self.assertEqual(repo.root_path, str(external))
