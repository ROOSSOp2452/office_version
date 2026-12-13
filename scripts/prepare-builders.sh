#!/bin/sh
# Trusted operator command. .env must be administrator-owned shell assignments.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
if [ -f "${DOCVER_ENV_FILE:-.env}" ]; then
    set -a
    . "${DOCVER_ENV_FILE:-./.env}"
    set +a
fi
: "${UBUNTU_IMAGE:?Set ubuntu:24.04@sha256 digest}"
: "${APT_SNAPSHOT:?Set immutable Ubuntu snapshot timestamp}"
: "${PYTHON_WINDOWS_SHA256:?Set verified Python installer checksum}"
: "${INNO_SHA256:?Set verified Inno Setup installer checksum}"
case "$UBUNTU_IMAGE" in ubuntu:24.04@sha256:*) ;; *) echo 'Pin ubuntu:24.04 by digest' >&2; exit 2;; esac
# No application source or server files enter the Docker build context.
docker build --platform linux/amd64 --file docker/Dockerfile --tag docver-desktop-builder:prepared \
    --build-arg "UBUNTU_IMAGE=$UBUNTU_IMAGE" --build-arg "APT_SNAPSHOT=$APT_SNAPSHOT" \
    --build-arg "PYTHON_WINDOWS_VERSION=${PYTHON_WINDOWS_VERSION:-3.13.5}" \
    --build-arg "PYTHON_WINDOWS_SHA256=$PYTHON_WINDOWS_SHA256" \
    --build-arg "INNO_VERSION=${INNO_VERSION:-6.7.4}" --build-arg "INNO_SHA256=$INNO_SHA256" docker
docker image inspect --format 'BUILD_IMAGE={{.Id}}' docver-desktop-builder:prepared
printf '%s\n' 'Copy BUILD_IMAGE above to .env. Set RELEASE_SOURCE_COMMIT to the reviewed full commit; restart the host worker and web service to reload configuration.'
