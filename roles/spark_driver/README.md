# Spark driver

A NixOS VM to run Spark applications from: `pyspark` and `spark-submit`, pointed at the cluster its master ([spark_master](../spark_master/README.md)) runs, with port ranges for several applications at once. Spark Connect, for clients the project doesn't manage, comes in phase 2.

**Being built** ([docs/plans/SPARK.md](../../docs/plans/SPARK.md)). Classic drivers deploy; Spark Connect comes with phase 2.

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

## Running applications

As the `spark` user, or a member of the `spark` group:

```sh
sudo -u spark pyspark
sudo -u spark spark-submit job.py
```

`pyspark`, `spark-submit`, `spark-shell` and `spark-sql` are the cluster's Spark version, pointed at its master. Each application takes the next of the host's ports (driver, block manager, UI), up to `max_apps` at once; executors on the workers connect back to them, so they're open to the cluster's workers only (by source address). The UIs are open to the network while applications run. PySpark's Python is the template's `python3`, as on the workers.

A driver needs the cluster's secret in its own configuration, so the applications read `/run/spark-client/spark-defaults.conf`: the host's `spark-defaults.conf` with `spark.authenticate.secret` added, made at boot by `spark-client-conf.service`, readable by the `spark` group only.

The deploy runs a small job as the `spark` user (`spark.range(1000).count()`, one core, 512 MB) and checks it comes back and that the master lists it as completed. It waits up to 3 minutes for the master to list an alive worker (workers may be deploying alongside), and otherwise says so and skips the job. A master's `driver:` block doesn't wait: on its first deploy, before its workers, the job is skipped.

## Application settings

Keys of `spark-defaults.conf`, flat, in `app-settings/<network>/<host>.yaml` ([app-settings.yml](app-settings.yml)), for the applications run here and their executors: `spark.cores.max`, `spark.executor.memory`, `spark.executor.cores`, `spark.sql.*`. The same keys as on the master are refused. A bad value only shows when an application runs, which the deploy's job does.

```yaml
# app-settings/lab/batch.yaml
spark.cores.max: 4
spark.executor.memory: 2g
```

## Secrets

None of its own: its deploy reads its master's `SPARK_AUTH_SECRET`. Deploy the master first.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration |
| `app-settings.yml` | How it takes application settings |
| `tasks/` | prepare, configure, verify, ports |
