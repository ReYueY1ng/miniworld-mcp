#!/usr/bin/env bash
# Offline verification entry point for the miniworld-mcp plugin.
#
# Run from anywhere; the script cd's to the plugin directory and uses the
# uv-managed .venv created by `uv sync --locked`.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if [[ -x .venv/bin/python ]]; then
    # shellcheck disable=SC1091
    source .venv/bin/activate
fi

echo "== ruff --version"
ruff --version

echo "== ruff check ."
ruff check .

echo "== pytest tests/ -q"
pytest tests/ -q

echo "== python tools/build_client.py --check"
python tools/build_client.py --check

if [[ -f tools/gen_official_contract.py ]]; then
    echo "== python tools/gen_official_contract.py --check"
    python tools/gen_official_contract.py --check
else
    echo "SKIP: tools/gen_official_contract.py does not exist yet (added by a later plan todo)"
fi

echo "== python tools/check_docs.py"
python tools/check_docs.py

echo "== tools/check.sh: PASS"
