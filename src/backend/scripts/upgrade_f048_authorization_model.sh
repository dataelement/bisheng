#!/bin/bash
# Compatibility wrapper for the complete authorization-model/Catalog publisher.
# Run from src/backend with the service's config and a stopped maintenance window.
# Usage:
#   bash scripts/upgrade_f048_authorization_model.sh plan
#   bash scripts/upgrade_f048_authorization_model.sh apply --confirm-store-id STORE --confirm-target-model-checksum CHECKSUM --operator-id USER_ID
#   bash scripts/upgrade_f048_authorization_model.sh verify
# Restart all API/Celery/Beat/Linsight processes only after verify succeeds.
set -e

export PYTHONPATH="./"
export config="${config:-config.yaml}"

if [ -x ".venv/bin/python" ]; then
    PYTHON_BIN=".venv/bin/python"
elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python)"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
else
    echo "Python interpreter not found." >&2
    exit 1
fi

"${PYTHON_BIN}" scripts/upgrade_f048_authorization_model.py "$@"
