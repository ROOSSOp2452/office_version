from uuid import uuid4
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Verify B2 configuration and private bucket access; optionally exercise upload/read/delete."

    def add_arguments(self, parser):
        parser.add_argument("--write-test", action="store_true")

    def handle(self, *args, **options):
        if not settings.OBJECT_STORAGE_PRIMARY:
            raise CommandError("Configure DOCVER_STORAGE_BACKEND=b2.")
        backend = storages[settings.GRAPH_STORAGE_ALIAS]
        backend.private_bucket
        self.stdout.write("Private B2 bucket access verified.")
        if options["write_test"]:
            name = backend.save(f"users/_healthcheck/0/checks/{uuid4().hex}", ContentFile(b"docver storage check"))
            try:
                with backend.open(name, "rb") as stream:
                    if stream.read() != b"docver storage check":
                        raise CommandError("Storage read-back failed.")
            finally:
                backend.delete(name)
            self.stdout.write("Upload, version-specific read and delete verified.")
