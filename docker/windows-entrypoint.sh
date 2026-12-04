#!/bin/sh
set -eu
# Each job gets a writable Wine prefix; no root privileges or network are needed.
export WINEPREFIX=/tmp/docver-wine
cp -R /opt/wine "$WINEPREFIX"
exec xvfb-run -a wine 'C:\Python\python.exe' 'Z:\source\build-desktop.py'
