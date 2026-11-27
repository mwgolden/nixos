#!/usr/bin/env bash
# Start the web UI on http://127.0.0.1:8470/ and print its URL, with the
# token it needs. See ui/README.md and docs/plans/WEB-UI.md.
#
# Usage: ./ui.sh [--port N]
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: ./ui.sh [--port N]

  --port N   Listen on 127.0.0.1:N instead of 8470.

Runs the server from .venv. Builds the front end in ui/web/ first when it
is missing or older than its sources, with npm if installed, otherwise in a
Node container.
EOF
}

die() { echo "error: $*" >&2; exit 1; }

port="${NIXLAB_UI_PORT:-8470}"
while [ $# -gt 0 ]; do
  case "$1" in
    --port) [ $# -ge 2 ] || die "--port needs a number"; port="$2"; shift ;;
    --docker) die "running in Docker isn't implemented yet (step 4 of docs/plans/WEB-UI.md)" ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done

repo_root="$(cd "$(dirname "$0")" && pwd)"
cd "$repo_root"

python=.venv/bin/python
[ -x "$python" ] || die ".venv is missing; see the README's Quickstart"
"$python" -I -c "import fastapi, uvicorn, yaml" 2>/dev/null \
  || die "the UI's libraries are missing from .venv: uv pip install --python .venv/bin/python fastapi uvicorn"

# The Node image used when npm isn't installed. Same major as the Dockerfile.
node_image="node:22.23.5-bookworm-slim"

web=ui/web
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

exec "$python" -m ui.server --port "$port"
