#!/bin/sh
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PLUGIN_DIR="$(CDPATH= cd -- "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(CDPATH= cd -- "${PLUGIN_DIR}/../../.." 2>/dev/null && pwd || pwd)"

if [ -z "${CAUSALHARNESS_CACHE:-}" ] && [ ! -f "${HOME}/.cache/causalharness/python-3.15.2-wasi.zip" ]; then
  if [ -f "${REPO_ROOT}/.local/cache/python-3.15.2-wasi.zip" ]; then
    CAUSALHARNESS_CACHE="${REPO_ROOT}/.local/cache"
    export CAUSALHARNESS_CACHE
  fi
fi

if [ -d "${REPO_ROOT}/src/causalharness" ]; then
  PYTHONPATH="${REPO_ROOT}/src${PYTHONPATH:+:${PYTHONPATH}}"
  export PYTHONPATH
fi

if [ -x "${REPO_ROOT}/.venv/bin/python" ]; then
  exec "${REPO_ROOT}/.venv/bin/python" -m causalharness.mcp_server
fi

if command -v causalharness >/dev/null 2>&1; then
  exec causalharness mcp
fi

exec python3 -m causalharness.mcp_server
