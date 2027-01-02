#!/usr/bin/env bash
# Evaluates one stub host of each type against each template's nixpkgs, so
# a role that doesn't evaluate on a release shows up before any VM changes
# (docs/plans/completed/NIXOS-TEMPLATES.md, 3.9). Nothing is built or deployed.
#
#   scripts/check-eval.sh [--template <name>] [--site <folder>] [<type>...]
#
# --template: a template in site/templates.yaml (default: every one it
# declares). --site: a folder with the site/ files to use instead of the
# network files' (the web UI's New template..., before the template is
# saved). Types: the roles to check (default: all of them).
#
# For each template:
# 1. playbooks/check-eval.yaml renders each stub host of
#    scripts/check-eval/eval.yaml into a folder, as a deploy would write
#    /etc/nixos, with the site's own site/ files;
# 2. scripts/check-eval/evaluate.sh fetches the template's pin, checked
#    against its hash as a deploy does on the VM, and evaluates each host's
#    config.system.build.toplevel.drvPath with it (scripts/check-eval/eval.nix).
#
# Needs Nix: the machine's own (the UI machine has it), else Docker and the
# project's Nix image (nixos-lab:nix). Started from the web UI's Tests tab;
# works the same from a terminal. CHECK_EVAL_KEEP=1 keeps what it
# rendered and the logs.
set -euo pipefail
cd "$(dirname "$0")/.."

usage() { echo "Usage: scripts/check-eval.sh [--template <name>] [--site <folder>] [<type>...]" >&2; exit 2; }
template=""
site=""
types=()
while [ $# -gt 0 ]; do
  case "$1" in
    --template) [ $# -ge 2 ] || usage; template=$2; shift ;;
    --site) [ $# -ge 2 ] || usage; site=$2; shift ;;
    -*) usage ;;
    *) types+=("$1") ;;
  esac
  shift
done

if command -v nix-instantiate >/dev/null; then
  nix_run() { bash "$@"; }
elif command -v docker >/dev/null && docker image inspect nixos-lab:nix >/dev/null 2>&1; then
  nix_run() { docker run --rm -v "$work:$work" -w "$work" nixos-lab:nix bash "$@"; }
else
  echo "error: this needs Nix, or Docker with the nixos-lab:nix image (docker build -t nixos-lab:nix .)." >&2
  exit 1
fi

# The repository's virtualenv, or the UI machine's (../venv, beside the
# code), whose service has no python3 on its PATH; ansible-playbook from
# the same place.
python=python3
for candidate in .venv/bin/python ../venv/bin/python; do
  if [ -x "$candidate" ]; then python=$candidate; break; fi
done
ansible_playbook=ansible-playbook
[ -x "$(dirname "$python")/ansible-playbook" ] && ansible_playbook=$(dirname "$python")/ansible-playbook
[ -n "$site" ] || site=$("$python" -c 'import os, sys; sys.path.insert(0, "plugins/filter"); import nixlab_settings as s; print(s.site_dir(os.getcwd()))')
if [ ! -d "$site/site" ]; then
  echo "error: $site/site is missing: there are no site settings to check against." >&2
  exit 1
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/check-eval.XXXXXX")
# CHECK_EVAL_KEEP=1 keeps the rendered files and the logs, to look into a failure.
if [ -n "${CHECK_EVAL_KEEP:-}" ]; then
  trap 'echo "==> Kept $work"' EXIT
else
  trap 'rm -rf "$work"' EXIT
fi
mkdir -p "$work/net"
cp -r "$site/site" "$work/net/site"
cp scripts/check-eval/eval.yaml scripts/check-eval/eval-upstream.yaml scripts/check-eval/eval-transit.yaml "$work/net/"
cp -r scripts/check-eval/app-settings "$work/net/app-settings"
cp scripts/check-eval/eval.nix scripts/check-eval/evaluate.sh "$work/"

# common.nix writes the deployment key into the admin user's
# authorized_keys; any key does here.
if [ -z "${NIXOS_DEPLOYMENT_PUBLIC_KEY:-}" ] || [ ! -r "${NIXOS_DEPLOYMENT_PUBLIC_KEY/#\~/$HOME}" ]; then
  echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEvalStubKeyNotUsedAnywhere0000000000000000 check-eval" > "$work/stub.pub"
  export NIXOS_DEPLOYMENT_PUBLIC_KEY=$work/stub.pub
fi

# Renders and evaluates every stub host for one template; 1 if any fails.
check_template() {
  local name=$1 out=$work/$1 pin rev narhash release catalogues=()
  mkdir -p "$out"
  local args=(-e "eval_dir=$out" -e "network_config_dir=$work/net" -e "template=$name")
  [ ${#types[@]} -gt 0 ] && args+=(-e "types=$(IFS=,; echo "${types[*]}")")
  echo "==> $name: rendering the stub hosts"
  if ! "$ansible_playbook" playbooks/check-eval.yaml "${args[@]}" > "$out.render.log" 2>&1; then
    grep -E '^\[ERROR\]' "$out.render.log" >&2 || cat "$out.render.log" >&2
    echo "error: rendering the stub hosts for $name failed (above)." >&2
    return 1
  fi
  # Every host has the same nixpkgs.json: the template's pin.
  pin=$(ls "$out"/*/nixpkgs.json | head -1)
  read -r rev narhash < <("$python" -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["rev"], d["narHash"])' "$pin")
  # The application settings catalogues for its release, to compare their
  # versions with this pin's.
  release=$(sed -n 's/.*system.stateVersion = "\([0-9.]*\)".*/\1/p' "$(ls "$out"/*/state-version.nix | head -1)")
  mkdir -p "$out.catalogues"
  for keys in roles/*/app-settings-keys."$release".json; do
    [ -e "$keys" ] || continue
    mkdir -p "$out.catalogues/$(basename "$(dirname "$keys")")"
    cp "$keys" "$out.catalogues/$(basename "$(dirname "$keys")")/"
    catalogues+=("$out.catalogues/$(basename "$(dirname "$keys")")/$(basename "$keys")")
  done
  echo "==> $name: evaluating against nixpkgs ${rev:0:7} (release $release)"
  if nix_run "$work/evaluate.sh" "$out" "$rev" "$narhash" "$work/eval.nix" "${catalogues[@]}"; then
    echo "==> $name: every stub host evaluates against its nixpkgs (${rev:0:7})."
  else
    echo "==> $name: some stub hosts don't evaluate against its nixpkgs (${rev:0:7}): see above." >&2
    return 1
  fi
}

# Without --template, every template the site declares: hosts on any of
# them may be of any type.
if [ -n "$template" ]; then
  names=("$template")
else
  mapfile -t names < <("$python" -c '
import sys, yaml
print("\n".join(sorted((yaml.safe_load(open(sys.argv[1])) or {}).get("templates") or {})))' "$site/site/templates.yaml")
fi
if [ ${#names[@]} -eq 0 ] || [ -z "${names[0]}" ]; then
  echo "error: $site/site/templates.yaml declares no templates." >&2
  exit 1
fi
echo "==> Site files: $site; templates: ${names[*]}"
failed=()
for name in "${names[@]}"; do
  check_template "$name" || failed+=("$name")
done
if [ ${#failed[@]} -gt 0 ]; then
  echo "==> Not every stub host evaluates on: ${failed[*]}." >&2
  exit 1
fi
