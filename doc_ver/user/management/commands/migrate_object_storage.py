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
            raise CommandError("Configure STORAGE_BACKEND=huggingface before migration.")
        repos = ManagedRepository.objects.order_by("pk")
        failed = []
        if options["repository"]:
            repos = repos.filter(pk=options["repository"])
        for pk in repos.values_list("pk", flat=True).iterator():
            self.stdout.write(f"Repository {pk}: {'migrating' if options['apply'] else 'would migrate'} documents and history")
            if not options["apply"]:
                continue
            try:
                with transaction.atomic():
                    repo = repositories.lock_owner(ManagedRepository.objects.get(pk=pk))
                    target_prefix = object_store.repository_prefix(repo) + "/objects/"
                    for obj in GraphObject.objects.filter(repository=repo).iterator():
                        if (obj.storage_alias == settings.GRAPH_STORAGE_ALIAS and obj.storage_name
                                and obj.storage_name.startswith(target_prefix)):
                            object_store.read(obj)
                            continue
                        data = object_store.read(obj)
                        descriptor = object_store.store_bytes(object_store.repository_prefix(repo) + "/objects", data)
                        GraphObject.objects.filter(pk=obj.pk).update(**descriptor, data=b"")
                    for version in Version.objects.filter(file__repository=repo, blob__isnull=True).select_related("file").iterator():
                        blob = object_store.persist(repo, version.content_hash, bytes(version.data))
                        Version.objects.filter(pk=version.pk).update(blob=blob, data=b"")
                    graph.reconcile(repo)
            except Exception:
                ids = list(GraphObject.objects.filter(repository_id=pk).exclude(storage_alias=settings.GRAPH_STORAGE_ALIAS)
                           .values_list("pk", flat=True))
                failed.extend(f"repository {pk}/object {object_id}" for object_id in ids)
                self.stderr.write(f"Repository {pk}: migration failed; existing references were retained.")
        if not options["repository"]:
            for model, field in ((Account, "picture"), (Organization, "logo")):
                for owner in model.objects.all().iterator():
                    if getattr(owner, field) or getattr(owner, field + "_storage"):
                        self.stdout.write(f"{model.__name__} {owner.pk}: {field}")
                        if options["apply"]:
                            data = object_store.read_image(owner, field)
                            descriptor = object_store.store_bytes(
                                object_store.owner_prefix(owner) + "/assets/" + field, data
                            )
                            setattr(owner, field, b"")
                            setattr(owner, field + "_storage", descriptor)
                            owner.save(update_fields=[field, field + "_storage"])
        if failed:
            raise CommandError("Migration incomplete; affected references: " + ", ".join(failed))
        self.stdout.write("Migration complete. Source objects were retained." if options["apply"] else "Preview only. Use --apply after backing up the database and existing storage.")
