# Spark driver

A NixOS VM to run Spark applications from: `pyspark` and `spark-submit`, pointed at the cluster its master ([spark_master](../spark_master/README.md)) runs, with port ranges for several applications at once, and optionally a Spark Connect server for clients the project doesn't manage.

**Being built** ([docs/plans/SPARK.md](../../docs/plans/SPARK.md)). Classic drivers and the Connect server deploy; reaching Connect from other networks and the PySpark library at the cluster's version come with stories 2.2 and 2.3.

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

## Spark Connect

```yaml
    settings:
      cluster: spark
      connect: {port: 15002}        # auth: token where the network has an OpenBao PKI, else none
```

`connect:` runs a Spark Connect server (`spark-connect.service`): one long-running application on the cluster, taking one of the host's `max_apps` slots, that thin clients (`pyspark-client`, Jupyter kernels) reach over gRPC on one port. Nothing on the cluster connects back to them. Spark 4.0 only: 3.5's package has no Connect server.

| `connect.auth` | What clients need | How it's served |
|---|---|---|
| `token` (default with the network's OpenBao PKI) | `sc://<host>:15002/;use_ssl=true;token=<SPARK_CONNECT_TOKEN>`, trusting the network's root CA (`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH`) | Caddy takes the port with TLS and the host's certificate, and passes gRPC on to Spark on loopback. PySpark only sends a token over TLS |
| `none` (default without one) | `sc://<host>:15002/` | Spark itself on the port, plain gRPC. Anyone who reaches the port can run jobs as `spark`, so limit who does |

The deploy runs a count over the server with PySpark's Connect client at the cluster's version ([modules/pyspark-client.nix](../../modules/pyspark-client.nix), `pyspark-client` from PyPI on the template's Python), and checks the server's version. A Connect server is an application that never ends: without `spark.cores.max` in the host's application settings it holds every core of the cluster, and validation warns.

The token is the host's own `SPARK_CONNECT_TOKEN` ([env.example](env.example)), made by its first deploy. It reaches the server in `/run/spark-connect/spark-defaults.conf`, the client configuration with the token added, readable by the `spark` user only. The switch's health check is the server's port, so application settings that stop it are rolled back. Other hosts learn how to reach it from [offers.yml](offers.yml) (`spark-connect`: port, TLS, the token, and the cluster's Spark `version`, which a client's PySpark must match).

### Reaching it from elsewhere

The Connect port is open to the network. From further away, the usual ways in work, and validation checks them:

- **A port forward**, `expose: [{port: 15002, from: [<the clients>]}]` on the driver host, then redeploy the router. Validation warns when there's no `from:`, more strongly with `auth: none`. A classic driver (no `connect:`) can't be exposed: executors connect back to it on many ports.
- **Another network across a transit gateway, or home reaching an isolated network**: the client's host gets a `reach:` entry for the driver host's Connect port, as for any service.
- **A Connect driver in the DMZ** (allowed only with `connect:`; a classic driver shares its master's zone) still drives the cluster on the LAN, through the router: it needs a `reach:` entry for the master's port and UI port (where its deploy asks for workers) and for each of every worker's executor ports. Validation's warning lists the entries to add.

```yaml
  - name: spark-connect
    type: spark_driver
    zone: dmz
    settings: {cluster: spark, connect: {port: 15002}}
    expose:
      - {port: 15002, from: [192.168.1.50]}
    reach:                                  # what validation's warning lists
      - {host: spark, port: 7077}
      - {host: spark-w1, port: 7079}
      # ... one per executor port of each worker
```

## Application settings

Keys of `spark-defaults.conf`, flat, in `app-settings/<network>/<host>.yaml` ([app-settings.yml](app-settings.yml)), for the applications run here and their executors: `spark.cores.max`, `spark.executor.memory`, `spark.executor.cores`, `spark.sql.*`. The same keys as on the master are refused. A bad value only shows when an application runs, which the deploy's job does.

```yaml
# app-settings/lab/batch.yaml
spark.cores.max: 4
spark.executor.memory: 2g
```

## Secrets

`SPARK_CONNECT_TOKEN`, its own, made by its first deploy whether or not `connect:` is on. Its deploy also reads its master's `SPARK_AUTH_SECRET`; deploy the master first.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration |
| `app-settings.yml` | How it takes application settings |
| `offers.yml` | What it offers other hosts: `spark-connect` |
| `secrets.yaml`, `env.example` | Its Connect token |
| `tasks/` | prepare, configure, verify, ports |
