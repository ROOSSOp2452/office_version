"""Private B2 storage through its S3 API; credentials never leave the backend."""
from io import BytesIO
from urllib.parse import quote, unquote
import re

from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import File
from django.core.files.storage import Storage
from django.utils.functional import cached_property


class StorageUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Private file storage is unavailable. Retry the operation later.")


class B2Storage(Storage):
    def __init__(self, bucket_name, endpoint_url, access_key_id, secret_access_key):
        match = re.fullmatch(r"https://s3\.([a-z0-9-]+)\.backblazeb2\.com", endpoint_url.rstrip("/"))
        if not match or not all((bucket_name, access_key_id, secret_access_key)):
            raise ImproperlyConfigured("Configure B2_BUCKET_NAME, B2_ENDPOINT_URL, B2_APPLICATION_KEY_ID and B2_APPLICATION_KEY.")
        self.bucket_name = bucket_name
        self.endpoint_url = endpoint_url.rstrip("/")
        self.region = match[1]
        self.access_key_id = access_key_id
        self.secret_access_key = secret_access_key

    @cached_property
    def client(self):
        import boto3
        from botocore.config import Config
        return boto3.client("s3", endpoint_url=self.endpoint_url, region_name=self.region,
                            aws_access_key_id=self.access_key_id, aws_secret_access_key=self.secret_access_key,
                            config=Config(signature_version="s3v4", connect_timeout=10, read_timeout=60,
                                          retries={"total_max_attempts": 1},
                                          request_checksum_calculation="when_required",
                                          response_checksum_validation="when_required",
                                          s3={"addressing_style": "path"}))

    @cached_property
    def private_bucket(self):
        # A read-only bucket-scoped B2 key can read/list objects without ACL access.
        # Explicitly require this bucket's application key to have delete permission,
        # then enforce privacy using B2's authoritative bucket type.
        try:
            import requests
            auth = requests.get("https://api.backblazeb2.com/b2api/v4/b2_authorize_account",
                auth=(self.access_key_id, self.secret_access_key), timeout=(5, 15), allow_redirects=False)
            if auth.status_code != 200:
                raise StorageUnavailable()
            token = auth.json()
            allowed = token["apiInfo"]["storageApi"]["allowed"]
            if "deleteFiles" not in allowed.get("capabilities", []):
                raise ImproperlyConfigured("The B2 application key needs deleteFiles capability for version-specific cleanup.")
            bucket = next((b for b in allowed.get("buckets", []) if b.get("name") == self.bucket_name), None)
            if not bucket:
                listing = requests.post(token["apiInfo"]["storageApi"]["apiUrl"] + "/b2api/v4/b2_list_buckets",
                    headers={"Authorization": token["authorizationToken"], "Content-Type": "application/json"},
                    json={"accountId": token["accountId"], "bucketName": self.bucket_name}, timeout=(5, 15), allow_redirects=False)
                if listing.status_code != 200:
                    raise StorageUnavailable()
                bucket = next(iter(listing.json().get("buckets", [])), None)
            if not bucket or bucket.get("bucketType") != "allPrivate":
                raise ImproperlyConfigured("The B2 bucket must be private.")
        except ImproperlyConfigured:
            raise
        except Exception as error:
            raise StorageUnavailable() from error
        return True

    @staticmethod
    def reference(name):
        key, separator, version = name.partition("?versionId=")
        parts = key.split("/")
        if parts[0] not in ("users", "organizations") or len(parts) < 4 or any(p in ("", ".", "..") for p in parts) or "\\" in key:
            raise ValueError("Invalid private object key.")
        return key, unquote(version) if separator else None

    def get_available_name(self, name, max_length=None):
        # Callers allocate immutable UUID keys; never overwrite a user filename.
        self.reference(name)
        return name

    def _save(self, name, content):
        key, version = self.reference(name)
        if version:
            raise ValueError("Cannot overwrite a stored object version.")
        self.private_bucket
        try:
            result = self.client.put_object(Bucket=self.bucket_name, Key=key, Body=content.read(),
                                            ContentType="application/octet-stream", ServerSideEncryption="AES256")
            version = result["VersionId"]
            return key + "?versionId=" + quote(version, safe="")
        except Exception as error:
            raise StorageUnavailable() from error

    def _open(self, name, mode="rb"):
        if mode != "rb":
            raise ValueError("Stored objects are immutable.")
        key, version = self.reference(name)
        self.private_bucket
        try:
            args = dict(Bucket=self.bucket_name, Key=key)
            if version:
                args["VersionId"] = version
            result = self.client.get_object(**args)
            with result["Body"] as stream:
                return File(BytesIO(stream.read()), name=name)
        except Exception as error:
            raise StorageUnavailable() from error

    def delete(self, name):
        key, version = self.reference(name)
        if not version:
            raise ValueError("A B2 version ID is required for permanent deletion.")
        try:
            self.client.delete_object(Bucket=self.bucket_name, Key=key, VersionId=version)
        except Exception as error:
            raise StorageUnavailable() from error

    def url(self, name):
        raise NotImplementedError("Files must be served through the authorized backend API.")

    def versions(self, prefix):
        self.private_bucket
        for page in self.client.get_paginator("list_object_versions").paginate(Bucket=self.bucket_name, Prefix=prefix):
            for item in page.get("Versions", []):
                yield item["Key"], item["Key"] + "?versionId=" + quote(item["VersionId"], safe=""), item["LastModified"]


class StorageErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, StorageUnavailable):
            from django.http import JsonResponse
            return JsonResponse({"error": str(exception)}, status=503)
