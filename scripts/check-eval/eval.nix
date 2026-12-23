# scripts/check-eval.sh: one stub host's system, evaluated as far as its
# derivation, from the files playbooks/check-eval.yaml rendered into dir
# and the template's nixpkgs (already fetched and checked against its pin).
# The same entry point nixos-rebuild uses: <nixpkgs/nixos> with
# configuration.nix.
{ dir, nixpkgs }:
let
  system = import (nixpkgs + "/nixos") { configuration = /. + "${dir}/configuration.nix"; };
in
system.config.system.build.toplevel.drvPath
