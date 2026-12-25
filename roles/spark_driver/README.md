# Spark driver

A NixOS VM to run Spark applications from: `pyspark` and `spark-submit`, pointed at the cluster its master ([spark_master](../spark_master/README.md)) runs, with port ranges for several applications at once. Spark Connect, for clients the project doesn't manage, comes in phase 2.

**Being built** ([docs/plans/SPARK.md](../../docs/plans/SPARK.md)). Network files can plan driver hosts, and validation checks them, but the deploy refuses until story 1.4 is done.

```yaml
hosts:
  - name: batch
    type: spark_driver
    vm_id: 142
    ip: 10.1.0.42
    settings:
      cluster: spark          # its master
      max_apps: 8             # applications at once
```

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `cluster` | required | The cluster's master, a spark_master host on this network. |
| `driver_port`, `block_manager_port` | 7100, 7200 | Each application at once takes one port of each, from these on. Opened to the cluster's workers only. |
| `ui_port` | 4040 | Each application's web UI, one port each from here. |
| `max_apps` | 4 | How many applications at once, so how many ports of each range. |

With more than one driver in a cluster, set `spark.cores.max` in each driver's application settings (or `spark.deploy.defaultCores` in the master's), or the first application takes every core.

## Secrets

None of its own: it reads its master's `SPARK_AUTH_SECRET`.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration |
| `tasks/` | prepare, configure, verify, ports |
