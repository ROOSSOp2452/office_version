from django.db import models


class Repository(models.Model):
    desktop_description = models.TextField(blank=True)
    publish_public = models.BooleanField(default=False)
    remote_url = models.URLField(blank=True, max_length=2048)
    remote_identity = models.JSONField(default=dict, blank=True)
    remote_refs = models.JSONField(default=dict)
    active_branch = models.CharField(max_length=100, default="main")
    root_path = models.TextField(unique=True)
    name = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class Stash(models.Model):
    repository = models.ForeignKey(Repository, on_delete=models.CASCADE)
    branch_name = models.TextField()
    base_files = models.JSONField()
    working_files = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class TrackedFile(models.Model):
    repository = models.ForeignKey(Repository, on_delete=models.PROTECT)
    file_path = models.TextField()
    file_name = models.TextField()
    current_hash = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=16)
    pending = models.JSONField(default=list)
    previous_path = models.TextField(blank=True)

    class Meta:
        unique_together = [("repository", "file_path")]


class Snapshot(models.Model):
    file = models.ForeignKey(TrackedFile, on_delete=models.PROTECT)
    snapshot_path = models.TextField()
    content_hash = models.CharField(max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Commit(models.Model):
    author_name = models.CharField(max_length=200, blank=True)
    author_email = models.EmailField(blank=True)
    repository = models.ForeignKey(Repository, on_delete=models.PROTECT)
    commit_message = models.TextField()
    wire_key = models.CharField(max_length=64, blank=True, db_index=True)
    merge_parent = models.ForeignKey("self", null=True, related_name="+", on_delete=models.PROTECT)
    description = models.TextField(blank=True)
    parent_commit = models.ForeignKey("self", null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class CommitFile(models.Model):
    commit = models.ForeignKey(Commit, on_delete=models.PROTECT)
    file = models.ForeignKey(TrackedFile, on_delete=models.PROTECT)
    snapshot = models.ForeignKey(Snapshot, null=True, on_delete=models.PROTECT)
    change_type = models.CharField(max_length=16)
    previous_path = models.TextField(blank=True)

    class Meta:
        unique_together = [("commit", "file")]


class DocumentChange(models.Model):
    entry = models.ForeignKey(CommitFile, on_delete=models.PROTECT)
    snapshot = models.ForeignKey(Snapshot, null=True, on_delete=models.PROTECT)
    change_type = models.TextField()
    element_type = models.TextField()
    element_location = models.TextField()
    old_content = models.TextField()
    new_content = models.TextField()


class Branch(models.Model):
    repository = models.ForeignKey(Repository, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    head = models.ForeignKey(Commit, null=True, on_delete=models.PROTECT)

    class Meta:
        unique_together = [("repository", "name")]
