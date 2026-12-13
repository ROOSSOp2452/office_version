"""Install only Doc-Ver's own vhost, refusing collisions and restoring on failure."""
import os
from pathlib import Path
import re
import subprocess
import sys


def main():
    if os.geteuid() != 0 or sys.argv[1:] not in (["http"], ["https"]):
        raise SystemExit("Usage (root): python3 scripts/install-nginx.py http|https")
    root = Path(__file__).resolve().parents[1]
    target = Path("/etc/nginx/sites-available/docver.conf")
    link = Path("/etc/nginx/sites-enabled/docver.conf")
    include = Path("/etc/nginx/docver-releases.conf")
    marker = "# Managed by Doc-Ver setup"
    if target.exists() and not target.read_text().startswith(marker):
        raise SystemExit("Existing unowned Doc-Ver vhost; refusing overwrite")
    if link.exists() or link.is_symlink():
        if not link.is_symlink() or link.resolve() != target:
            raise SystemExit("Existing unrelated sites-enabled/docver.conf; refusing overwrite")
    dump = subprocess.check_output(["nginx", "-T"], text=True, stderr=subprocess.STDOUT)
    sections = re.split(r"# configuration file ([^\n]+):\n", dump)
    for index in range(1, len(sections), 2):
        filename, content = sections[index:index + 2]
        names = re.findall(r"\bserver_name\s+([^;]+);", content)
        if any("doc-ver.roosso.website" in name.split() for name in names) and Path(filename).resolve() != target:
            raise SystemExit("Domain already configured in " + filename + "; refusing changes")
    # Idempotent bootstrap must not downgrade an already configured TLS site.
    if sys.argv[1] == "http" and target.exists() and "listen 443 ssl" in target.read_text():
        print("Existing Doc-Ver HTTPS configuration retained")
        return
    release_text = marker + "\n" + (root / "docker/nginx-releases.conf").read_text()
    if include.exists() and not include.read_text().startswith(marker):
        raise SystemExit("Existing unowned release include; refusing overwrite")
    old = {p: p.read_bytes() if p.exists() else None for p in (target, include)}
    had_link = link.is_symlink()
    try:
        target.write_text((root / f"deploy/nginx-{sys.argv[1]}.conf").read_text())
        include.write_text(release_text)
        if not had_link:
            link.symlink_to(target)
        subprocess.run(["nginx", "-t"], check=True)
        subprocess.run(["systemctl", "reload", "nginx"], check=True)
    except Exception:
        for path, content in old.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(content)
        if not had_link:
            link.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    main()
