#!/bin/sh
# Run as root or a trusted operator able to read the selected environment.
set -eu
umask 0007
set -a
. "${DOCVER_ENV_FILE:-/opt/docver/config/web.env}"
set +a
cd /opt/docver/source/doc_ver
exec /opt/docver/worker-venv/bin/python manage.py "$@"
