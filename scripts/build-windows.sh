#!/bin/sh
set -eu
version=${1:?Usage: build-windows.sh VERSION [--rebuild] [--packaging onedir]}
shift
exec sh "$(dirname "$0")/release-command.sh" build "$version" --platform windows "$@"
