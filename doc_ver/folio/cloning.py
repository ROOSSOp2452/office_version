"""Shared clone orchestration. Folio remains the history and working-copy engine."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener
from urllib.error import HTTPError, URLError
from uuid import UUID

from django.conf import settings
from django.db import transaction

from . import branches, storage
from .configuration import default_server
from .models import Branch, Repository
from .office_names import is_internal_recovery_name
from .remote import NoRedirect, Remote, RemoteHTTPError, checksum, install_download, local_path
from .repository_urls import parse_url
from .session import access


class CloneCancelled(ValueError):
    pass


def resolve(url, trusted_server=None, token=None, identity=None):
    server, _ = parse_url(url, trusted_server or default_server())
    if identity:
        if identity.get('origin') != server or not isinstance(identity.get('repository'), int):
            raise ValueError('Invalid stored remote identity.')
        endpoint = f"/api/repositories/{identity['repository']}/resolve/"
    else:
        endpoint = '/api/clone/resolve/?' + urlencode({'path': urlsplit(url).path})
    try:
        token = token if token is not None else access(server)
        request = Request(server + endpoint, headers={'Authorization': 'Bearer ' + token})
        with build_opener(NoRedirect()).open(request, timeout=40) as response:
            data = json.loads(response.read(1024 * 1024))
    except HTTPError as error:
        raise ValueError('Sign in again.' if error.code == 401 else 'Repository unavailable or resolution refused.') from None
    except URLError:
        raise ValueError('Cannot reach the selected Doc-Ver server. Retry when connected.') from None
    try:
        pk = data['repository']
        if type(pk) is not int or pk < 1 or data['version'] != 1:
            raise ValueError()
        UUID(data['identity'])
        _, (legacy_id, _, _) = parse_url(data['canonical_url'], server)
        if legacy_id is not None and (legacy_id != pk or data.get('legacy_only') is not True):
            raise ValueError()
        if data['api_path'] != f'/api/repositories/{pk}/' or data['graph_path'] != data['api_path'] + 'graph/':
            raise ValueError()
        branches.valid_name(data['default_branch'])
        if identity and (identity['identity'] != data['identity'] or identity['repository'] != pk):
            raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError('Invalid or changed repository identity.') from None
    remote = Remote(server + data['api_path'], token)
    remote.canonical_url = data['canonical_url']
    remote.identity = {'origin': server, 'repository': pk, 'identity': data['identity']}
    remote.default_branch = data['default_branch']
    return remote


def clone(folder, url, *, trusted_server=None, branch=None, progress=None, cancelled=None, retries=2):
    from .graph_sync import import_graph
    from .graph_format import validate_graph
    progress = progress or (lambda message: None)
    cancelled = cancelled or (lambda: False)

    def checkpoint(message):
        if cancelled():
            raise CloneCancelled('Clone cancelled. You can retry into the same empty folder.')
        progress(message)

    root = Path(folder).absolute()
    if (root.is_symlink() or root.resolve() != root or not root.is_dir() or
            any(not is_internal_recovery_name(path.name) for path in root.iterdir())):
        raise ValueError('Choose an empty destination without symbolic links.')
    if root.is_relative_to(settings.DATA) or settings.DATA.is_relative_to(root):
        raise ValueError('Choose a document folder separate from the history store.')
    for path in Repository.objects.values_list('root_path', flat=True):
        existing = Path(path).resolve()
        if root.is_relative_to(existing) or existing.is_relative_to(root):
            raise ValueError('Choose a folder outside existing repositories.')
    checkpoint('Resolving repository')
    remote = resolve(url, trusted_server)
    original_request = remote.request

    def request(suffix='', *args):
        for attempt in range(retries + 1):
            checkpoint('Downloading history' if suffix == 'graph/' else 'Downloading object')
            try:
                return original_request(suffix, *args)
            except RemoteHTTPError as error:
                if error.status not in (408, 429, 500, 502, 503, 504) or attempt == retries:
                    raise
                checkpoint('Retrying transfer')
            except (URLError, TimeoutError, ConnectionError):
                if attempt == retries:
                    raise ValueError('Transfer interrupted. Retry to reuse verified objects.') from None
                checkpoint('Retrying transfer')

    graph = json.loads(request('graph/'))
    validate_graph(graph)
    selected = branch or remote.default_branch
    if selected not in graph['refs']:
        raise ValueError('Selected branch is unavailable.')
    installed, directories = [], []
    committed = False
    try:
        with TemporaryDirectory(prefix='.docver-clone-', dir=root.parent, ignore_cleanup_errors=True) as temporary:
            with transaction.atomic():
                repo = Repository.objects.create(root_path=temporary, name=root.name, active_branch=selected,
                    remote_url=remote.canonical_url, remote_identity=remote.identity)
                checkpoint('Importing complete history')
                known = import_graph(repo, SimpleNamespace(request=request), graph, checkpoint=checkpoint)
                for name, key in graph['refs'].items():
                    Branch.objects.create(repository=repo, name=name, head_id=known[key] if key else None)
                checkpoint('Preparing working files')
                head = repo.branch_set.get(name=selected).head
                files = branches.hashes(head)
                # The existing working-copy service verifies objects and writes only safe paths.
                with branches.update_documents(repo, {}, files):
                    pass
                checkpoint('Installing working files')
                if root.is_symlink() or root.resolve() != root or any(
                        not is_internal_recovery_name(path.name) for path in root.iterdir()):
                    raise ValueError('Destination changed during cloning. Nothing was overwritten.')
                for name, digest in files.items():
                    checkpoint('Installing ' + name)
                    target = local_path(root, name)
                    missing = []
                    parent = target.parent
                    while parent != root and not parent.exists():
                        missing.append(parent)
                        parent = parent.parent
                    for parent in reversed(missing):
                        parent.mkdir()
                        directories.append(parent)
                    install_download(target, storage.load(digest), None)
                    installed.append((target, digest))
                repo.root_path = str(root)
                repo.save(update_fields=['root_path'])
                checkpoint('Clone complete')
            committed = True
            return repo
    except BaseException:
        if committed:
            # Cleanup interruption must never undo files after the database commit.
            raise
        # Remove only bytes installed by this attempt; preserve any concurrent edits.
        for path, digest in reversed(installed):
            try:
                local_path(root, path.relative_to(root).as_posix())
                if checksum(path) == digest:
                    path.unlink()
            except (OSError, ValueError):
                pass
        for directory in reversed(directories):
            try:
                if directory.resolve() == directory and not directory.is_symlink():
                    directory.rmdir()
            except OSError:
                pass
        raise
