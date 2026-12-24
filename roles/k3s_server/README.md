# k3s server

A NixOS VM running a [k3s](https://k3s.io/) Kubernetes server: the cluster's control plane, and its pods too unless `workloads` is false. A cluster is named by its first server. Agents ([k3s_agent](../k3s_agent/README.md)) attach to it with `settings.cluster`, and, from phase 2, more servers join it with `settings.join`.

**Being built** ([docs/plans/K3S.md](../../docs/plans/K3S.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)). Network files can plan k3s hosts, and validation checks them, but the deploy refuses until story 1.2 is done.

```yaml
hosts:
  - name: k3s-1
    type: k3s_server
    vm_id: 130
    ip: 10.1.0.30
    data_disk:
      size_gb: 100          # /var/lib/rancher: containerd's images, the datastore, volumes
      storage: local-lvm
    settings:
      # All optional; these are the defaults.
      api_port: 6443
      cluster_cidr: 10.42.0.0/16   # pods, for the whole cluster
      service_cidr: 10.43.0.0/16   # services, for the whole cluster
      workloads: true              # false: control plane only
```

## Rules

Validation stops before anything changes if:

- `cluster_cidr` or `service_cidr` isn't a subnet, overlaps the other, or overlaps any network's LAN, DMZ, VPN or transit range;
- every server of a cluster has `workloads: false` and the cluster has no agents;
- an agent names something other than a first k3s server on its own network, or is in another zone or on another template release than it.

It warns when the API port is forwarded with `expose:` but no `from:`, and when a node has less than 2048 MB of memory.

## Secrets

The first server's deploy makes `K3S_TOKEN` (servers join with it) and `K3S_AGENT_TOKEN` (agents join with it). See [env.example](env.example).

## Files

| File | What it is |
|---|---|
| [defaults/main.yml](defaults/main.yml) | Settings and their defaults |
| [files/configuration.nix](files/configuration.nix) | The VM's NixOS configuration |
| [secrets.yaml](secrets.yaml), [env.example](env.example) | The join tokens |
| [tasks/](tasks/) | prepare, configure, verify and ports |
