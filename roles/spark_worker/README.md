# Spark worker

A NixOS VM running a [Spark](https://spark.apache.org/) worker: executors for the applications of the cluster its master ([spark_master](../spark_master/README.md)) runs, with their work folder, shuffle and spill on a data disk.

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

## What runs

`services.spark.worker`, pointed at its master, with the cluster's Spark package and a `spark-defaults.conf` from [roles/spark_common](../spark_common/README.md). Its work folder, `/var/lib/spark` (executors' files, `spark.local.dir`'s shuffle and spill), is on the data disk; the worker won't start without it. With the master's `shuffle_service` enabled, the worker runs Spark's shuffle service too. Executors find PySpark's Python, the template's `python3`, on the worker's path.

The deploy waits for the master to list the worker as `ALIVE` (from the master's UI, open to the network), and rolls back application settings that stop the worker's UI answering. Its port, executors' ports and shuffle port are open only to the cluster's hosts (by source address); its UI is open to the network.

## Application settings

Keys of `spark-defaults.conf`, flat, in `app-settings/<network>/<host>.yaml` ([app-settings.yml](app-settings.yml)). The worker daemon reads `spark.worker.*`, such as `spark.worker.cleanup.enabled`; executors take their settings from their application's driver instead. The same keys as on the master are refused.

## Secrets

None of its own: its deploy reads its master's `SPARK_AUTH_SECRET` and writes it root-only for the worker, which hands it on to its executors. Deploy the master first.

## Data disk

Its data disk is mounted at `/var/lib/spark`, where it keeps its data. It can grow (raise `size_gb` and redeploy) but can't be removed: it goes only with the host. To mount it elsewhere, give it a `mount`; it is then bound onto `/var/lib/spark` too, so the service doesn't change. A host can have more disks under `data_disks:`, each mounted where it says. See [Data disks](../../networks/README.md#data-disks).

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration, with the data disk |
| `app-settings.yml` | How it takes application settings |
| `tasks/` | prepare, configure, verify, ports |
