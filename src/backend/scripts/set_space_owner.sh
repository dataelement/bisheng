#!/bin/bash
set -e
export PYTHONPATH="./"
if [ -x ".venv/bin/python" ]; then
    PYTHON_BIN=".venv/bin/python"
elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python)"
else
    PYTHON_BIN="$(command -v python3)"
fi
exec "$PYTHON_BIN" scripts/set_space_owner.py "$@"
