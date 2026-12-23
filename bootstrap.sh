#!/usr/bin/env bash
# Build a NixOS template's installer ISO from its nixpkgs pin, upload it to
# Proxmox and turn the template's VM (110 for nixos-2605) into a NixOS
# template. The template comes from site/templates.yaml: --template, else
# its default (docs/plans/completed/NIXOS-TEMPLATES.md, 3.2).
#
# On a workstation the ISO is built in the project's Docker image (its nix
# stage). With NIXLAB_NATIVE_NIX=1, as on the UI machine, which is NixOS, it
# is built with the machine's own Nix instead.
#
# Usage: ./bootstrap.sh [--template <name>] [--force | --rebuild]
#                       [--check | --iso-only | --upload-only <iso> | --from-iso <iso> [--allow-unknown] | --clean]
#                       [-- <extra ansible-playbook args>]
#
# The stages (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11, "Building the ISO") can
# run one at a time: --iso-only builds the ISO (holding .locks/iso.lock
# alone), --upload-only uploads one (sharing it), --from-iso builds the
# template from one already built for its pin. After every ISO build, and
# with --clean, ISOs no longer needed are removed and the Nix store's
# garbage is collected (proxmox/clean-isos.yaml).
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: ./bootstrap.sh [--template <name>] [--force | --rebuild]
                      [--check | --iso-only | --upload-only <iso> | --from-iso <iso> [--allow-unknown] | --clean]
                      [-- <extra ansible-playbook args>]

  --template     The template to build, from site/templates.yaml (default: its
                 default). Its ISO is built from its nixpkgs pin.
  --force        Destroy the template's VM first if it already exists (for a
                 template no host was made from).
  --rebuild      Rebuild a template that may be in use: build and check into the
                 build scratch ID, then replace the template's VM with it.
  --check        Only check the prerequisites, then stop.
  --iso-only     Only build the ISO; print its path on the last line.
  --upload-only  Only upload this ISO (such as build/<iso>) to Proxmox.
  --from-iso     Build the template from this ISO instead of building one. Its
                 build/<iso>.json must record the template's pin.
  --allow-unknown  With --from-iso: accept an ISO without a record.
  --clean        Remove ISOs no longer needed (build/ and Proxmox) and collect
                 the Nix store's garbage. Also runs after every ISO build.
  --           Pass the remaining arguments to ansible-playbook (e.g. -- -vv).

Settings are read from the environment, or from proxmox/.env if present.
EOF
}

die() { echo "error: $*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }

force=false
rebuild=false
mode=all
template=""
iso_arg=""
allow_unknown=false
ansible_args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --force) force=true ;;
    --rebuild) rebuild=true ;;
    --template) [ $# -ge 2 ] || { usage >&2; exit 2; }; template="$2"; shift ;;
    --check) mode=check ;;
    --iso-only) mode=iso ;;
    --upload-only) [ $# -ge 2 ] || { usage >&2; exit 2; }; mode=upload; iso_arg="$2"; shift ;;
    --from-iso) [ $# -ge 2 ] || { usage >&2; exit 2; }; mode=from-iso; iso_arg="$2"; shift ;;
    --allow-unknown) allow_unknown=true ;;
    --clean) mode=clean ;;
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

# Prefer the project's Ansible install when there is one: .venv here, or
# ../venv on the UI machine (beside the code), whose service has no python3
# or ansible-playbook on its PATH.
for venv in "$repo_root/.venv" "$repo_root/../venv"; do
  if [ -x "$venv/bin/ansible-playbook" ]; then
    PATH="$(cd "$venv/bin" && pwd):$PATH"
    break
  fi
done

# Each check prints "ok: ..." or "missing: ...", and all of them run, so
# --check lists every problem at once.
problems=0
ok() { echo "ok: $*"; }
missing() { echo "missing: $*"; problems=$((problems + 1)); }

step "Checking prerequisites"
# Only the stages that build an ISO need Nix (or Docker for it).
builds=false
case "$mode" in all|iso|check) builds=true ;; esac
if ! $builds; then
  :
elif $native_nix; then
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
case "$mode" in upload|clean) required_vars=(PROXMOX_TOKEN_SECRET) ;; esac
case "$mode" in all|check|from-iso) required_vars=(PROXMOX_TOKEN_SECRET NIXOS_INSTALLER_KEY NIXOS_INSTALLER_PUBLIC_KEY
                                          NIXOS_DEPLOYMENT_PUBLIC_KEY NIXOS_DEPLOYMENT_PRIVATE_KEY) ;; esac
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

# Keeps, per template, the newest ISO for its pin and the one its VM was
# built from; removes every other nixos-installer-*.iso here and in Proxmox,
# then collects the Nix store's garbage older than 14 days.
clean_up() {
  step "Cleaning up ISOs"
  ansible-playbook proxmox/clean-isos.yaml "${ansible_args[@]}"
  step "Collecting the Nix store's garbage"
  if $native_nix; then
    nix-collect-garbage --delete-older-than 14d
  elif docker image inspect nixos-lab:nix >/dev/null 2>&1; then
    image_id="$(docker image inspect -f '{{.Id}}' nixos-lab:nix | cut -d: -f2 | cut -c1-12)"
    docker run --rm -v "nixos-lab-nix-$image_id:/nix" nixos-lab:nix nix-collect-garbage --delete-older-than 14d
  else
    echo "No build image yet: nothing to collect."
  fi
}

if [ "$mode" = clean ]; then
  clean_up
  exit 0
fi

if [ "$mode" = upload ]; then
  [ -f "$iso_arg" ] || die "no ISO at $iso_arg"
  step "Uploading $(basename "$iso_arg")"
  ansible-playbook proxmox/upload.yaml -e "{\"installer_iso\": \"$(cd "$(dirname "$iso_arg")" && pwd)/$(basename "$iso_arg")\"}" \
    "${ansible_args[@]}"
  step "Done: $(basename "$iso_arg") is in Proxmox's ISO storage"
  exit 0
fi

installer_key="$(cat "$NIXOS_INSTALLER_PUBLIC_KEY")"
# The installer's address on the home LAN, from the site's settings
# (template_build in site/proxmox.yaml).
settings_python=python3
[ -x .venv/bin/python ] && settings_python=.venv/bin/python
installer_env="$("$settings_python" plugins/filter/nixlab_settings.py installer-env)" \
  || die "the settings have problems (above)"
eval "$installer_env"
# The template: its name, VM ID and nixpkgs pin (docs/plans/completed/NIXOS-TEMPLATES.md, 3.2).
template_env="$("$settings_python" plugins/filter/nixos_templates.py template-env ${template:+"$template"})" \
  || die "no such template (above)"
eval "$template_env"
echo "Template: $NIXLAB_TEMPLATE_NAME (NixOS $NIXLAB_TEMPLATE_RELEASE, VM $NIXLAB_TEMPLATE_VM_ID, nixpkgs ${NIXLAB_TEMPLATE_REV:0:7})"
# A rebuild builds into the scratch ID, where a leftover build is replaced.
build_playbook=proxmox/bootstrap.yaml
if $rebuild; then
  $force && die "--force and --rebuild don't go together: --rebuild never destroys the template first"
  build_playbook=proxmox/rebuild.yaml
  force=true
fi
if [ "$mode" = from-iso ]; then
  # Only an ISO built from this template's pin (its .json says so).
  "$settings_python" scripts/iso_tool.py from-iso "$iso_arg" $($allow_unknown && echo --allow-unknown) \
    || die "can't build $NIXLAB_TEMPLATE_NAME from $iso_arg (above)"
  iso_dir="$(cd "$(dirname "$iso_arg")" && pwd)"
  step "Uploading the ISO and building the Proxmox template from $(basename "$iso_arg")"
  ansible-playbook "$build_playbook" \
    -e "{\"installer_iso\": \"$iso_dir/$(basename "$iso_arg")\", \"force_recreate\": $force, \"template\": \"$NIXLAB_TEMPLATE_NAME\"}" \
    "${ansible_args[@]}"
  step "Done: VM $NIXLAB_TEMPLATE_VM_ID is now the NixOS template $NIXLAB_TEMPLATE_NAME"
  exit 0
fi
# Recorded in the ISO's .json file (scripts/build-iso).
NIXLAB_CODE_COMMIT="$(git -C "$repo_root" rev-parse HEAD 2>/dev/null || echo unknown)"
export NIXLAB_CODE_COMMIT
# Room for the build: build/ and the Nix store (Docker's data directory,
# where its volume lives, when building in the container).
if $native_nix; then
  nix_store_dir=/nix
  [ -d "$nix_store_dir" ] || nix_store_dir=/
else
  nix_store_dir="$(docker info -f '{{.DockerRootDir}}' 2>/dev/null || echo /)"
  [ -d "$nix_store_dir" ] || nix_store_dir=/
fi
"$settings_python" scripts/iso_tool.py space build "$nix_store_dir" || die "not enough free space to build the ISO (above)"

# Building holds the iso lock alone (plugins/callback/nixlab_lock.py takes the
# same flock for Ansible runs): no clean-up or second build meanwhile.
mkdir -p .locks
exec 9>.locks/iso.lock
flock -n 9 || die "An ISO is being built, uploaded or used for a template build (.locks/iso.lock is held). Wait for it to finish."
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
# The template build below shares the lock instead.
exec 9>&-
# A build without Proxmox access (--iso-only on its own) cleans build/ next time.
if [ "$mode" = all ] || { [ -n "${PROXMOX_TOKEN_SECRET:-}" ] && command -v ansible-playbook >/dev/null; }; then
  clean_up
else
  echo "Skipping the clean-up: it needs Ansible and PROXMOX_TOKEN_SECRET. Run ./bootstrap.sh --clean later."
fi
if [ "$mode" = iso ]; then
  echo "$repo_root/build/$iso_name"
  exit 0
fi

step "Uploading the ISO and building the Proxmox template"
ansible-playbook "$build_playbook" \
  -e "{\"installer_iso\": \"$repo_root/build/$iso_name\", \"force_recreate\": $force, \"template\": \"$NIXLAB_TEMPLATE_NAME\"}" \
  "${ansible_args[@]}"

step "Done: VM $NIXLAB_TEMPLATE_VM_ID is now the NixOS template $NIXLAB_TEMPLATE_NAME"
