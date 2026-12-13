#!/bin/sh
set -eu
case "${RENEWED_LINEAGE:-}" in
    /etc/letsencrypt/live/doc-ver.roosso.website) nginx -t && systemctl reload nginx ;;
esac
