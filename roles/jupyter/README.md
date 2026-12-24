# Jupyter

A NixOS VM running [JupyterHub](https://jupyterhub.readthedocs.io/) with JupyterLab: notebooks for several users, each with their own server and home directory, and kernels declared in the network file and built from the pin.

**Being built** ([docs/plans/JUPYTER.md](../../docs/plans/JUPYTER.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)). Network files can plan jupyter hosts, and validation checks them, but the deploy refuses until story 1.2 is done.

```yaml
hosts:
  - name: jupyter
    type: jupyter
    vm_id: 140
    ip: 10.1.0.40
    data_disk:
      size_gb: 50           # users' home directories
      storage: local-lvm
    settings:
      # All optional; these are the defaults.
      port: 8000
      admins: []
      kernels:
        - name: python
          display_name: Python 3
          packages: [numpy, pandas, matplotlib, requests]
    proxy:
      - {name: notebooks, port: 8000}   # the only way in
```

## Rules

Validation stops before anything changes if a kernel's name isn't valid or is used twice, a kernel has no `packages` list, a package isn't a python3Packages-style name, or the hub's port has an `expose:` entry (it's plain HTTP, carrying passwords: reach it from outside through an external `proxy:` route). It warns when the host has no `proxy:` route, since nothing else can reach it, and when a kernel lists `pyspark`.

## Secrets

The first deploy makes the local login, `JUPYTER_USER` (`admin` by default, a hub admin) and `JUPYTER_PASSWORD`. See [env.example](env.example).

## Files

| File | What it is |
|---|---|
| [defaults/main.yml](defaults/main.yml) | Settings and their defaults |
| [files/configuration.nix](files/configuration.nix) | The VM's NixOS configuration |
| [secrets.yaml](secrets.yaml), [env.example](env.example) | The local login |
| [tasks/](tasks/) | prepare, configure, verify and ports |
