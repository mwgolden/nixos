# An image for the k3s cluster, built with nixpkgs' dockerTools from the same
# nixpkgs revision as the cluster's nodes (docs/plans/completed/K3S.md, story 4.2):
# the template's pin in site/templates.yaml (nixos-2605 here). Built and
# pushed to the gitea registry by .gitea/workflows/image.yaml.
#
#   nix build .#image        # result: a docker-archive tarball
{
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49";

  outputs = { self, nixpkgs }:
    let
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
    in
    {
      packages.x86_64-linux.image = pkgs.dockerTools.buildLayeredImage {
        name = "hello";
        tag = "latest";
        # What the container runs: here a static page served by darkhttpd.
        contents = [ pkgs.darkhttpd (pkgs.writeTextDir "srv/index.html" "<h1>built from the pin</h1>\n") ];
        config = {
          Cmd = [ "darkhttpd" "/srv" "--port" "8080" ];
          ExposedPorts."8080/tcp" = { };
        };
      };
    };
}
