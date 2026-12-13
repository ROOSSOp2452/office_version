#!/bin/sh
set -eu
test "$(id -u)" = 0 || { echo 'Run with sudo' >&2; exit 1; }
email=${1:?Usage: sudo sh scripts/enable-https.sh CERTIFICATE_CONTACT_EMAIL}
cd /opt/docver/source
certbot certonly --webroot -w /var/www/docver-acme \
    --domain doc-ver.roosso.website --cert-name doc-ver.roosso.website \
    --non-interactive --agree-tos --email "$email" --keep-until-expiring
python3 scripts/install-nginx.py https
install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
install -m 0755 deploy/renew-docver.sh /etc/letsencrypt/renewal-hooks/deploy/docver-nginx.sh
systemctl enable --now certbot.timer
