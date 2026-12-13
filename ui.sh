#!/usr/bin/env bash
# Start the web UI on http://127.0.0.1:8470/ and print its URL, with the
# token it needs: from .venv, or with --docker from the project's image.
# See ui/README.md and docs/plans/WEB-UI.md.
#
# Usage: ./ui.sh [--docker] [--port N]
#        ./ui.sh user add|reset|list|remove ...
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: ./ui.sh [--docker] [--port N]
       ./ui.sh user add <name> | reset <name> | list | remove <name>

  --docker   Run the server in the project's Docker image, which has
             Python, Ansible and Nix. Needs only Docker, proxmox/.env and
             the SSH keys on this machine.
  --port N   Listen on 127.0.0.1:N instead of 8470.

Without --docker, runs the server from .venv, after building the front
end in ui/web/ when it is missing or older than its sources (with npm if
installed, otherwise in a Node container).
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
docker_mode=false
while [ $# -gt 0 ]; do
  case "$1" in
    --port) [ $# -ge 2 ] || die "--port needs a number"; port="$2"; shift ;;
    --docker) docker_mode=true ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done
[[ "$port" =~ ^[0-9]+$ ]] || die "--port needs a number"

repo_root="$(cd "$(dirname "$0")" && pwd)"
cd "$repo_root"

# The Node image used when npm isn't installed. Same as the Dockerfile's.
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

# Nix store volumes from older images can't be used again; offer to free
# their space.
offer_volume_cleanup() {
  local keep="$1" old
  old="$(docker volume ls -q --filter name=nixos-lab-nix- | grep -vx "$keep" || true)"
  [ -n "$old" ] || return 0
  echo "Nix store volumes from older images: $(echo "$old" | tr '\n' ' ')" >&2
  if [ -t 0 ]; then
    local answer
    read -r -p "Remove them? [y/N] " answer
    if [[ "$answer" =~ ^[Yy] ]]; then
      # A volume still in use by a container is left, and docker says so.
      echo "$old" | xargs docker volume rm >&2 || true
    fi
  else
    echo "Remove them with: docker volume rm $(echo "$old" | tr '\n' ' ')" >&2
  fi
}

# Docker: the same paths inside and out, so that proxmox/.env, run logs and
# Ansible's output mean the same thing on both sides (docs/plans/WEB-UI.md,
# "Same paths inside and out").
run_docker() {
  command -v docker >/dev/null || die "Docker is not installed"
  docker info >/dev/null 2>&1 || die "cannot reach the Docker daemon"
  [ -n "${HOME:-}" ] && [ -d "$HOME" ] || die "HOME is not set to a directory"

  echo "==> Building the image (cached after the first time)" >&2
  docker build --build-arg UID="$(id -u)" --build-arg GID="$(id -g)" -t nixos-lab . >&2
  docker build --target nix --build-arg UID="$(id -u)" --build-arg GID="$(id -g)" \
    -t nixos-lab:nix . >/dev/null

  # The Nix store, shared with bootstrap.sh: a volume named after the nix
  # stage's image ID, since /nix also holds the Nix install.
  local nix_id nix_volume
  nix_id="$(docker image inspect -f '{{.Id}}' nixos-lab:nix | cut -d: -f2 | cut -c1-12)"
  nix_volume="nixos-lab-nix-$nix_id"
  offer_volume_cleanup "$nix_volume"

  local mounts=(
    -v "$repo_root:$repo_root"
    -v "$nix_volume:/nix"
    # HOME is the workstation's path, on a scratch filesystem owned by
    # you, with your ~/.ssh in it: deploys update known_hosts, and SSH
    # certificates and config live there.
    --tmpfs "$HOME:rw,exec,uid=$(id -u),gid=$(id -g),mode=0755"
  )
  [ -d "$HOME/.ssh" ] && mounts+=(-v "$HOME/.ssh:$HOME/.ssh")

  # Key files named in proxmox/.env that aren't under ~/.ssh, at their own
  # paths, read-only. Read by sourcing the file, as the playbooks' users do.
  if [ -f proxmox/.env ]; then
    local path
    while IFS= read -r path; do
      [ -n "$path" ] || continue
      case "$path" in "$HOME/.ssh/"*) continue ;; esac
      [ -e "$path" ] && mounts+=(-v "$path:$path:ro")
    done < <(
      env -i HOME="$HOME" PATH="$PATH" bash -c '
        set -a; source proxmox/.env >/dev/null
        for key in NIXOS_INSTALLER_KEY NIXOS_INSTALLER_PUBLIC_KEY \
                   NIXOS_DEPLOYMENT_PUBLIC_KEY NIXOS_DEPLOYMENT_PRIVATE_KEY; do
          printf "%s\n" "${!key:-}"
        done'
    )
  fi

  local env_args=(-e "HOME=$HOME" -e "NIXLAB_UI_PORT=$port")
  if [ -n "${SSH_AUTH_SOCK:-}" ] && [ -S "$SSH_AUTH_SOCK" ]; then
    mounts+=(-v "$SSH_AUTH_SOCK:$SSH_AUTH_SOCK")
    env_args+=(-e "SSH_AUTH_SOCK=$SSH_AUTH_SOCK")
  fi

  local tty=(-i)
  [ -t 0 ] && [ -t 1 ] && tty=(-it)

  echo "==> Starting the UI in Docker" >&2
  exec docker run --rm "${tty[@]}" --init \
    --name "nixlab-ui-$port" \
    --network host \
    --user "$(id -u):$(id -g)" \
    "${mounts[@]}" "${env_args[@]}" \
    -w "$repo_root" \
    nixos-lab \
    python -m ui.server --port "$port"
}

if $docker_mode; then
  run_docker
else
  run_local
fi
