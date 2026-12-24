"""Resolve a B2 bucket ID and normalize private .env settings without printing secrets."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Unexpected redirect from B2.")


def load(path):
    result = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        result[key.strip()] = shlex.split(value)[0] if value.startswith(("'", '"')) else value
    return result


def configure(path, apply=False):
    values = load(path)
    key = values.get("B2_APPLICATION_KEY_ID") or values.get("keyID", "")
    secret = values.get("B2_APPLICATION_KEY") or values.get("b2", "")
    bucket_id = values.get("B2_BUCKET_ID") or values.get("bucketid", "")
    bucket_name = values.get("B2_BUCKET_NAME", "")
    endpoint = values.get("B2_ENDPOINT_URL") or values.get("bucketendpoint", "")
    if not key or not secret or not (bucket_id or bucket_name):
        raise ValueError("Configure the application key ID, application key and bucket ID/name in the private env file.")
    opener = build_opener(NoRedirect())
    auth = base64.b64encode(f"{key}:{secret}".encode()).decode()
    with opener.open(Request("https://api.backblazeb2.com/b2api/v4/b2_authorize_account",
                             headers={"Authorization": "Basic " + auth}), timeout=30) as response:
        result = json.load(response)
    api = result["apiInfo"]["storageApi"]
    api_url = api["apiUrl"]
    if not re.fullmatch(r"https://api[0-9]+\.backblazeb2\.com", api_url):
        raise ValueError("Unexpected B2 API endpoint.")
    selector = {"bucketId": bucket_id} if bucket_id else {"bucketName": bucket_name}
    data = json.dumps({"accountId": result["accountId"], **selector}).encode()
    with opener.open(Request(api_url + "/b2api/v4/b2_list_buckets", data=data,
                             headers={"Authorization": result["authorizationToken"], "Content-Type": "application/json"}), timeout=30) as response:
        buckets = json.load(response)["buckets"]
    if len(buckets) != 1 or buckets[0]["bucketType"] != "allPrivate":
        raise ValueError("The selected bucket must exist and be private; no bucket settings were changed.")
    bucket = buckets[0]
    expected = api["s3ApiUrl"].rstrip("/")
    if endpoint and endpoint.rstrip("/") != expected:
        raise ValueError("The configured endpoint does not match the bucket account's B2 endpoint.")
    canonical = dict(DOCVER_STORAGE_BACKEND="b2", B2_BUCKET_NAME=bucket["bucketName"], B2_BUCKET_ID=bucket["bucketId"],
                     B2_ENDPOINT_URL=expected, B2_APPLICATION_KEY_ID=key, B2_APPLICATION_KEY=secret)
    print("B2 authentication and private bucket verified.")
    print("Bucket: " + bucket["bucketName"])
    print("Endpoint: " + expected)
    if apply:
        replaced = set(canonical) | {"keyID", "keyName", "b2", "bucketid", "bucketendpoint"}
        lines = [line for line in path.read_text().splitlines() if line.split("=", 1)[0].strip() not in replaced]
        lines.extend(f"{key}={shlex.quote(value)}" for key, value in canonical.items())
        # Atomic replacement; restrict the temporary file and retain existing permissions.
        metadata = path.stat()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write("\n".join(lines) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temporary, metadata.st_mode & 0o777)
            if hasattr(os, "chown"):
                os.chown(temporary, metadata.st_uid, metadata.st_gid)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        print("Updated private env settings; credentials were not displayed.")
    return canonical


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    try:
        configure(options.env, options.apply)
    except HTTPError as error:
        sys.exit(f"B2 rejected the request (HTTP {error.code}); verify the key, bucket and listBuckets capability.")
    except URLError:
        sys.exit("Network access to B2 failed.")
    except (ValueError, KeyError) as error:
        sys.exit(str(error))
