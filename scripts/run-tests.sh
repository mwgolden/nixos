#!/usr/bin/env bash
# The repository's unit tests (tests/), as the README runs them. Started
# from the web UI's Tests tab; works the same from a terminal.
set -euo pipefail
cd "$(dirname "$0")/.."
python=".venv/bin/python"
[ -x "$python" ] || python="python3"
exec "$python" -m unittest discover -s tests "$@"
