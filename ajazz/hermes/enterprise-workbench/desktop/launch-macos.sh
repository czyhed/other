#!/bin/bash
set -eu
if [[ $(uname -s) != Darwin || $# != 1 || ! -f "$1" ]]; then
  printf '%s\n' '用法（macOS）：launch-macos.sh 配置文件.json' >&2
  exit 2
fi
here=$(cd "$(dirname "$0")" && pwd -P)
config=$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")
electron="$here/../../apps/desktop/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"
if [[ ! -x "$electron" ]]; then
  printf '%s\n' '缺少工作区已锁定的 Electron。请先准备好 apps/desktop 的构建环境。' >&2
  exit 1
fi
unset ELECTRON_RUN_AS_NODE ELECTRON_ENABLE_LOGGING NODE_OPTIONS
exec "$electron" "$here" "--workbench-config=$config"
