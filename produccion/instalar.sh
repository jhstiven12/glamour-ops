#!/usr/bin/env bash
# Compatibility wrapper: the installer is now install.sh. The live server and
# older deployment handovers still call this name.
set -uo pipefail
exec "$(dirname "${BASH_SOURCE[0]}")/install.sh" "$@"
