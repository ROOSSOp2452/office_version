"""Validate committed deployment inputs without consulting ignored local files."""
import argparse
import ast
from pathlib import Path, PurePosixPath
import subprocess


def verify(repository, commit):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repository), *args])
    names = set(git("ls-tree", "-r", "--name-only", commit).decode().splitlines())
    required = {
        "docker/Dockerfile", "docker/builder-entrypoint.sh", "docker/build-desktop.py",
        "docker/requirements.desktop.txt", "docker/requirements.backend.txt",
        "docker/.dockerignore", "docker/build-icu.sh", "docker/icu-forwarder.py",
        "docker/bundle-policy.py", "docker/validate-toolchain.py", "docker/smoke.spec",
        "desktop/build.spec", "desktop/installer.iss", "desktop/docver.ico", "desktop/update-public-key.pem",
        "doc_ver/launch.py", "doc_ver/packaging_hooks/hook-django.py",
        "doc_ver/folio/migration_operations.py", "doc_ver/folio/build_config.py",
        "doc_ver/folio/comparison.py", "doc_ver/folio/office_view.py", "doc_ver/folio/powerpoint.py",
        "doc_ver/folio/word_preview.py", "doc_ver/folio/word_structure.py",
        "doc_ver/folio/migrations/0006_commit_author.py", "doc_ver/folio/migrations/0007_merge_author_history.py",
        "doc_ver/releases/migrations/0002_build_inputs.py",
        "doc_ver/releases/migrations/0003_worker_operations_and_update_key.py",
        "deploy/docver-gunicorn.service", "docker/docver-build-worker.service",
        "deploy/nginx-http.conf", "deploy/nginx-https.conf", "scripts/setup-ubuntu.sh",
    }
    for app in ("folio", "user", "website", "releases"):
        required.update({f"doc_ver/{app}/__init__.py", f"doc_ver/{app}/models.py",
                         f"doc_ver/{app}/migrations/__init__.py", f"doc_ver/{app}/migrations/0001_initial.py"})
    for number in range(1, 12):
        if not any(name.startswith(f"doc_ver/user/migrations/{number:04d}_") for name in names):
            raise ValueError(f"Missing committed user migration {number:04d}")
    missing = sorted(required - names)
    if missing:
        raise ValueError("Missing committed inputs:\n" + "\n".join(missing))
    # Catch additional relative application imports, not only the historical omissions.
    for name in sorted(names):
        if not name.startswith("doc_ver/folio/") or not name.endswith(".py"):
            continue
        tree = ast.parse(git("show", f"{commit}:{name}"), filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level and node.module:
                parent = PurePosixPath(name).parent
                for _ in range(node.level - 1):
                    parent = parent.parent
                module = str(parent.joinpath(*node.module.split(".")))
                if module + ".py" not in names and module + "/__init__.py" not in names:
                    raise ValueError(f"{name}:{node.lineno}: missing committed module {module}")
    if {name for name in names if name.startswith("docker/Dockerfile")} != {"docker/Dockerfile"}:
        raise ValueError("Expected exactly one desktop Dockerfile")
    return len(names)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--commit", default="HEAD")
    args = parser.parse_args()
    print("Verified committed source:", verify(args.repository, args.commit), "files")
