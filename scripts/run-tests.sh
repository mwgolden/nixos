#!/usr/bin/env bash
# The repository's unit tests (tests/), as the README runs them. Started
# from the web UI's Tests tab; works the same from a terminal.
set -euo pipefail
cd "$(dirname "$0")/.."
# The repository's virtualenv, or the UI machine's (../venv, beside the
# code), whose service has no python3 on its PATH.
python=python3
for candidate in .venv/bin/python ../venv/bin/python; do
  if [ -x "$candidate" ]; then python=$candidate; break; fi
done
exec "$python" -m unittest discover -s tests "$@"
