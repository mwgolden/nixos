# k3s agent

A NixOS VM running a [k3s](https://k3s.io/) Kubernetes agent, which runs pods for a cluster. `settings.cluster` names the cluster's first server, a [k3s_server](../k3s_server/README.md) host on the same network.

**Being built** ([docs/plans/K3S.md](../../docs/plans/K3S.md)). Network files can plan k3s hosts, and validation checks them, but the deploy refuses until story 1.3 is done.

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

An agent has no secrets of its own: it joins with its first server's `K3S_AGENT_TOKEN`.

## Files

| File | What it is |
|---|---|
| [defaults/main.yml](defaults/main.yml) | Settings and their defaults |
| [files/configuration.nix](files/configuration.nix) | The VM's NixOS configuration |
| [tasks/](tasks/) | prepare, configure, verify and ports |
