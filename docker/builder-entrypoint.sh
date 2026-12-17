#!/bin/sh
set -eu
# Fail before executing source built against a different dependency contract.
cmp /source/docker/requirements.desktop.txt /opt/locks/requirements.desktop.txt
cmp /source/docker/bundle-policy.py /opt/toolchain/bundle-policy.py
export HOME=/tmp
export DOCVER_SOURCE_ROOT=/source
export DOCVER_OUTPUT_DIR=/output
export PYINSTALLER_CONFIG_DIR=/cache
case "${BUILD_PLATFORM:?Set BUILD_PLATFORM=windows or linux}" in
  linux)
    exec /opt/linux/bin/python /source/docker/build-desktop.py
    ;;
  windows)
    export WINEPREFIX=/tmp/docver-wine
    export XDG_RUNTIME_DIR=/tmp/runtime-docver
    mkdir -m 700 -p "$XDG_RUNTIME_DIR"
    cp -R /opt/wine "$WINEPREFIX"
    chmod -R u+rwX "$WINEPREFIX"
    echo "[DocVer] Initializing Wine"
    timeout -k 30s 180s xvfb-run -a wineboot --update

    echo "[DocVer] Restarting Wine server"
    timeout -k 15s 60s wineserver -k
    timeout -k 15s 60s wineserver -w

    echo "[DocVer] Starting Windows application build"
    export DOCVER_SOURCE_ROOT=Z:/source DOCVER_OUTPUT_DIR=Z:/output DOCVER_CACHE_DIR=Z:/cache
    exec xvfb-run -a wine 'C:\Python\python.exe' 'Z:\source\docker\build-desktop.py'
    ;;
  *) echo 'Unsupported platform' >&2; exit 2 ;;
esac
