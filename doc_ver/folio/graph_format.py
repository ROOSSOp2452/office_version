import hashlib
import json

MAX_GRAPH_REQUEST_BYTES = 34 * 1024**2


def identity(node):
    return hashlib.sha256(
        json.dumps(node, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def node(message, description, date, parents, files, author_name='', author_email=''):
    value = dict(message=message, description=description, date=date, parents=parents, files=files)
    # Preserve identities of all pre-upgrade commits.
    if author_name or author_email:
        value['author'] = dict(name=author_name, email=author_email)
    return value


def reachable(nodes, head):
    seen = set()
    todo = [head] if head else []
    while todo:
        key = todo.pop()
        if key not in seen:
            seen.add(key)
            todo.extend(nodes[key]["parents"])
    return seen


def validate_graph(graph):
    """Validate the full graph, including disconnected history, before importing it."""
    from datetime import datetime
    import re
    from .branches import valid_name
    from .office_names import safe_document_name, safe_folder
    try:
        nodes, refs = graph['nodes'], graph['refs']
        if not isinstance(nodes, dict) or not isinstance(refs, dict) or not refs:
            raise ValueError()
        for name, key in refs.items():
            valid_name(name)
            if key is not None and key not in nodes:
                raise ValueError()
        children, indegree = {}, {}
        for key, value in nodes.items():
            if not re.fullmatch('[a-f0-9]{64}', key) or identity(value) != key:
                raise ValueError()
            parents, files = value['parents'], value['files']
            if not isinstance(parents, list) or len(parents) > 2 or len(set(parents)) != len(parents):
                raise ValueError()
            if not isinstance(files, dict) or not all(isinstance(value[f], str) for f in ('message', 'description', 'date')):
                raise ValueError()
            datetime.fromisoformat(value['date'])
            author = value.get('author', {})
            if not isinstance(author, dict) or not all(isinstance(author.get(f, ''), str) for f in ('name', 'email')):
                raise ValueError()
            paths = set()
            for path, digest in files.items():
                folder, _, leaf = path.rpartition('/')
                if not safe_document_name(leaf) or not safe_folder(folder) or not re.fullmatch('[a-f0-9]{64}', digest):
                    raise ValueError()
                # A clone must remain portable to case-insensitive filesystems.
                if path.casefold() in paths:
                    raise ValueError()
                paths.add(path.casefold())
            indegree[key] = len(parents)
            for parent in parents:
                if parent not in nodes:
                    raise ValueError()
                children.setdefault(parent, []).append(key)
        ready = [key for key, degree in indegree.items() if not degree]
        visited = 0
        while ready:
            key = ready.pop()
            visited += 1
            for child in children.get(key, []):
                indegree[child] -= 1
                if not indegree[child]:
                    ready.append(child)
        if visited != len(nodes):
            raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError('Remote commit graph failed validation.') from None
