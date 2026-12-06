#!/bin/sh
set -eu
# Each job gets a writable Wine prefix; no root privileges or network are needed.
export WINEPREFIX=/tmp/docver-wine
export WINEDEBUG=-all
export WINEDLLOVERRIDES="winebth=d"
export XDG_RUNTIME_DIR=/tmp/runtime-docver
mkdir -p "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
unset DISPLAY
cp -R /opt/wine "$WINEPREFIX"
echo "[DocVer] Wine prefix ready"
exec wine 'C:\Python\python.exe' 'Z:\source\build-desktop.py'
