import hashlib
import json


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
