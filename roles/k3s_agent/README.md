# k3s agent

A NixOS VM running a [k3s](https://k3s.io/) Kubernetes agent, which runs pods for a cluster. `settings.cluster` names the cluster's first server, a [k3s_server](../k3s_server/README.md) host on the same network.

**Being built** ([docs/plans/completed/K3S.md](../../docs/plans/completed/K3S.md)). The Nix it shares with servers is in [k3s_common](../k3s_common/README.md).

```yaml
hosts:
  - name: k3s-a1
    type: k3s_agent
    vm_id: 131
    ip: 10.1.0.31
    data_disk:
      size_gb: 200          # /var/lib/rancher: containerd's images and local volumes
      storage: local-lvm
    settings:
      cluster: k3s-1        # the cluster's first server
```

An agent has no secrets of its own: it joins with its first server's `K3S_AGENT_TOKEN`, read from that server's secrets on the same network. Deploy the first server first; `deploy-network` does.

## What the deploy does

Besides the steps every host goes through, it:

1. Writes the agent token to `/etc/nixlab/k3s/agent-token`, root-only, before the switch.
2. Renders `k3s.nix` from [k3s_common](../k3s_common/README.md), and `source-firewall.nix`: the kubelet (10250) open to the cluster's servers, and flannel (UDP 8472) to its other nodes.
3. Switches, then waits up to 5 minutes for the node to join and be `Ready`, asking with the node's own credentials (`/var/lib/rancher/k3s/agent/kubelet.kubeconfig`).

## Application settings

Keys of k3s's agent `config.yaml` go in `app-settings/<network>/<host>.yaml`, as for [k3s_server](../k3s_server/README.md#application-settings). [app-settings.yml](app-settings.yml) lists the keys the role sets.

## Data disk

Its data disk is mounted at `/var/lib/rancher`, where it keeps its data. It can grow (raise `size_gb` and redeploy) but can't be removed: it goes only with the host. To mount it elsewhere, give it a `mount`; it is then bound onto `/var/lib/rancher` too, so the service doesn't change. A host can have more disks under `data_disks:`, each mounted where it says. See [Data disks](../../networks/README.md#data-disks).

## No swap

A k3s node can't have `swap:`: kubelet won't start with swap on (its `failSwapOn` is true), so validation refuses it ([Swap](../../networks/README.md#swap)). Give the node more `memory_mb` instead.

## Files

| File | What it is |
|---|---|
| [defaults/main.yml](defaults/main.yml) | Settings and their defaults |
| [app-settings.yml](app-settings.yml) | How it takes application settings |
| [files/configuration.nix](files/configuration.nix) | The VM's NixOS configuration |
| [tasks/](tasks/) | prepare, configure, verify and ports |
