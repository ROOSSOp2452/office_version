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


def owner_prefix(owner):
    from .models import Organization
    # Stable database IDs keep authorization paths valid after username or slug changes.
    group = "organizations" if isinstance(owner, Organization) else "users"
    return f"{group}/{owner.pk}"


def repository_prefix(repo):
    return f"{owner_prefix(repo.organization if repo.organization_id else repo.owner)}/repositories/{repo.clone_identity}"


def queue_delete(alias, name):
    task = PendingObjectDeletion.objects.create(storage_alias=alias, storage_name=name)
    transaction.on_commit(lambda: delete_pending(task.pk), robust=True)


def store_bytes(prefix, data):
    alias = settings.GRAPH_STORAGE_ALIAS
    digest = sha256(data).hexdigest()
    name = storages[alias].save(f"{prefix}/{digest}", ContentFile(bytes(data)))
    descriptor = dict(storage_alias=alias, storage_name=name, size=len(data), digest=digest)
    # Verify before publishing any metadata reference or clearing legacy bytes.
    from types import SimpleNamespace
    try:
        read(SimpleNamespace(**descriptor))
    except Exception:
        try:
            storages[alias].delete(name)
        except Exception:
            log.exception("Failed to remove an unverified object; run storage reconciliation")
        raise
    return descriptor


def object_referenced(alias, name):
    from .models import Account, Organization, PendingUpload

    return (
        GraphObject.objects.filter(storage_alias=alias, storage_name=name).exists()
        or Account.objects.filter(
            picture_storage__storage_alias=alias, picture_storage__storage_name=name
        ).exists()
        or Organization.objects.filter(
            logo_storage__storage_alias=alias, logo_storage__storage_name=name
        ).exists()
        or PendingUpload.objects.filter(
            descriptor__storage_alias=alias, descriptor__storage_name=name
        ).exists()
    )


@transaction.atomic
def delete_if_unreferenced(alias, name):
    """Delete an external object only while holding the database write lock."""
    if object_referenced(alias, name):
        return False
    storages[alias].delete(name)
    return True


def read(obj):
    if obj.storage_name:
        with storages[obj.storage_alias].open(obj.storage_name, "rb") as stream:
            data = stream.read(obj.size + 1)
    else:
        data = bytes(obj.data)
    if len(data) != obj.size or sha256(data).hexdigest() != obj.digest:
        raise ValueError("Stored document failed integrity verification.")
    return data


@transaction.atomic
def persist(repo, digest, data):
    data = bytes(data)
    if sha256(data).hexdigest() != digest:
        raise ValueError("Document checksum does not match its contents.")
    if getattr(settings, "OBJECT_STORAGE_PRIMARY", False):
        obj = GraphObject.objects.filter(repository=repo, digest=digest).first()
        if obj and obj.storage_name and obj.storage_alias == settings.GRAPH_STORAGE_ALIAS:
            return obj
        descriptor = store_bytes(repository_prefix(repo) + "/objects", data)
        if obj:
            old = (obj.storage_alias, obj.storage_name)
            for key, value in descriptor.items():
                setattr(obj, key, value)
            obj.data = b""
            obj.save()
            if old[1]:
                queue_delete(*old)
        else:
            obj = GraphObject.objects.create(repository=repo, data=b"", **descriptor)
        return obj
    obj, created = GraphObject.objects.get_or_create(
        repository=repo, digest=digest, defaults={"size": len(data), "data": data}
    )
    alias = getattr(settings, "GRAPH_STORAGE_ALIAS", "")
    if not alias or obj.storage_name:
        return obj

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
    return obj


@transaction.atomic
def delete_pending(pk):
    task = PendingObjectDeletion.objects.select_for_update().filter(pk=pk).first()
    if task:
        alias, name = task.storage_alias, task.storage_name
        # The same immutable key may have been referenced again after the
        # deletion was queued. Hold the DB write lock until deletion completes
        # so a concurrent reference cannot be published between this check and
        # the external delete.
        try:
            deleted = delete_if_unreferenced(alias, name)
        except FileNotFoundError:
            deleted = True
        except Exception:
            log.exception("Storage deletion %s will be retried", pk)
            return
        if not deleted:
            task.delete()
            return
        task.delete()


@receiver(post_delete, sender=GraphObject)
def release(sender, instance, **kwargs):
    if instance.storage_name:
        queue_delete(instance.storage_alias, instance.storage_name)


@transaction.atomic
def save_image(owner, field, data):
    locked = owner._meta.model.objects.select_for_update().get(pk=owner.pk)
    old = getattr(locked, field + "_storage")
    owner = locked
    if getattr(settings, "OBJECT_STORAGE_PRIMARY", False):
        descriptor = store_bytes(owner_prefix(owner) + "/assets/" + field, data)
        setattr(owner, field + "_storage", descriptor)
        setattr(owner, field, b"")
    else:
        setattr(owner, field, data)
        setattr(owner, field + "_storage", {})
    owner.save(update_fields=[field, field + "_storage"])
    if old:
        queue_delete(old["storage_alias"], old["storage_name"])


def read_image(owner, field):
    descriptor = getattr(owner, field + "_storage")
    if descriptor:
        from types import SimpleNamespace
        return read(SimpleNamespace(**descriptor))
    return bytes(getattr(owner, field))


def release_images(sender, instance, **kwargs):
    field = "picture" if hasattr(instance, "picture_storage") else "logo"
    descriptor = getattr(instance, field + "_storage")
    if descriptor:
        queue_delete(descriptor["storage_alias"], descriptor["storage_name"])


def rehome_repository(repo):
    """Move immutable objects after an authorized ownership/namespace change."""
    if not getattr(settings, "OBJECT_STORAGE_PRIMARY", False):
        return
    prefix = repository_prefix(repo) + "/objects/"
    for obj in GraphObject.objects.filter(repository=repo).iterator():
        if obj.storage_alias == settings.GRAPH_STORAGE_ALIAS and obj.storage_name.startswith(prefix):
            continue
        descriptor = store_bytes(prefix.rstrip("/"), read(obj))
        old = obj.storage_alias, obj.storage_name
        GraphObject.objects.filter(pk=obj.pk).update(**descriptor, data=b"")
        if old[1]:
            queue_delete(*old)


def rehome_owner(owner):
    if not getattr(settings, "OBJECT_STORAGE_PRIMARY", False):
        return
    for repo in owner.repositories.all():
        rehome_repository(repo)
    field = "picture" if hasattr(owner, "picture_storage") else "logo"
    if getattr(owner, field + "_storage"):
        save_image(owner, field, read_image(owner, field))
    if hasattr(owner, "picture_storage"):
        from types import SimpleNamespace
        for draft in PendingUpload.objects.filter(account=owner).iterator():
            old = draft.descriptor
            draft.descriptor = store_bytes(owner_prefix(owner) + "/uploads", read(SimpleNamespace(**old)))
            draft.save(update_fields=["descriptor"])
            queue_delete(old["storage_alias"], old["storage_name"])


from .models import Account, Organization
post_delete.connect(release_images, sender=Account)
post_delete.connect(release_images, sender=Organization)


from .models import PendingUpload


@receiver(post_delete, sender=PendingUpload)
def release_upload(sender, instance, **kwargs):
    queue_delete(instance.descriptor["storage_alias"], instance.descriptor["storage_name"])


@transaction.atomic
def save_draft(repo, account, data):
    from datetime import timedelta
    from django.utils import timezone
    from django.core.exceptions import ValidationError
    Account.objects.select_for_update().get(pk=account.pk)
    pending = list(PendingUpload.objects.filter(account=account, expires__gt=timezone.now()).values_list("descriptor", flat=True))
    if len(pending) >= 5 or sum(item["size"] for item in pending) + len(data) > settings.ACCOUNT_BYTES:
        raise ValidationError("Finish the pending workbook reviews before uploading more files.")
    return PendingUpload.objects.create(account=account, repository=repo,
        descriptor=store_bytes(owner_prefix(account) + "/uploads", data),
        expires=timezone.now() + timedelta(hours=24))


def read_draft(key, repo, account):
    from types import SimpleNamespace
    from django.utils import timezone
    from django.core.exceptions import ValidationError
    draft = PendingUpload.objects.filter(pk=key, repository=repo, account=account, expires__gt=timezone.now()).first()
    if not draft:
        raise ValidationError("This upload expired. Upload and review the workbook again.")
    return read(SimpleNamespace(**draft.descriptor))
