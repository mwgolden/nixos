# Spark master

A NixOS VM running a [Spark](https://spark.apache.org/) standalone master: it hands out its workers' executors to the applications its drivers run. A cluster is named by its master. Workers ([spark_worker](../spark_worker/README.md)) and driver hosts ([spark_driver](../spark_driver/README.md)) attach to it with `settings.cluster`, and the master sets what the whole cluster runs.

**Being built** ([docs/plans/SPARK.md](../../docs/plans/SPARK.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)). Network files can plan Spark hosts, and validation checks them, but the deploy refuses until story 1.2 is done.

```yaml
hosts:
  - name: spark
    type: spark_master
    vm_id: 140
    ip: 10.1.0.40
    settings:
      # All optional; these are the defaults.
      manager: standalone      # the only one for now
      version: "4.0"           # or "3.5": the whole cluster runs it
      port: 7077               # workers and drivers, from the cluster only
      ui_port: 8080
      # driver: {max_apps: 4}  # run applications on the master too
```

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `manager` | `standalone` | Who hands out executors, for the whole cluster. YARN and Kubernetes come later. |
| `version` | `"4.0"` | The Spark version, from the template's nixpkgs, for the whole cluster. |
| `port` | 7077 | Workers and applications connect here. Opened to the cluster's own hosts only. |
| `ui_port` | 8080 | The master's web UI. |
| `driver` | none | Applications run on the master as on a [spark_driver](../spark_driver/README.md): `driver_port`, `block_manager_port`, `ui_port`, `max_apps`. |

Validation refuses a worker or driver that isn't on the master's network, zone or template release, and port ranges that overlap on one host. It warns about a cluster with no worker, and about several drivers when nothing shares out the cores (`spark.deploy.defaultCores` on the master, or `spark.cores.max` on each driver, as application settings).

## Secrets

`SPARK_AUTH_SECRET`, which every JVM of the cluster authenticates with, made by the master's first deploy ([env.example](env.example)). Its workers and drivers read it from the master's secrets.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration |
| `secrets.yaml`, `env.example` | The cluster's shared secret |
| `tasks/` | prepare, configure, verify, ports |
