#!/usr/bin/env bash
# Evaluates flake.nix without building anything: today that's the
# installer's NixOS configuration. Started from the web UI's Tests tab;
# works the same from a terminal.
#
# The installer reads its SSH key from NIXOS_INSTALLER_AUTHORIZED_KEY, which
# needs --impure. Like bootstrap.sh, it's taken from the file named by
# NIXOS_INSTALLER_PUBLIC_KEY (proxmox/.env) when it isn't set.
set -euo pipefail
cd "$(dirname "$0")/.."
if ! command -v nix >/dev/null; then
  echo "error: Nix isn't installed where this runs, so the flake can't be checked here." >&2
  exit 1
fi
if [ -z "${NIXOS_INSTALLER_AUTHORIZED_KEY:-}" ]; then
  if [ -n "${NIXOS_INSTALLER_PUBLIC_KEY:-}" ] && [ -r "${NIXOS_INSTALLER_PUBLIC_KEY/#\~/$HOME}" ]; then
    NIXOS_INSTALLER_AUTHORIZED_KEY="$(cat "${NIXOS_INSTALLER_PUBLIC_KEY/#\~/$HOME}")"
    export NIXOS_INSTALLER_AUTHORIZED_KEY
  else
    echo "error: set NIXOS_INSTALLER_PUBLIC_KEY in proxmox/.env to the installer's public key file." >&2
    exit 1
  fi
fi
# The repository's virtualenv, or the UI machine's (../venv, beside the
# code), whose service has no python3 on its PATH.
settings_python=python3
for candidate in .venv/bin/python ../venv/bin/python; do
  if [ -x "$candidate" ]; then settings_python=$candidate; break; fi
done
# The installer's address, from the site's settings, as bootstrap.sh sets it.
if [ -z "${NIXOS_INSTALLER_ADDRESS:-}" ]; then
  eval "$("$settings_python" plugins/filter/nixlab_settings.py installer-env)"
fi
# Each catalogue of an application's settings (roles/<type>/app-settings-keys.json,
# docs/plans/completed/APP-SETTINGS.md decision 11) records the version it was made
# from. Say when the pinned one differs. Not an error: a stale catalogue
# only warns about keys added since.
for keys in roles/*/app-settings-keys.json; do
  [ -e "$keys" ] || continue
  read -r package made < <("$settings_python" -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["package"], d["version"])' "$keys")
  pinned=$(nix --extra-experimental-features "nix-command flakes" eval --raw --impure --expr \
    "(builtins.getFlake \"path:$PWD\").inputs.nixpkgs.legacyPackages.x86_64-linux.$package.version" 2>/dev/null || echo "?")
  if [ "$pinned" != "$made" ]; then
    type=$(basename "$(dirname "$keys")")
    echo "warning: $keys is for $package $made, but flake.lock pins $pinned. Run scripts/app-settings-keys $type." >&2
  fi
done
exec nix --extra-experimental-features "nix-command flakes" flake check --no-build --impure "$@"
