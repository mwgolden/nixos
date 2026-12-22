#!/usr/bin/env bash
# Pins a new template and runs the evaluation check against a draft of
# site/, before the web UI saves it (scripts/template_declare.py).
#
#   scripts/template-declare.sh --draft <name>
set -euo pipefail
cd "$(dirname "$0")/.."
python=python3
for candidate in .venv/bin/python ../venv/bin/python; do
  if [ -x "$candidate" ]; then python=$candidate; break; fi
done
exec "$python" scripts/template_declare.py "$@"
