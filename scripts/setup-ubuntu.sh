#!/bin/sh
# Fresh Ubuntu 24.04 bootstrap; deliberately does not alter shared Nginx/DB config.
set -eu
test "$(id -u)" = 0 || { echo 'Run with sudo' >&2; exit 1; }
. /etc/os-release
test "$ID:$VERSION_ID" = ubuntu:24.04 || { echo 'Ubuntu 24.04 required' >&2; exit 1; }
test "$(dpkg --print-architecture)" = amd64 || { echo 'x86-64 required' >&2; exit 1; }
cd /opt/docver/source
test "$(stat -c %U .)" = root || { echo 'Use a trusted root-owned checkout at /opt/docver/source' >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl git python3 python3-venv python3-dev build-essential \
    nginx certbot openssl unzip file
if ! command -v docker >/dev/null 2>&1; then
    # Refuse conflicting packages instead of removing anything from a shared host.
    if dpkg-query -W -f='${Status}\n' docker.io podman-docker containerd runc 2>/dev/null | grep -q 'install ok installed'; then
        echo 'Conflicting Docker packages found; resolve explicitly with the host operator.' >&2
        exit 1
    fi
    install -d -m 0755 /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docver-docker.asc
    chmod 0644 /etc/apt/keyrings/docver-docker.asc
    if [ ! -f /etc/apt/sources.list.d/docver-docker.sources ]; then
        cat > /etc/apt/sources.list.d/docver-docker.sources <<'EOF'
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: amd64
Signed-By: /etc/apt/keyrings/docver-docker.asc
EOF
    fi
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin
fi
docker --version | grep -q '^Docker version' || { echo 'Docker Engine required, not a compatibility shim' >&2; exit 1; }
systemctl enable --now docker nginx
docker info >/dev/null
for group in docver-releases docver-logs docver-db; do
    getent group "$group" >/dev/null || groupadd --system "$group"
done
for account in docver-web docver-build; do
    id "$account" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$account"
done
usermod -aG docker,docver-releases,docver-logs,docver-db docver-build
usermod -aG docver-releases,docver-logs,docver-db docver-web
usermod -aG docver-releases www-data
if id -nG docver-web | tr ' ' '\n' | grep -qx docker; then
    echo 'Remove docver-web from the docker group before continuing.' >&2
    exit 1
fi
install -d -o root -g root -m 0755 /opt/docver/config /opt/docver/data /var/www/docver-acme
install -d -o root -g docver-build -m 0750 /opt/docver/secrets
install -d -o docver-build -g docver-releases -m 2750 /opt/docver/data/releases
install -d -o docver-build -g docver-logs -m 2750 /opt/docver/data/logs
install -d -o docver-build -g docver-build -m 0700 /opt/docver/data/work /opt/docver/data/cache
install -d -o docver-web -g docver-web -m 0700 /opt/docver/data/internal-history /opt/docver/data/graphs
install -d -o docver-web -g www-data -m 2750 /opt/docver/data/media
install -d -o root -g root -m 0755 /opt/docver/data/static
python3 -m venv /opt/docver/worker-venv
/opt/docver/worker-venv/bin/pip install -r docker/requirements.backend.txt
/opt/docver/worker-venv/bin/pip check
# Stop only existing Doc-Ver consumers before changing DB permissions/migrating.
# On failure leave them stopped so an operator can inspect and resume safely.
for unit in docver-gunicorn docver-build-worker; do
    if systemctl cat "$unit.service" >/dev/null 2>&1; then
        systemctl stop "$unit.service"
    fi
done
/opt/docver/worker-venv/bin/python scripts/provision-host.py
sh scripts/host-manage.sh migrate --plan
sh scripts/host-manage.sh migrate --noinput
sh scripts/host-manage.sh collectstatic --noinput
sh scripts/host-manage.sh check --deploy
install -m 0644 deploy/docver-gunicorn.service /etc/systemd/system/docver-gunicorn.service
install -m 0644 docker/docver-build-worker.service /etc/systemd/system/docver-build-worker.service
systemctl daemon-reload
systemctl enable --now docver-gunicorn docver-build-worker
python3 scripts/install-nginx.py http
printf '%s\n' 'Bootstrap complete. Follow docs/ubuntu-production.md for TLS, public-key commit and build inputs.'
