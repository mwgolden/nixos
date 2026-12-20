#!/usr/bin/env bash
# Open an interactive shell in the Nix build container.
# To build the installer ISO from inside it:
#   nix build --impure .#nixosConfigurations.installer.config.system.build.isoImage
# (needs NIXOS_INSTALLER_AUTHORIZED_KEY and the installer's address set, which
# this script does; bootstrap.sh does all of this for you)
set -euo pipefail

cd "$(dirname "$0")"

# The installer's address, from the site's settings, as bootstrap.sh sets it.
if [ -z "${NIXOS_INSTALLER_ADDRESS:-}" ]; then
  settings_python=python3
  [ -x .venv/bin/python ] && settings_python=.venv/bin/python
  eval "$("$settings_python" plugins/filter/nixlab_settings.py installer-env)"
fi

if [ -z "${NIXOS_INSTALLER_AUTHORIZED_KEY:-}" ] && [ -n "${NIXOS_INSTALLER_PUBLIC_KEY:-}" ]; then
  NIXOS_INSTALLER_AUTHORIZED_KEY="$(cat "$NIXOS_INSTALLER_PUBLIC_KEY")"
fi

docker build --target nix \
  --build-arg UID="$(id -u)" \
  --build-arg GID="$(id -g)" \
  -t nixos-lab:nix .

docker run --rm -it \
  -v "$(pwd):/workspace" \
  -e NIXOS_INSTALLER_AUTHORIZED_KEY="${NIXOS_INSTALLER_AUTHORIZED_KEY:-}" \
  -e NIXOS_INSTALLER_ADDRESS -e NIXOS_INSTALLER_PREFIX_LENGTH \
  -e NIXOS_INSTALLER_GATEWAY -e NIXOS_INSTALLER_NAMESERVER \
  nixos-lab:nix
