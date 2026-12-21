#!/usr/bin/env bash
# Evaluates one stub host of each type against a template's nixpkgs, so a
# role that doesn't evaluate on a release shows up before any VM changes
# (docs/plans/NIXOS-TEMPLATES.md, 3.9). Nothing is built or deployed.
#
#   scripts/check-eval.sh [--template <name>] [<type>...]
#
# --template: a template in site/templates.yaml (default: the site's
# default). Types: the roles to check (default: all of them).
#
# 1. playbooks/check-eval.yaml renders each stub host of
#    scripts/check-eval/eval.yaml into a folder, as a deploy would write
#    /etc/nixos, with the site's own site/ files;
# 2. the template's pin is fetched and checked against its hash, as a
#    deploy does on the VM;
# 3. each host's config.system.build.toplevel.drvPath is evaluated with it.
#
# Needs Nix: the machine's own (the UI machine has it), else Docker and the
# project's Nix image (nixos-lab:nix). Started from the web UI's Tests tab;
# works the same from a terminal.
set -euo pipefail
cd "$(dirname "$0")/.."
code=$PWD

usage() { echo "Usage: scripts/check-eval.sh [--template <name>] [<type>...]" >&2; exit 2; }
template=""
types=()
while [ $# -gt 0 ]; do
  case "$1" in
    --template) [ $# -ge 2 ] || usage; template=$2; shift ;;
    -h|--help) usage ;;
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

python=python3
[ -x .venv/bin/python ] && python=.venv/bin/python
site=$("$python" -c 'import os, sys; sys.path.insert(0, "plugins/filter"); import nixlab_settings as s; print(s.site_dir(os.getcwd()))')
if [ ! -d "$site/site" ]; then
  echo "error: $site/site is missing: there are no site settings to check against." >&2
  exit 1
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/check-eval.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/net" "$work/out"
cp -r "$site/site" "$work/net/site"
cp scripts/check-eval/eval.yaml scripts/check-eval/eval-upstream.yaml "$work/net/"

# common.nix writes the deployment key into the admin user's
# authorized_keys; any key does here.
if [ -z "${NIXOS_DEPLOYMENT_PUBLIC_KEY:-}" ] || [ ! -r "${NIXOS_DEPLOYMENT_PUBLIC_KEY/#\~/$HOME}" ]; then
  echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEvalStubKeyNotUsedAnywhere0000000000000000 check-eval" > "$work/stub.pub"
  export NIXOS_DEPLOYMENT_PUBLIC_KEY=$work/stub.pub
fi

args=(-e "eval_dir=$work/out" -e "network_config_dir=$work/net")
[ -n "$template" ] && args+=(-e "template=$template")
[ ${#types[@]} -gt 0 ] && args+=(-e "types=$(IFS=,; echo "${types[*]}")")
echo "==> Rendering the stub hosts (site files: $site)"
if ! ansible-playbook playbooks/check-eval.yaml "${args[@]}" > "$work/render.log" 2>&1; then
  grep -E '^\[ERROR\]' "$work/render.log" >&2 || cat "$work/render.log" >&2
  echo "error: rendering the stub hosts failed (above)." >&2
  exit 1
fi

# Every host has the same nixpkgs.json: the template's pin.
cp scripts/check-eval/eval.nix "$work/eval.nix"
pin=$(ls "$work"/out/*/nixpkgs.json | head -1)
read -r rev narhash < <("$python" -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["rev"], d["narHash"])' "$pin")
echo "==> Evaluating against nixpkgs ${rev:0:7}"

cat > "$work/eval.sh" <<EOF
set -u
export NIX_CONFIG="experimental-features = nix-command"
src=\$(nix-instantiate --eval --read-write-mode --json --expr \
  'builtins.fetchTarball { url = "https://github.com/NixOS/nixpkgs/archive/$rev.tar.gz"; sha256 = "$narhash"; }' \
  2> "$work/fetch.log" | tr -d '"')
if [ -z "\$src" ]; then
  cat "$work/fetch.log" >&2
  echo "error: fetching nixpkgs $rev failed, or its hash didn't match the pin." >&2
  exit 1
fi
failed=0
for dir in "$work"/out/*/; do
  type=\$(basename "\$dir")
  if drv=\$(nix-instantiate --eval --read-write-mode --json -I "nixpkgs=\$src" \
              --argstr dir "\${dir%/}" --argstr nixpkgs "\$src" "$work/eval.nix" 2> "$work/\$type.log"); then
    echo "ok      \$type  \$(echo "\$drv" | tr -d '"')"
  else
    echo "FAILED  \$type"
    grep -v '^warning: ' "$work/\$type.log" | tail -25 | sed 's/^/        /'
    failed=1
  fi
done
exit \$failed
EOF
if nix_run "$work/eval.sh"; then
  echo "==> Every stub host evaluates against ${template:-the default template}'s nixpkgs (${rev:0:7})."
else
  echo "==> Some stub hosts don't evaluate against ${template:-the default template}'s nixpkgs (${rev:0:7}): see above." >&2
  exit 1
fi
