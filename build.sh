#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export UV_CACHE_DIR="$PWD/.cache/uv"
export UV_PYTHON_INSTALL_DIR="$UV_CACHE_DIR/python"
exec uv run --no-project --python 3.12 viewer.py build "$@"
