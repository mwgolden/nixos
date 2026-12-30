# An image for the k3s cluster

A small example of building a container image with Nix from the same nixpkgs revision as the cluster's nodes, and pushing it to the gitea registry the cluster pulls from ([docs/plans/completed/K3S.md](../../plans/completed/K3S.md), story 4.2; the k3s_server README's "A registry").

- [flake.nix](flake.nix): the image, with `pkgs.dockerTools.buildLayeredImage`. Its `nixpkgs` input is the revision `site/templates.yaml` pins for the template the nodes use; change it with the pin.
- [.gitea/workflows/image.yaml](.gitea/workflows/image.yaml): on a push to `main`, a `gitea_runner` builds it in a Nix container (a label such as `nix:docker://nixpkgs/nix-flakes:latest`, with `docker: true`; not `nixos/nix`, which lacks the `/bin/sleep` the runner starts jobs with) and pushes it with `skopeo`, as `<registry>/<owner>/hello:<commit>`.

To use it, copy this folder into a repository on the gitea, add the three Actions secrets the workflow names, and push. Then run it in the cluster:

```bash
kubectl create deployment hello --image=git.lab.home.arpa/<owner>/hello:<commit> --port=8080
```

For the Spark plan's images (phase 5), the same flake builds an image from the pin's `pkgs.spark`, so its Spark and Python are the cluster's.
