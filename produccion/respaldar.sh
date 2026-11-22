#!/usr/bin/env bash
# Compatibility wrapper: the backup script is now backup.sh. The live server and
# older deployment handovers still call this name.
set -uo pipefail
exec "$(dirname "${BASH_SOURCE[0]}")/backup.sh" "$@"
