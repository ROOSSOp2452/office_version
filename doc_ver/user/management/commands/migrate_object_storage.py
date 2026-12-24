"""Resumable, verified migration of legacy user content to primary storage."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from user import object_store, graph, repositories
from user.models import Account, Organization, ManagedRepository, GraphObject, Version


class Command(BaseCommand):
    help = "Preview or migrate existing document/image bytes to configured primary storage."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--repository", type=int)

    def handle(self, *args, **options):
        if not settings.OBJECT_STORAGE_PRIMARY:
            raise CommandError("Configure DOCVER_STORAGE_BACKEND=b2 before migration.")
        repos = ManagedRepository.objects.order_by("pk")
        if options["repository"]:
            repos = repos.filter(pk=options["repository"])
        for pk in repos.values_list("pk", flat=True).iterator():
            self.stdout.write(f"Repository {pk}: {'migrating' if options['apply'] else 'would migrate'} documents and history")
            if not options["apply"]:
                continue
            with transaction.atomic():
                repo = repositories.lock_owner(ManagedRepository.objects.get(pk=pk))
                for version in Version.objects.filter(file__repository=repo).select_related("file", "blob").iterator():
                    blob = object_store.persist(repo, version.content_hash, version.content)
                    Version.objects.filter(pk=version.pk).update(blob=blob, data=b"")
                for obj in GraphObject.objects.filter(repository=repo).iterator():
                    object_store.persist(repo, obj.digest, object_store.read(obj))
                graph.reconcile(repo)
                object_store.rehome_repository(repo)
        if not options["repository"]:
            for model, field in ((Account, "picture"), (Organization, "logo")):
                for owner in model.objects.all().iterator():
                    if getattr(owner, field) or getattr(owner, field + "_storage"):
                        self.stdout.write(f"{model.__name__} {owner.pk}: {field}")
                        if options["apply"]:
                            descriptor = getattr(owner, field + "_storage")
                            if descriptor and descriptor["storage_alias"] == settings.GRAPH_STORAGE_ALIAS:
                                object_store.read_image(owner, field)
                            else:
                                object_store.save_image(owner, field, object_store.read_image(owner, field))
        self.stdout.write("Migration complete." if options["apply"] else "Preview only. Use --apply after backing up the database and existing storage.")
