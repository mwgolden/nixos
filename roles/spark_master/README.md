# Spark master

A NixOS VM running a [Spark](https://spark.apache.org/) standalone master: it hands out its workers' executors to the applications its drivers run. A cluster is named by its master. Workers ([spark_worker](../spark_worker/README.md)) and driver hosts ([spark_driver](../spark_driver/README.md)) attach to it with `settings.cluster`, and the master sets what the whole cluster runs.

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
| `executor_port` | 7079 | Executors' first port, for the whole cluster: each executor at once on a worker takes the next, up to the worker's `max_executors`. |
| `shuffle_service` | off, 7337 | Spark's external shuffle service on every worker, `{enabled, port}`, for the whole cluster. |
| `driver` | none | Applications run on the master as on a [spark_driver](../spark_driver/README.md): `driver_port`, `block_manager_port`, `ui_port`, `max_apps`. |

Validation refuses a worker or driver that isn't on the master's network, zone or template release, and port ranges that overlap on one host. It refuses a Spark Connect driver without a core cap, below the workers' cores when those are known ([spark_driver](../spark_driver/README.md#spark-connect)). It warns about a cluster with no worker, and about several drivers when nothing shares out the cores (`spark.deploy.defaultCores` on the master, or `spark.cores.max` on each driver, as application settings).

## What runs

`services.spark.master` with the cluster's Spark package, bound to the host's address, its ports from the settings, and a `spark-defaults.conf` from [roles/spark_common](../spark_common/README.md): authentication and RPC encryption on, the REST submission server off. With a `proxy:` route to `ui_port`, every host of the cluster sets `spark.ui.reverseProxy` and the route's URL, so the UI's links to workers and applications go through the master. The deploy waits for the master's `/json/` to say `ALIVE`, and rolls back application settings that stop it.

With a `driver:` block, applications run on the master too, as on a [spark_driver](../spark_driver/README.md) host: `pyspark` and `spark-submit` for the `spark` user and group, its own port ranges, and the deploy's small job. Under standalone, the first application takes every core: with several drivers in a cluster, set `spark.deploy.defaultCores` (or `spark.cores.max` on each).

Port 7077 is open only to the cluster's workers and drivers (by source address); the UI is open to the network.

## S3 storage

`s3:` gives the whole cluster S3 storage, for `s3a://<bucket>/` in jobs, through Hadoop's S3A connector:

```yaml
    settings:
      s3: {host: garage, bucket: spark}                 # a host that offers s3, or <network>.<host>
      # s3: {endpoint: https://s3.example.com, bucket: spark, region: eu-west-1, path_style: false}
```

With `host:`, the endpoint, port and TLS come from that host's contract (a garage's `s3`), and its region unless `region` is set; the master uses it (deploys after it, and gets the usual `reach:` hint across networks). Every worker and driver reads and writes there too, so on another network each needs the same `reach:` entry, which validation names. `path_style` is on by default, as Garage needs.

The access key is never made by the deploy (decision 9): make one on the S3 server, allow it on the bucket, and put it in the master's secrets as `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY`. On a garage host:

```sh
sudo garage key create spark
sudo garage bucket create spark
sudo garage bucket allow --read --write spark --key spark
```

`sudo garage key info spark --show-secret` shows the key again. Put both values in the master's secrets: `secrets/<network>/<master>.env`, or with the network's OpenBao, the master's entry in the network's KV mount (`<network>/<master>`, beside `SPARK_AUTH_SECRET`; the master's first deploy keeps what's there and adds its own). The master's deploy stops until both keys are there, and says where to put them; workers and drivers read them from the master.

The connector is `hadoop-aws` and its analytics accelerator from the Spark package's own Hadoop, with the AWS SDK bundle it was built against (2.29.52, 641 MB, from Maven Central by hash), which the pin's lean Hadoop leaves out. It's on every host of the cluster, and on drivers' and executors' classpaths. The endpoint, region and path style are `spark-defaults.conf` keys the role sets; the key isn't, and reaches applications in the client configuration (`/run/spark-client`, made at boot, readable by the `spark` group), from which executors take it as they take the cluster's secret. A driver's deploy writes a small Parquet file to `s3a://<bucket>/nixlab-verify/<host>` and reads it back. An `https://` endpoint must have a certificate the JVM trusts.

## Application settings

Keys of `spark-defaults.conf`, flat, in `app-settings/<network>/<host>.yaml` ([app-settings.yml](app-settings.yml)). On the master, `spark.deploy.defaultCores` shares the cores out between applications; `spark.deploy.*` and the executors' defaults are what people tune here. The keys the role works out are refused: addresses, every `spark.*.port`, `spark.port.maxRetries`, authentication and encryption, the reverse proxy, the REST server, `spark.local.dir`, PySpark's Python, and the shuffle service (`settings.shuffle_service`).

```yaml
# app-settings/lab/spark.yaml
spark.deploy.defaultCores: 2
spark.executor.memory: 2g
```

## Secrets

`SPARK_AUTH_SECRET`, which every JVM of the cluster authenticates with, made by the master's first deploy ([env.example](env.example)). Its workers and drivers read it from the master's secrets.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration |
| `secrets.yaml`, `env.example` | The cluster's shared secret |
| `app-settings.yml` | How it takes application settings |
| `tasks/` | prepare, configure, verify, ports |
