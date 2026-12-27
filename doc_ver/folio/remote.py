"""Authenticated working copies. Credentials live only in the calling process."""
import json
import os
import re
import tempfile
import uuid
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .office_names import OFFICE_SUFFIXES, is_internal_recovery_name, safe_document_name, safe_folder
from .graph_format import MAX_GRAPH_REQUEST_BYTES

STATE = ".folio-remote.json"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class RemoteHTTPError(ValueError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class Remote:
    def __init__(self, url, token):
        parts = urlsplit(url.strip())
        if (parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in
                ("127.0.0.1", "localhost", "::1"))) or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("Use an HTTPS repository URL or a local development server.")
        if not parts.hostname or not re.fullmatch(r"/api/repositories/[0-9]+/?", parts.path):
            raise ValueError("Paste the repository API URL from the clone page.")
        self.url = url.strip().rstrip("/") + "/"
        self.token = token
        self.opener = build_opener(NoRedirect())

    def request(self, suffix="", data=None, mime=None):
        headers = {"Authorization": "Bearer " + self.token}
        if mime:
            headers["Content-Type"] = mime
        req = Request(self.url + suffix, headers=headers, data=data)
        try:
            with self.opener.open(req, timeout=40) as response:
                data = response.read(MAX_GRAPH_REQUEST_BYTES + 1)
                if len(data) > MAX_GRAPH_REQUEST_BYTES:
                    raise ValueError('Transfer exceeds the repository limit.')
                return data
        except HTTPError as error:
            try:
                reason = json.loads(error.read()).get("error")
            except ValueError:
                reason = None
            raise RemoteHTTPError(reason or f"Repository request failed (HTTP {error.code}).", error.code) from None

    def manifest(self):
        return json.loads(self.request())["versions"]

    def remove(self, name, base):
        body = urlencode({"action": "remove", "name": name, "base": base}).encode()
        self.request(data=body, mime="application/x-www-form-urlencoded")

    def push(self, name, data, base):
        boundary = uuid.uuid4().hex
        # Encode names as UTF-8 in the multipart header, as desktop browsers do.
        folder, _, name = name.rpartition("/")
        prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="folder"\r\n\r\n{folder}\r\n'
                  f'--{boundary}\r\nContent-Disposition: form-data; name="base"\r\n\r\n{base}\r\n'
                  f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n').encode()
        body = prefix + data + f"\r\n--{boundary}--\r\n".encode()
        return json.loads(self.request(data=body, mime=f"multipart/form-data; boundary={boundary}"))


def local_path(folder, name):
    parent, _, leaf = name.rpartition("/")
    if name.startswith("/") or not safe_document_name(leaf) or not safe_folder(parent):
        raise ValueError("Invalid document name in manifest.")
    path = folder / name
    if path.is_symlink() or path.resolve() != path or not path.resolve().is_relative_to(folder):
        raise ValueError(f"Unsafe local path for {name}.")
    return path


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def install_download(path, data, expected):
    # The destination can be saved by Office while the network request is in flight.
    # Retain the displaced bytes until their hash has been checked.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        if expected is None:
            if os.name == "nt":
                os.rename(temp, path)
            else:
                os.link(temp, path)
            return
        backup = path.with_name(f".folio-backup-{uuid.uuid4().hex}")
        if os.name == "nt":
            import ctypes
            replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
            if not replace(str(path), str(temp), str(backup), 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            path.rename(backup)
            try:
                os.link(temp, path)
            except OSError:
                if not path.exists():
                    os.link(backup, path)
                raise
        if checksum(backup) != expected:
            raise ValueError(f"A simultaneous local edit was preserved in {backup.name}.")
        backup.unlink()
    finally:
        temp.unlink(missing_ok=True)


def checksum(path):
    if not path.exists():
        return None
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def synchronize(folder, remote, mode):
    folder = Path(folder).resolve(strict=True)
    statefile = folder / STATE
    if statefile.is_symlink():
        raise ValueError("Invalid working copy metadata.")
    if mode == "Clone":
        if any(not is_internal_recovery_name(path.name) for path in folder.iterdir()):
            raise ValueError("Choose an empty destination for the clone.")
        state = {"url": remote.url, "base": {}, "versions": []}
    else:
        state = json.loads(statefile.read_text(encoding="utf-8"))
        if state["url"] != remote.url:
            raise ValueError("This folder belongs to a different remote repository.")
    versions = remote.manifest()
    heads = {}
    for row in versions:
        name = row["file__file_name"]
        local_path(folder, name)
        if row.get("file__status") != "Deleted":
            heads[name] = row
    base = state["base"]
    local = {p.relative_to(folder).as_posix() for p in folder.rglob("*")
             if p.is_file() and p.suffix.lower() in OFFICE_SUFFIXES
             and not p.name.startswith(("~$", ".")) and not is_internal_recovery_name(p.name)}
    changes = []
    def save():
        atomic_write(statefile, json.dumps(state, ensure_ascii=False, indent=2).encode())
    state["versions"] = versions
    if mode == "Clone":
        save()
    for name in sorted(set(base) | heads.keys() | local):
        path = local_path(folder, name)
        digest = checksum(path)
        head = heads.get(name, {})
        old_id, old_hash = base.get(name, [0, None])
        new_id, new_hash = head.get("pk", 0), head.get("content_hash")
        if digest == new_hash:
            if mode != "Status":
                if new_id:
                    base[name] = [new_id, new_hash]
                else:
                    base.pop(name, None)
            continue
        if digest != old_hash and new_id != old_id:
            changes.append(f"{name}: conflict. Keep a copy of local edits, download the current version, then merge.")
            continue
        if digest != old_hash:
            if mode == "Push" and digest is not None:
                data = path.read_bytes()
                result = remote.push(name, data, old_id)
                base[name] = [result["version"], result["hash"]]
                save()
                changes.append(f"{name}: pushed")
            elif mode == "Push":
                remote.remove(name, old_id)
                base.pop(name, None)
                save()
                changes.append(f"{name}: removed remotely; history retained")
            else:
                changes.append(f"{name}: locally modified" if digest else f"{name}: locally removed")
        elif mode in ("Clone", "Pull"):
            if new_id:
                data = remote.request(f"versions/{new_id}/")
                if sha256(data).hexdigest() != new_hash or checksum(path) != digest:
                    raise ValueError(f"{name} changed during transfer. Retry pull.")
                path.parent.mkdir(parents=True, exist_ok=True)
                install_download(path, data, digest)
                base[name] = [new_id, new_hash]
            else:
                # Preserve the local bytes when the server removes a document.
                archive = path.with_name(f".removed-{uuid.uuid4().hex}-{path.name}")
                path.rename(archive)
                base.pop(name, None)
            save()
            changes.append(f"{name}: pulled")
        else:
            changes.append(f"{name}: remote changes available")
    if mode != "Status":
        if mode == "Push":
            state["versions"] = remote.manifest()
        save()
    return "\n".join(changes) or "Working copy is up to date."
