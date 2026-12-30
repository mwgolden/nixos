# k3s common

The Nix the k3s roles share ([k3s_server](../k3s_server/README.md) and [k3s_agent](../k3s_agent/README.md)). It isn't a host type. Each of those roles renders [templates/k3s.nix.j2](templates/k3s.nix.j2) to `/etc/nixos/k3s.nix` itself (docs/plans/NEW-ROLES-DEVELOPMENT.md, F3). `scripts/check-eval.sh` renders it for both types too.

The template takes:

| Variable | What it is |
|---|---|
| `k3s` | The node's configuration from the `k3s_node` filter ([plugins/filter/k3s.py](../../plugins/filter/k3s.py)): its role, its first server's URL, the cluster's API port and pod and service ranges, whether it runs pods, its certificate's names, and the firewall rules that let only the cluster's nodes in |
| `k3s_token_file` | Where the role wrote the server token, root-only |
| `k3s_agent_token_file` | Where the role wrote the agent token, root-only |

It turns on `services.k3s` with a `config.yaml` built from those and the host's application settings (`nixlab.k3s.settings`), keeps containerd and the datastore on the data disk, loads the kernel modules Kubernetes needs, and trusts the pod network's interfaces (`cni0`, `flannel.1`) in the firewall. Traefik and Klipper's service load balancer are off: Traefik comes with docs/plans/completed/K3S.md phase 3, on fixed NodePorts.

[tasks/before-destroy.yml](tasks/before-destroy.yml) is both roles' step before `destroy-host` deletes a node's VM: it drains the node and deletes it from Kubernetes, with kubectl on the cluster's first server. For a server, k3s removes its etcd member as the node is deleted. The first server itself is only destroyed with `-e force=true`, and then the cluster goes with it.
