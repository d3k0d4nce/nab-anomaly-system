#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON_BIN="${PYTHON:-}"
if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python >/dev/null 2>&1; then
        PYTHON_BIN=python
    elif command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN=python3
    else
        echo "Python не найден" >&2
        exit 2
    fi
fi

"$PYTHON_BIN" -m pip check

if ! "$PYTHON_BIN" -c "import pip_audit" >/dev/null 2>&1; then
    echo "pip-audit не установлен. Установите dev-зависимости:" >&2
    echo "  $PYTHON_BIN -m pip install -r requirements-dev.txt" >&2
    exit 2
fi

"$PYTHON_BIN" -m pip_audit -r requirements.txt
