#!/usr/bin/env bash
# Start the web UI on http://127.0.0.1:8470/ from .venv and print its URL,
# or manage its accounts. See ui/README.md. On the UI machine the server
# runs as a NixOS service instead (docs/plans/HOME-CORE.md, 2.5).
#
# Usage: ./ui.sh [--port N]
#        ./ui.sh user add|reset|list|remove ...
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: ./ui.sh [--port N]
       ./ui.sh user add <name> | reset <name> | list | remove <name>

  --port N   Listen on 127.0.0.1:N instead of 8470.

Runs the server from .venv, after building the front end in ui/web/ when
it is missing or older than its sources (with npm if installed, otherwise
in a Node container). "user" manages the UI's accounts.
EOF
}

die() { echo "error: $*" >&2; exit 1; }

# The UI's accounts: python -m ui.server.users, from .venv.
if [ "${1:-}" = "user" ]; then
  shift
  cd "$(dirname "$0")"
  [ -x .venv/bin/python ] || die ".venv is missing; see the README's Quickstart"
  exec .venv/bin/python -m ui.server.users "$@"
fi

port="${NIXLAB_UI_PORT:-8470}"
while [ $# -gt 0 ]; do
  case "$1" in
    --port) [ $# -ge 2 ] || die "--port needs a number"; port="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done
[[ "$port" =~ ^[0-9]+$ ]] || die "--port needs a number"

repo_root="$(cd "$(dirname "$0")" && pwd)"
cd "$repo_root"

# The Node image used to build the front end when npm isn't installed.
node_image="node:22.23.5-bookworm-slim"

run_local() {
  local python=.venv/bin/python
  [ -x "$python" ] || die ".venv is missing; see the README's Quickstart"
  "$python" -I -c "import fastapi, uvicorn, yaml" 2>/dev/null \
    || die "the UI's libraries are missing from .venv: uv pip install --python .venv/bin/python -r requirements.txt"

  local web=ui/web
  needs_build() {
    [ -f "$web/dist/index.html" ] || return 0
    [ -n "$(find "$web/src" "$web/index.html" "$web/package.json" "$web/package-lock.json" \
              "$web/vite.config.ts" "$web/tsconfig.json" -newer "$web/dist/index.html" -print -quit)" ]
  }
  if needs_build; then
    echo "==> Building the front end" >&2
    if command -v npm >/dev/null; then
      (cd "$web" && npm ci --ignore-scripts --no-fund --no-audit && npm run build)
    elif command -v docker >/dev/null; then
      docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp \
        -v "$repo_root/$web:/web" -w /web "$node_image" \
        sh -c 'npm ci --ignore-scripts --no-fund --no-audit && npm run build'
    else
      die "building the front end needs npm or Docker"
    fi
  fi

  # Without an account no one can log in: offer to make the first one.
  if ! "$python" -I -c 'import sys; sys.path.insert(0, "."); from ui.server.users import Accounts, default_path; sys.exit(0 if Accounts(default_path(".")).names() else 1)'; then
    if [ -t 0 ]; then
      local answer name
      read -r -p "There are no accounts yet. Make an admin account now? [Y/n] " answer
      if [[ ! "$answer" =~ ^[Nn] ]]; then
        read -r -p "Account name: " name
        "$python" -m ui.server.users add "$name" || true
      fi
    else
      echo "There are no accounts yet: make one with ./ui.sh user add <name>" >&2
    fi
  fi

  exec "$python" -m ui.server --port "$port"
}

run_local
