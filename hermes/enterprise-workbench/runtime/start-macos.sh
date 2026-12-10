#!/bin/bash
# The login window supplies /me on stdin; no server credential enters Hermes.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd -P)
[[ $# == 1 && $(uname -s) == Darwin ]] || { printf 'Expected a workspace UUID on macOS.\n' >&2; exit 2; }
. "$here/../../scripts/_activation.sh"
python=$(hermes_bootstrap_python "$here/../.." || command -v python3)
exec "$python" -I "$here/workspace.py" "$1"
