from io import BytesIO
from zipfile import ZipFile

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Sum
from django.http import FileResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from folio.models import TrackedFile
from . import repositories as service
from .forms import RepositoryForm
from .models import Account, Version


@login_required
def archive(request, pk):
    repo = service.access(request.user, pk)
    versions = service.repo_versions(repo)
    latest = versions.exclude(file__status="Deleted").values("file_id").annotate(head=Max("pk")).values("head")
    stream = BytesIO()
    with ZipFile(stream, "w") as bundle:
        for version in versions.filter(pk__in=latest).select_related("file").iterator():
            bundle.writestr(version.file.file_name, bytes(version.data))
    stream.seek(0)
    return FileResponse(stream, as_attachment=True, filename=f"repository-{pk}.zip")


@transaction.atomic
def copy_repository(account, pk, name):
    Account.objects.select_for_update().get(pk=account.pk, status=Account.State.ACTIVE)
    source = service.access(account, pk)
    versions = service.repo_versions(source)
    size = service.bytes_used(versions)
    if (size > settings.REPOSITORY_BYTES or size + service.bytes_used(service.owner_versions(account)) > settings.ACCOUNT_BYTES
            or versions.values("file_id").annotate(used=Sum("size")).filter(used__gt=settings.DOCUMENT_BYTES).exists()):
        raise ValidationError("The copy exceeds the configured storage limits.")
    repo = service.save_repository(account, {"name": name, "description": source.description, "public": False})
    for file in source.trackedfile_set.all():
        target = TrackedFile.objects.create(repository=repo, file_name=file.file_name, file_path=file.file_path,
            current_hash=file.current_hash, status=file.status)
        for original in versions.filter(file=file).order_by("pk").iterator(chunk_size=1):
            copied = Version.objects.create(file=target, content_hash=original.content_hash, size=original.size,
                author=original.author, message=original.message, data=original.data, approved=original.approved,
                approved_by=original.approved_by)
            Version.objects.filter(pk=copied.pk).update(created_at=original.created_at)
    return repo


@login_required
@require_POST
def fork(request, pk):
    form = RepositoryForm(request.POST)
    if form.is_valid():
        try:
            repo = copy_repository(request.user, pk, form.cleaned_data["name"])
            return redirect("repository", pk=repo.pk)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
    else:
        messages.error(request, "Enter a valid name for the new repository.")
    return redirect("clone", pk=pk)
