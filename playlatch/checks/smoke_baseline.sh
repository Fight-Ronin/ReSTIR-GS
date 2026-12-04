#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
venv_dir="${VIRTUAL_ENV:-${TMPDIR:-$HOME/.cache}/playlatch-repair-venv}"
PYTHON="${PYTHON:-$venv_dir/bin/python}"
if ! command -v "$PYTHON" >/dev/null; then
    printf 'Missing Python executable: %s\nSee playlatch/tests/README.md for setup.\n' "$PYTHON" >&2
    exit 1
fi

export PYTHONDONTWRITEBYTECODE=1
"$PYTHON" -m unittest discover -v -s playlatch/tests
