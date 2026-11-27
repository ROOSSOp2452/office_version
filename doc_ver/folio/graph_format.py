import hashlib
import json


def identity(node):
    return hashlib.sha256(
        json.dumps(node, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def node(message, description, date, parents, files):
    return dict(message=message, description=description, date=date, parents=parents, files=files)


def reachable(nodes, head):
    seen = set()
    todo = [head] if head else []
    while todo:
        key = todo.pop()
        if key not in seen:
            seen.add(key)
            todo.extend(nodes[key]["parents"])
    return seen
