"""Private Hugging Face Storage Bucket backend for Django's storage API."""

from io import BytesIO
from pathlib import Path
import re
import tempfile
import time

from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import File
from django.core.files.storage import Storage
from django.utils.functional import cached_property


class StorageUnavailable(RuntimeError):
    """A private object operation failed; safe to expose as a temporary failure."""

    def __init__(self):
        super().__init__("Private file storage is unavailable. Retry the operation later.")


class HuggingFaceBucketStorage(Storage):
    def __init__(self, bucket_id="", token="", retries=3):
        if not bucket_id or not token:
            raise ImproperlyConfigured("Configure HF_BUCKET_ID and HF_TOKEN in the private server environment.")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", bucket_id):
            raise ImproperlyConfigured("HF_BUCKET_ID must be a Hugging Face bucket namespace/name.")
        self.bucket_id = bucket_id
        self.token = token
        self.retries = max(1, int(retries))

    @staticmethod
    def reference(name):
        parts = str(name).split("/")
        if (len(parts) < 5 or parts[0] not in ("users", "organizations")
                or any(p in ("", ".", "..") for p in parts) or "\\" in name or "?" in name):
            raise ValueError("Invalid private object key.")
        return name

    def _call(self, operation):
        last = None
        for attempt in range(self.retries):
            try:
                return operation()
            except Exception as error:
                last = error
                if attempt + 1 < self.retries:
                    time.sleep(min(0.25 * (2 ** attempt), 2.0))
        raise StorageUnavailable() from last

    @cached_property
    def info(self):
        from huggingface_hub import bucket_info
        info = self._call(lambda: bucket_info(self.bucket_id, token=self.token))
        if not info.private:
            raise ImproperlyConfigured("The configured Hugging Face Storage Bucket must be private.")
        return info

    def get_available_name(self, name, max_length=None):
        return self.reference(name)

    def exists(self, name):
        from huggingface_hub import get_bucket_paths_info
        self.info
        key = self.reference(name)
        entries = self._call(lambda: list(get_bucket_paths_info(self.bucket_id, [key], token=self.token)))
        return any(getattr(item, "path", None) == key for item in entries)

    def metadata(self, name):
        from huggingface_hub import get_bucket_file_metadata
        self.info
        key = self.reference(name)
        item = self._call(lambda: get_bucket_file_metadata(self.bucket_id, key, token=self.token))
        xet_data = getattr(item, "xet_file_data", None)
        return {"path": key, "size": item.size,
                "xet_hash": getattr(xet_data, "file_hash", getattr(xet_data, "hash", None)),
                "mode": getattr(item, "mode", None)}

    def _save(self, name, content):
        from huggingface_hub import batch_bucket_files
        key = self.reference(name)
        raw = content.read()
        if self.exists(key):
            return key
        # SDK batch calls may partially succeed. Repeating the same immutable
        # content-addressed write is safe, and callers verify the read-back.
        self._call(lambda: batch_bucket_files(self.bucket_id, add=[(raw, key)], token=self.token))
        return key

    def _open(self, name, mode="rb"):
        from huggingface_hub import download_bucket_files
        if mode != "rb":
            raise ValueError("Stored objects are immutable.")
        key = self.reference(name)
        self.info
        with tempfile.TemporaryDirectory(prefix="docver-hf-") as folder:
            target = Path(folder) / "object"
            self._call(lambda: download_bucket_files(
                self.bucket_id, files=[(key, str(target))], token=self.token
            ))
            return File(BytesIO(target.read_bytes()), name=key)

    def list_objects(self, prefix=""):
        from huggingface_hub import list_bucket_tree
        self.info
        if prefix:
            prefix = self.reference(prefix.rstrip("/"))
        items = self._call(lambda: list(list_bucket_tree(
            self.bucket_id, prefix=prefix or None, recursive=True, token=self.token
        )))
        return [item for item in items if getattr(item, "type", None) == "file"]

    def versions(self, prefix):
        for item in self.list_objects(prefix):
            modified = getattr(item, "uploaded_at", None) or getattr(item, "mtime", None)
            yield item.path, item.path, modified

    def delete(self, name):
        from huggingface_hub import batch_bucket_files
        key = self.reference(name)
        self.info
        if not self.exists(key):
            return
        self._call(lambda: batch_bucket_files(self.bucket_id, delete=[key], token=self.token))

    def url(self, name):
        raise NotImplementedError("Files must be served through the authorized backend API.")


class StorageErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, StorageUnavailable):
            from django.http import JsonResponse
            return JsonResponse({"error": str(exception)}, status=503)
