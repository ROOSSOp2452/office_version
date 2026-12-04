#!/bin/sh
set -eu
exec sh "$(dirname "$0")/release-command.sh" rollback "${1:?Usage: rollback-release.sh VERSION}"
