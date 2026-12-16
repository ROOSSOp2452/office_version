#!/bin/sh
set -eu
umask 0007
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
if [ -f "${DOCVER_ENV_FILE:-.env}" ]; then
    set -a
    . "${DOCVER_ENV_FILE:-./.env}"
    set +a
fi
exec "${DOCVER_PYTHON:-/opt/docver/worker-venv/bin/python}" doc_ver/manage.py release "$@"
