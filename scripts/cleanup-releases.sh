#!/bin/sh
set -eu
exec sh "$(dirname "$0")/release-command.sh" cleanup "$@"
