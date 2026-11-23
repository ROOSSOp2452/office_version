import hashlib
import os
import tempfile
from pathlib import Path

from django.conf import settings


def digest(data):
    return hashlib.sha256(data).hexdigest()


def blob_path(key):
    return settings.DATA / "objects" / key[:2] / key


def load(key):
    data = blob_path(key).read_bytes()
    if digest(data) != key:
        raise ValueError("Stored snapshot failed SHA-256 verification.")
    return data


def store(data):
    key = digest(data)
    path = blob_path(key)
    if path.exists():
        load(key)
        return key
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(temp, path)
        except FileExistsError:
            load(key)
    finally:
        temp.unlink(missing_ok=True)
    return key
