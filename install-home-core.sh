#!/usr/bin/env bash
# A fresh install of the home core: the template, the UI machine, OpenBao
# and gitea, from an empty Proxmox node (docs/plans/HOME-CORE.md, 6.2).
# For an install made before, follow docs/MIGRATING-TO-HOME-CORE.md instead:
# this refuses one.
#
# Usage: ./install-home-core.sh [--check] [--defaults] [--no-gitea] [--set KEY=VALUE ...]
#
# Needs what ./bootstrap.sh needs (proxmox/.env, the project's virtualenv
# in .venv). It asks for the settings once, with defaults, and can be run
# again after a failure: it skips what is done.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "The project's virtualenv (.venv) is missing; see README.md." >&2
  exit 2
fi
if [ -f proxmox/.env ]; then
  set -a; . proxmox/.env; set +a
fi
exec .venv/bin/python -m install.home_core "$@"
