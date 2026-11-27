"""Archive committed graph objects using a configured private Django storage."""

import logging
from uuid import uuid4
from hashlib import sha256
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from .models import GraphObject, PendingObjectDeletion

log = logging.getLogger(__name__)


def read(obj):
    if obj.storage_name:
        with storages[obj.storage_alias].open(obj.storage_name, "rb") as stream:
            data = stream.read(obj.size + 1)
    else:
        data = bytes(obj.data)
    if len(data) != obj.size or sha256(data).hexdigest() != obj.digest:
        raise ValueError("Stored document failed integrity verification.")
    return data


def persist(repo, digest, data):
    obj, created = GraphObject.objects.get_or_create(
        repository=repo, digest=digest, defaults={"size": len(data), "data": data}
    )
    alias = getattr(settings, "GRAPH_STORAGE_ALIAS", "")
    if not alias or obj.storage_name:
        return

    def archive():
        backend = storages[alias]
        name = None
        try:
            name = backend.save(f"repositories/{repo.pk}/{uuid4().hex}/{digest}", ContentFile(bytes(data)))
            updated = GraphObject.objects.filter(pk=obj.pk, storage_name="").update(
                storage_alias=alias, storage_name=name, data=b""
            )
            if not updated:
                backend.delete(name)
        except Exception:
            log.exception("Could not archive repository object %s", obj.pk)

    transaction.on_commit(archive, robust=True)


def delete_pending(pk):
    task = PendingObjectDeletion.objects.filter(pk=pk).first()
    if task:
        try:
            storages[task.storage_alias].delete(task.storage_name)
        except FileNotFoundError:
            pass
        except Exception:
            log.exception("Storage deletion %s will be retried", pk)
            return
        task.delete()


@receiver(post_delete, sender=GraphObject)
def release(sender, instance, **kwargs):
    if instance.storage_name:
        task = PendingObjectDeletion.objects.create(storage_alias=instance.storage_alias, storage_name=instance.storage_name)
        transaction.on_commit(lambda: delete_pending(task.pk), robust=True)
