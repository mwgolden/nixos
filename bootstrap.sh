#!/usr/bin/env bash
# Build a NixOS template's installer ISO from its nixpkgs pin, upload it to
# Proxmox and turn the template's VM (110 for nixos-2605) into a NixOS
# template. The template comes from site/templates.yaml: --template, else
# its default (docs/plans/NIXOS-TEMPLATES.md, 3.2).
#
# On a workstation the ISO is built in the project's Docker image (its nix
# stage). With NIXLAB_NATIVE_NIX=1, as on the UI machine, which is NixOS, it
# is built with the machine's own Nix instead.
#
# Usage: ./bootstrap.sh [--template <name>] [--force] [--check | --iso-only] [-- <extra ansible-playbook args>]
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: ./bootstrap.sh [--template <name>] [--force] [--check | --iso-only] [-- <extra ansible-playbook args>]

  --template   The template to build, from site/templates.yaml (default: its
               default). Its ISO is built from its nixpkgs pin.
  --force      Destroy the template's VM first if it already exists.
  --check      Only check the prerequisites, then stop.
  --iso-only   Only build the ISO; print its path on the last line.
  --           Pass the remaining arguments to ansible-playbook (e.g. -- -vv).

Settings are read from the environment, or from proxmox/.env if present.
EOF
}

die() { echo "error: $*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }

force=false
mode=all
template=""
ansible_args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --force) force=true ;;
    --template) [ $# -ge 2 ] || { usage >&2; exit 2; }; template="$2"; shift ;;
    --check) mode=check ;;
    --iso-only) mode=iso ;;
    -h|--help) usage; exit 0 ;;
    --) shift; ansible_args=("$@"); break ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done

repo_root="$(cd "$(dirname "$0")" && pwd)"
cd "$repo_root"

native_nix=false
[ "${NIXLAB_NATIVE_NIX:-}" = 1 ] && native_nix=true

if [ -f proxmox/.env ]; then
  # shellcheck disable=SC1091
  source proxmox/.env
fi

# Prefer the project's Ansible install when there is one.
if [ -x .venv/bin/ansible-playbook ]; then
  PATH="$repo_root/.venv/bin:$PATH"
fi

# Each check prints "ok: ..." or "missing: ...", and all of them run, so
# --check lists every problem at once.
problems=0
ok() { echo "ok: $*"; }
missing() { echo "missing: $*"; problems=$((problems + 1)); }

step "Checking prerequisites"
if $native_nix; then
  command -v nix >/dev/null && ok "nix" || missing "nix (NIXLAB_NATIVE_NIX=1 builds with this machine's own)"
else
  if command -v docker >/dev/null; then
    ok "docker"
    docker info >/dev/null 2>&1 && ok "the Docker daemon" || missing "the Docker daemon (cannot reach it)"
  else
    missing "docker"
  fi
fi

if [ "$mode" != iso ]; then
  for cmd in ansible-playbook ansible-galaxy; do
    command -v "$cmd" >/dev/null && ok "$cmd" || missing "$cmd"
  done
fi

required_vars=(NIXOS_INSTALLER_PUBLIC_KEY)
[ "$mode" != iso ] && required_vars=(PROXMOX_TOKEN_SECRET NIXOS_INSTALLER_KEY NIXOS_INSTALLER_PUBLIC_KEY
                                     NIXOS_DEPLOYMENT_PUBLIC_KEY NIXOS_DEPLOYMENT_PRIVATE_KEY)
for var in "${required_vars[@]}"; do
  if [ -z "${!var:-}" ]; then
    missing "$var is not set (see README)"
  elif [ "$var" != PROXMOX_TOKEN_SECRET ] && [ ! -r "${!var}" ]; then
    missing "$var points to a missing file: ${!var}"
  else
    ok "$var"
  fi
done

if [ "$mode" != iso ] && command -v ansible-playbook >/dev/null; then
  # Python libraries the Proxmox modules need. requests_toolbelt is only
  # used for uploads over 256 MB, which includes the ISO.
  ansible_python="$(head -n 1 "$(command -v ansible-playbook)" | sed 's/^#!//')"
  for module in proxmoxer requests requests_toolbelt; do
    $ansible_python -I -c "import $module" 2>/dev/null \
      && ok "Python library $module" \
      || missing "Python library $module for Ansible ($ansible_python)"
  done
  for collection in community.proxmox community.general ansible.posix; do
    ansible-galaxy collection list "$collection" 2>/dev/null | grep -q "^$collection " \
      && ok "Ansible collection $collection" \
      || missing "Ansible collection $collection"
  done
fi

[ "$problems" -eq 0 ] || die "$problems prerequisite(s) missing"
[ "$mode" = check ] && { echo "All prerequisites are present."; exit 0; }

installer_key="$(cat "$NIXOS_INSTALLER_PUBLIC_KEY")"
# The installer's address on the home LAN, from the site's settings
# (template_build in site/proxmox.yaml).
settings_python=python3
[ -x .venv/bin/python ] && settings_python=.venv/bin/python
installer_env="$("$settings_python" plugins/filter/nixlab_settings.py installer-env)" \
  || die "the settings have problems (above)"
eval "$installer_env"
# The template: its name, VM ID and nixpkgs pin (docs/plans/NIXOS-TEMPLATES.md, 3.2).
template_env="$("$settings_python" plugins/filter/nixos_templates.py template-env ${template:+"$template"})" \
  || die "no such template (above)"
eval "$template_env"
echo "Template: $NIXLAB_TEMPLATE_NAME (NixOS $NIXLAB_TEMPLATE_RELEASE, VM $NIXLAB_TEMPLATE_VM_ID, nixpkgs ${NIXLAB_TEMPLATE_REV:0:7})"
# Recorded in the ISO's .json file (scripts/build-iso).
NIXLAB_CODE_COMMIT="$(git -C "$repo_root" rev-parse HEAD 2>/dev/null || echo unknown)"
export NIXLAB_CODE_COMMIT
if $native_nix; then
  step "Building the installer ISO"
  iso_name="$(NIXOS_INSTALLER_AUTHORIZED_KEY="$installer_key" scripts/build-iso | tail -n 1)"
else
  step "Building the Nix container image"
  # Only the nix stage: building the ISO needs nothing else.
  docker build --target nix \
    --build-arg UID="$(id -u)" \
    --build-arg GID="$(id -g)" \
    -t nixos-lab:nix .

  # Keep the Nix store in a volume so later builds reuse it. /nix also
  # holds the Nix install, so the volume is tied to the nix stage's image
  # ID.
  image_id="$(docker image inspect -f '{{.Id}}' nixos-lab:nix | cut -d: -f2 | cut -c1-12)"
  nix_volume="nixos-lab-nix-$image_id"

  step "Building the installer ISO"
  iso_name="$(
    docker run --rm \
      -v "$repo_root:/workspace" \
      -v "$nix_volume:/nix" \
      -e NIXOS_INSTALLER_AUTHORIZED_KEY="$installer_key" \
      -e NIXOS_INSTALLER_ADDRESS -e NIXOS_INSTALLER_PREFIX_LENGTH \
      -e NIXOS_INSTALLER_GATEWAY -e NIXOS_INSTALLER_NAMESERVER \
      -e NIXLAB_TEMPLATE_REV -e NIXLAB_TEMPLATE_NARHASH \
      -e NIXLAB_TEMPLATE_NAME -e NIXLAB_TEMPLATE_RELEASE -e NIXLAB_CODE_COMMIT -e NIXLAB_UI_RUN \
      nixos-lab:nix \
      scripts/build-iso | tail -n 1
  )"
fi
echo "Installer ISO: build/$iso_name"
if [ "$mode" = iso ]; then
  echo "$repo_root/build/$iso_name"
  exit 0
fi

step "Uploading the ISO and building the Proxmox template"
ansible-playbook proxmox/bootstrap.yaml \
  -e "{\"installer_iso\": \"$repo_root/build/$iso_name\", \"force_recreate\": $force, \"template\": \"$NIXLAB_TEMPLATE_NAME\"}" \
  "${ansible_args[@]}"

step "Done: VM $NIXLAB_TEMPLATE_VM_ID is now the NixOS template $NIXLAB_TEMPLATE_NAME"
