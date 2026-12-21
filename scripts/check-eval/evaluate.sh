#!/usr/bin/env bash
# The second half of scripts/check-eval.sh, run where Nix is (this machine
# or the nixos-lab:nix image):
#
#   evaluate.sh <folder of rendered hosts> <rev> <narHash> <eval.nix> [<catalogue>...]
#
# Fetches nixpkgs at rev, checked against narHash as a deploy does, then
# evaluates each host folder's system derivation with it. Exits 1 if the
# fetch or any host fails. Each catalogue of application settings given
# (the template's release's) is compared with its package's version in
# this nixpkgs: a warning, not a failure, since a stale one only misses
# keys added since.
set -u
out=$1 rev=$2 narhash=$3 evalnix=$4
shift 4
export NIX_CONFIG="experimental-features = nix-command"

src=$(nix-instantiate --eval --read-write-mode --json --expr \
  "builtins.fetchTarball { url = \"https://github.com/NixOS/nixpkgs/archive/$rev.tar.gz\"; sha256 = \"$narhash\"; }" \
  2> "$out.fetch.log" | tr -d '"')
if [ -z "$src" ]; then
  cat "$out.fetch.log" >&2
  echo "error: fetching nixpkgs $rev failed, or its hash didn't match the pin." >&2
  exit 1
fi

failed=0
for dir in "$out"/*/; do
  dir=${dir%/}
  type=$(basename "$dir")
  if drv=$(nix-instantiate --eval --read-write-mode --json -I "nixpkgs=$src" \
             --argstr dir "$dir" --argstr nixpkgs "$src" "$evalnix" 2> "$out.$type.log"); then
    echo "ok      $type  $(echo "$drv" | tr -d '"')"
    # What NixOS warns about, such as renamed options: next release's errors.
    # A warning's own lines follow it, indented.
    awk '/^(evaluation warning|trace: warning):/ { on = 1; print; next }
         on && /^[ \t]/ { print; next } { on = 0 }' "$out.$type.log" | sed 's/^/        /'
  else
    echo "FAILED  $type"
    grep -v '^warning: ' "$out.$type.log" | tail -25 | sed 's/^/        /'
    failed=1
  fi
done

for keys in "$@"; do
  read -r package made < <(sed -n 's/^ "\(package\|version\)": "\(.*\)",*$/\2/p' "$keys" | paste -sd ' ')
  pinned=$(nix-instantiate --eval --json --expr "(import $src { system = \"x86_64-linux\"; }).$package.version" \
             2>/dev/null | tr -d '"')
  if [ "$pinned" != "$made" ]; then
    echo "warning: $(basename "$(dirname "$keys")")'s $(basename "$keys") is for $package $made, but this nixpkgs has ${pinned:-no $package}. Run scripts/app-settings-keys --template <this template> $(basename "$(dirname "$keys")")."
  fi
done
exit $failed
