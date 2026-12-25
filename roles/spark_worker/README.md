# Spark worker

A NixOS VM running a [Spark](https://spark.apache.org/) worker: executors for the applications of the cluster its master ([spark_master](../spark_master/README.md)) runs, with their work folder, shuffle and spill on a data disk.

**Being built** ([docs/plans/SPARK.md](../../docs/plans/SPARK.md)). Network files can plan workers, and validation checks them, but the deploy refuses until story 1.3 is done.

```yaml
hosts:
  - name: spark-w1
    type: spark_worker
    vm_id: 141
    ip: 10.1.0.41
    data_disk:
      size_gb: 200            # /var/lib/spark: executors' files, shuffle, spill
      storage: local-lvm
    settings:
      cluster: spark          # its master
      cores: 8                # not set: all the VM's cores
      memory: 28g             # not set: the VM's memory less 1 GB
```

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `cluster` | required | The cluster's master, a spark_master host on this network. |
| `cores`, `memory` | all, all less 1 GB | What the worker offers its executors. |
| `port` | 7078 | The master's instructions come here. Opened to the cluster's own hosts only. |
| `ui_port` | 8081 | The worker's web UI. |
| `max_executors` | 4 | How many executors at once. Each takes one of the cluster's executor ports, from its master's `executor_port` (7079) on, so this many are opened, to the cluster's own hosts only. |

Executors take their ports from their application's driver, not from the worker, so the executors' first port and the shuffle service are the master's settings, for the whole cluster.

## Secrets

None of its own: it reads its master's `SPARK_AUTH_SECRET`.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration, with the data disk |
| `tasks/` | prepare, configure, verify, ports |
