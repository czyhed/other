#!/bin/bash
# Build the employee edition into the same dist location used by the native launcher.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v pnpm >/dev/null || { printf '请先按 README 在 Bash 中 source ./activate，使用仓库锁定的 Node/pnpm。\n' >&2; exit 1; }
pnpm install --frozen-lockfile
pnpm --dir apps/desktop exec install-electron
VITE_WORKBENCH_EDITION=employee pnpm --dir apps/desktop run build
