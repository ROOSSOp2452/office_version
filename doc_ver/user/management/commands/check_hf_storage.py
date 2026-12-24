from hashlib import sha256
from uuid import uuid4
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Verify private Hugging Face Bucket access and exercise upload/read/delete."

    def add_arguments(self, parser):
        parser.add_argument("--write-test", action="store_true")
        parser.add_argument("--read-only", action="store_true")

    def handle(self, *args, **options):
        if settings.STORAGE_BACKEND != "huggingface":
            raise CommandError("Configure STORAGE_BACKEND=huggingface and its private bucket credentials.")
        backend = storages[settings.GRAPH_STORAGE_ALIAS]
        metadata = backend.info
        self.stdout.write(f"Hugging Face bucket access verified: {metadata.id}.")
        if options["write_test"] or not options["read_only"]:
            payload = b"docver Hugging Face storage diagnostic"
            name = backend.save(f"users/_diagnostics/0/checks/{uuid4().hex}", ContentFile(payload))
            try:
                if not backend.exists(name):
                    raise CommandError("Storage existence check failed.")
                with backend.open(name, "rb") as stream:
                    downloaded = stream.read()
                    if sha256(downloaded).digest() != sha256(payload).digest():
                        raise CommandError("Storage read-back failed.")
            finally:
                backend.delete(name)
            self.stdout.write("Upload, read and delete verified.")
