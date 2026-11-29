#!/usr/bin/env bash
# Host-side verification for src/lua hot reload.
#
# The end-to-end hot-reload test now lives in this plugin's own suite (the core
# repo keeps the unit version against a stub), so this script only has to run
# that file with the plugin's virtualenv.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
plugin_dir="$(cd "$script_dir/.." && pwd)"

python_bin=""
if [[ -x "$plugin_dir/.venv/bin/python" ]]; then
    python_bin="$plugin_dir/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    python_bin="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
    python_bin="$(command -v python)"
else
    echo "ERROR: no python interpreter found" >&2
    exit 1
fi

cd "$plugin_dir"
"$python_bin" -m pytest tests/test_hotreload_paths.py -q
