"""Retry deletions, expire staged uploads, and reconcile abandoned immutable writes."""
from datetime import timedelta
import re
from django.conf import settings
from django.core.files.storage import storages
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from user.models import Account, Organization, GraphObject, PendingObjectDeletion, PendingUpload
from user.object_store import delete_pending


MANAGED_KEY = re.compile(r"^(users|organizations)/[0-9]+/(repositories/[0-9a-f-]{36}/objects|assets/(picture|logo)|uploads)/[0-9a-f]{64}$")


class Command(BaseCommand):
    help = "Preview/retry deletion jobs and expired drafts; optionally find old, unreferenced bucket objects."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--orphans", action="store_true")
        parser.add_argument("--min-age-hours", type=int, default=48)

    def handle(self, *args, **options):
        if options["min_age_hours"] < 24:
            raise CommandError("Use an orphan grace period of at least 24 hours.")
        expired = PendingUpload.objects.filter(expires__lte=timezone.now())
        self.stdout.write(f"Expired uploads: {expired.count()}; pending deletions: {PendingObjectDeletion.objects.count()}")
        if options["apply"]:
            with transaction.atomic():
                expired.delete()
            for pk in PendingObjectDeletion.objects.values_list("pk", flat=True).iterator():
                delete_pending(pk)
        if options["orphans"]:
            if not settings.OBJECT_STORAGE_PRIMARY:
                raise CommandError("Orphan reconciliation requires configured primary object storage.")
            alias = settings.GRAPH_STORAGE_ALIAS
            backend = storages[alias]
            before = timezone.now() - timedelta(hours=options["min_age_hours"])
            count = 0
            for prefix in ("users/", "organizations/"):
                for key, reference, modified in backend.versions(prefix):
                    if not modified or modified >= before or not MANAGED_KEY.fullmatch(key):
                        continue
                    # Check live DB references per candidate, not a stale startup snapshot.
                    if (GraphObject.objects.filter(storage_alias=alias, storage_name=reference).exists()
                        or Account.objects.filter(picture_storage__storage_alias=alias, picture_storage__storage_name=reference).exists()
                        or Organization.objects.filter(logo_storage__storage_alias=alias, logo_storage__storage_name=reference).exists()
                        or PendingUpload.objects.filter(descriptor__storage_alias=alias, descriptor__storage_name=reference).exists()):
                        continue
                    count += 1
                    if options["apply"]:
                        backend.delete(reference)
            self.stdout.write(f"Unreferenced old object versions: {count}")
        if not options["apply"]:
            self.stdout.write("Preview only; no files or records were removed.")
