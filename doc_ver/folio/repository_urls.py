"""Credential-free repository addresses shared by web, desktop and CLI."""
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit


def component(value, limit=100):
    if (not isinstance(value, str) or not value or len(value) > limit
            or value in (".", "..") or value != value.strip()
            or any(ord(c) < 32 or ord(c) == 127 or c in '/\\?#%' for c in value)):
        raise ValueError("Invalid repository namespace or name.")
    return value


def repository_path(namespace, name):
    return '/' + quote(component(namespace, 150), safe='') + '/' + quote(component(name), safe='') + '.docver'


def parse_path(path):
    legacy = re.fullmatch(r'/api/repositories/([1-9][0-9]*)/?', path)
    if legacy:
        return int(legacy[1]), None, None
    if re.search(r'%(?![0-9a-fA-F]{2})', path):
        raise ValueError("Invalid URL encoding.")
    pieces = path.split('/')
    if len(pieces) != 3 or not pieces[2].endswith('.docver'):
        raise ValueError("Use a namespace/repository.docver URL.")
    return None, component(unquote(pieces[1], errors='strict'), 150), component(unquote(pieces[2][:-7], errors='strict'))


def parse_url(value, trusted_server=None):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        raise ValueError("Invalid repository URL.")
    parts = urlsplit(value)
    from .session import origin
    server = origin(f'{parts.scheme}://{parts.netloc}')
    # Accessing port also rejects malformed authorities before any network request.
    parts.port
    if parts.query or parts.fragment or '\\' in value or parts.username or parts.password:
        raise ValueError("Repository URLs cannot contain credentials, queries or fragments.")
    if trusted_server and server != origin(trusted_server):
        raise ValueError("This repository is on another server. Select and sign in to that server in Account settings first.")
    return server, parse_path(parts.path)


def clone_uri(value, trusted_server):
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise ValueError("Invalid desktop clone link.")
    parts = urlsplit(value)
    if parts.scheme not in ('docver', 'foliohistory') or parts.netloc != 'clone' or parts.path or parts.fragment:
        raise ValueError("Invalid desktop clone link.")
    args = parse_qs(parts.query, keep_blank_values=True, strict_parsing=True)
    if set(args) != {'url'} or len(args['url']) != 1:
        raise ValueError("Supply exactly one repository URL.")
    parse_url(args['url'][0], trusted_server)
    return args['url'][0]
