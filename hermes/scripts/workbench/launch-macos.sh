#!/bin/bash
# Launch the built native checkout, not the installed Hermes app or the webapp.
set -euo pipefail
umask 077
usage='Usage: scripts/workbench/launch-macos.sh [--check]
  No arguments: prepare the validation edition and open its native window.
  --check: prepare and verify the isolated CLI/config without starting a gateway or model.
  Private state: ~/Library/Application Support/Hermes Validation/
  Requires the built apps/desktop/dist and its Electron runtime for GUI launch.'
profile_name=validation
base="$HOME/Library/Application Support/Hermes Validation"
store="$base/runtime"
skills="$base/skills"
case "${1:-}" in
  --help|-h) printf '%s\n' "$usage"; exit 0 ;;
  ''|--check) [[ $# -le 1 ]] || exit 2 ;;
  --employee|--prepare-employee)
    [[ $# == 4 && $2 =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ && $3 =~ ^[0-9a-f]{64}$ ]] || exit 2
    base="$HOME/Library/Application Support/Enterprise Workbench/workspaces/$2"
    if [[ $1 == --employee ]]; then exec 9<&0 </dev/null; fi
    profile_name=employee
    store="$HOME/Library/Application Support/Enterprise Workbench/tools"
    skills="$base/company-skills/$3"
    [[ -d "$skills" && ! -L "$skills" ]] || exit 1 ;;
  *) printf '%s\n' "$usage" >&2; exit 2 ;;
esac
[[ $(uname -s) == Darwin ]] || { printf 'Expected macOS.\n' >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(cd "$here/../.." && pwd -P)
app="$repo/apps/desktop"
home="$base/hermes"
profile="$home/profiles/$profile_name"
files="$base/files"
userdata="$base/desktop"
for dir in "$base" "$home" "$home/profiles" "$profile" "$store" "$files" "$skills" "$userdata" "$base/user"; do
  [[ ! -L "$dir" ]] || { printf 'Refusing symlinked validation directory: %s\n' "$dir" >&2; exit 1; }
  mkdir -p "$dir"
done
if [[ ${1:-} != --check && (! -f "$app/dist/index.html" || ! -f "$app/dist/electron-main.mjs") ]]; then
  printf 'Missing native desktop build in %s/dist (dist-webapp is not a substitute).\n' "$app" >&2; exit 1
fi
# Start clean: inherited profile pins, remote gateway URLs, provider keys, Python
# injection and Electron dev flags must never select another installation.
private=(/usr/bin/env -i HOME="$base/user" USER="$(id -un)" PATH='/usr/bin:/bin:/usr/sbin:/sbin'
  LANG="${LANG:-en_US.UTF-8}" TMPDIR="${TMPDIR:-/tmp}" HERMES_HOME="$home" HERMES_RUNTIME_DIR="$store"
  PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$repo")
cd "$repo"
# A checkout's Python can bootstrap PM; only the isolated PM generation runs Hermes.
. "$repo/scripts/_activation.sh"
boot=$(HERMES_RUNTIME_DIR="$store" hermes_bootstrap_python "$repo" || hermes_bootstrap_python "$repo" || command -v python3)
if ! "${private[@]}" "$boot" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
  printf 'A Hermes bootstrap Python or Python 3.11+ on PATH is required.\n' >&2; exit 1
fi
py=$("${private[@]}" "$boot" -c '
import pm
from pathlib import Path
from pm.environments import project_python
from pm.client import ensure_tools_for_sync
ensure_tools_for_sync()
pm.sync_venv(["all"], explicit=True)
print(project_python(Path.cwd()))')
[[ -x "$py" && "$py" == "$(cd "$home" && pwd -P)/installs/"* ]] || { printf 'PM did not select this workspace environment: %s\n' "$py" >&2; exit 1; }
"${private[@]}" HERMES_HOME="$profile" "$py" "$here/validation_profile.py" "$base" "$profile_name" "$skills" "${4:-}"
if [[ ${1:-} == --check ]]; then
  "${private[@]}" "$py" "$repo/hermes" --profile "$profile_name" config path
  exec "${private[@]}" "$py" "$repo/hermes" --profile "$profile_name" config get skills.external_dirs --json
fi
# Launch Electron against this package.json (main=dist/electron-main.mjs).
# A packaged Canary's bundled payload takes precedence over source overrides.
electron="$app/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"
pm_path=$("${private[@]}" "$py" -c 'import pm; print(pm.env_for("node", "pnpm", base_env={})["PATH"])')
if [[ ${1:-} == --prepare-employee ]]; then
  # Only non-secret runtime paths cross stdout to the owning Electron main process.
  exec "${private[@]}" "$py" -c 'import json, sys; print(json.dumps(dict(python=sys.executable, path=sys.argv[1])))' "$pm_path"
fi
desktop=("${private[@]}" PATH="$pm_path:/usr/bin:/bin:/usr/sbin:/sbin" HERMES_DESKTOP_USER_DATA_DIR="$userdata"
  HERMES_DESKTOP_ISOLATED_BACKEND=1 HERMES_DESKTOP_SKIP_PROTOCOL_REGISTRATION=1 HERMES_DESKTOP_CDP_PORT=off
  HERMES_DESKTOP_HERMES_ROOT="$repo" HERMES_DESKTOP_PYTHON="$py" HERMES_DESKTOP_CWD="$files")
if [[ $profile_name == employee ]]; then
  desktop+=(WORKBENCH_MODEL_POLICY="$4" "$py" "$repo/enterprise-workbench/runtime/owned_gateway.py")
fi
cd "$files"
if [[ -x "$electron" ]]; then exec "${desktop[@]}" "$electron" "$app" --profile "$profile_name"; fi
exec "${desktop[@]}" pnpm --dir "$app" exec electron . --profile "$profile_name"
