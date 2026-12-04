#!/bin/sh
set -eu
version=${1:?Usage: cancel-build.sh VERSION [--platform windows|linux|both]}
shift
exec sh "$(dirname "$0")/release-command.sh" cancel "$version" "$@"
