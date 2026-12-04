#!/bin/sh
set -eu
exec sh "$(dirname "$0")/release-command.sh" publish "${1:?Usage: publish-release.sh VERSION}"
