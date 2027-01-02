# Spark driver

A NixOS VM to run Spark applications from: `pyspark` and `spark-submit`, pointed at the cluster its master ([spark_master](../spark_master/README.md)) runs, with port ranges for several applications at once, and optionally a Spark Connect server for clients the project doesn't manage. With `manager: kubernetes`, its executors run as pods on a k3s cluster instead, and there's no master ([Executors on Kubernetes](#executors-on-kubernetes)).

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
| `manager` | `standalone` | Where its applications' executors run: `standalone`, on the workers of the master `cluster` names; `kubernetes`, as pods on the k3s cluster whose first server `cluster` names. |
| `cluster` | required | The cluster's master, a spark_master host on this network; with `manager: kubernetes`, a k3s cluster's first server on this network. |
| `version` | `4.0` | Only with `manager: kubernetes`: the Spark version its applications run, `4.0` or `3.5`. A standalone driver runs its master's. |
| `s3` | none | Only with `manager: kubernetes`: its applications' S3 storage, in a master's shape: `{host, bucket}` or `{endpoint, bucket, region, path_style}` ([S3 and cluster mode](#s3-and-cluster-mode)). A standalone driver uses its master's. |
| `driver_port`, `block_manager_port` | 7100, 7200 | Each application at once takes one port of each, from these on. Opened to the cluster's workers only. |
| `ui_port` | 4040 | Each application's web UI, one port each from here. |
| `max_apps` | 4 | How many applications at once, so how many ports of each range. |

With more than one driver in a cluster, set `spark.cores.max` in each driver's application settings (or `spark.deploy.defaultCores` in the master's), or the first application takes every core. A driver with `connect:` needs a cap in any case: validation refuses it without one ([below](#spark-connect)).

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

```yaml
# app-settings/<network>/<host>.yaml: required with connect:, below the workers' cores
spark.cores.max: 6
```

`connect:` runs a Spark Connect server (`spark-connect.service`): one long-running application on the cluster, taking one of the host's `max_apps` slots, that thin clients (`pyspark-client`, Jupyter kernels) reach over gRPC on one port. Nothing on the cluster connects back to them. Spark 4.0 only: 3.5's package has no Connect server.

| `connect.auth` | What clients need | How it's served |
|---|---|---|
| `token` (default with the network's OpenBao PKI) | `sc://<host>:15002/;use_ssl=true;token=<SPARK_CONNECT_TOKEN>`, trusting the network's root CA (`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH`) | Caddy takes the port with TLS and the host's certificate, and passes gRPC on to Spark on loopback. PySpark only sends a token over TLS |
| `none` (default without one) | `sc://<host>:15002/` | Spark itself on the port, plain gRPC. Anyone who reaches the port can run jobs as `spark`, so limit who does |

The deploy runs a count over the server with PySpark's Connect client at the cluster's version ([modules/pyspark-client.nix](../../modules/pyspark-client.nix), `pyspark-client` from PyPI on the template's Python), and checks the server's version. A Connect server is an application that never ends: without a cap it holds every core of the cluster, and the host's other applications wait behind it for ever, the deploy's own check job among them (it fails with rc 124). So validation refuses a Connect driver of a standalone cluster without `spark.cores.max` in its application settings or `spark.deploy.defaultCores` in its master's, and, when every worker's cores are known (`settings.cores`, else the VM's `cores`), a cap that isn't below their total.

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

## Executors on Kubernetes

```yaml
hosts:
  - name: k3s-1
    type: k3s_server
    # ...
  - name: batch
    type: spark_driver
    vm_id: 142
    ip: 10.1.0.42
    settings:
      manager: kubernetes
      cluster: k3s-1                # the k3s cluster's first server
      version: "4.0"
      connect: {port: 15002}        # optional, as above
```

With `manager: kubernetes` ([docs/plans/SPARK.md](../../docs/plans/SPARK.md), phase 5), the applications run here as before, in client mode, but their executors are pods on a [k3s](../k3s_server/README.md) cluster, in its `spark` namespace. There's no master or worker VM, and no cluster secret: Spark makes a secret for each application on Kubernetes and hands it to its executors. `pyspark`, `spark-submit`, the deploy's check and a Spark Connect server all work as they do on a standalone cluster.

- **The cluster ships what the driver needs.** Every k3s node that runs pods builds the image `nixlab/spark:<Spark version>` from its own nixpkgs, and k3s loads it; pods use it without pulling (`imagePullPolicy: Never`), so no registry is needed. The first server's deploy makes the `spark` namespace and this host's service account, `nixlab-<host>`, with a token. So when a driver is added, deploy the cluster before it: `deploy-network` does, in order. A driver's deploy stops if its account isn't there yet.
- **The token.** This host's deploy reads its account's token and the cluster's CA from the first server, over SSH. The CA goes to `/etc/spark-kubernetes/ca.crt`. `spark-client-conf.service` writes the token to `/run/spark-kubernetes/token` at boot, readable by the `spark` group only, and the configuration names that file: Spark would copy a token in the configuration itself into a cluster-mode driver pod's config map. It isn't kept in a secrets store: the cluster is where it lives. Once this host is gone from the network file, the first server's next deploy deletes its account, and the token stops working.
- **Executors are pods.** Spark's driver connects to its executors as well as they to it, so this host has a route to the cluster's pod addresses (its first server's `cluster_cidr`, 10.42.0.0/16 by default) through the first server, which takes them on to the node each pod runs on and brings the answers back. Executors connect back from their node's address: this host's driver ports are open to the cluster's nodes.
- **One network, one zone, one release.** The k3s cluster is on this host's network, in its zone (the route goes through its first server, on this subnet), and on its template release, which gives the image the driver's Spark and Python. Validation refuses anything else.
- **Sizes.** Executors ask for what `spark.executor.memory` and `spark.executor.cores` say (1 GB and one core by default, plus Spark's memory overhead); `spark.executor.instances` (2 by default) is how many an application gets. Set them in this host's application settings. A Connect server is an application that never ends, and holds its executors: with Connect, consider `spark.dynamicAllocation.enabled: true` and `spark.dynamicAllocation.shuffleTracking.enabled: true`.

The deploy's check job runs with two executors on the cluster, and checks that they ran in pods, on addresses neither this host's nor a node's.

### S3 and cluster mode

```yaml
    settings:
      manager: kubernetes
      cluster: k3s-1
      s3: {host: garage, bucket: spark}   # or {endpoint: https://..., bucket: ...}
```

With `s3:`, applications read and write `s3a://<bucket>/`, as on a standalone cluster with S3 ([spark_master](../spark_master/README.md#s3-storage)): this host and its executors in pods use Hadoop's S3A connector, and the cluster's image then carries its jars too (1.7 GB rather than 1.2 GB). The key is this host's own. Make it on the S3 server as spark_master's README says, then put `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY` in this host's secrets (`secrets/<network>/<host>.env`, or its entry in the network's OpenBao). The deploy stops until both are there. Executors reach S3 from their node's address: with an S3 host on another network, every node of the cluster that runs pods needs a `reach:` entry for it, as this host does, and validation names each one. The deploy's check job writes a small Parquet file there from its executors, and reads it back.

`spark-submit --deploy-mode cluster` runs the driver itself in a pod, under the `spark` account. `spark-submit` waits for it and returns its outcome; the application's output is the pod's log (`k3s kubectl -n spark logs <pod>` on the first server). The pod has to be able to read the application. One way is to have it in the image, as Spark's examples are:

```sh
sudo -u spark spark-submit --deploy-mode cluster --class org.apache.spark.examples.SparkPi \
  local:///opt/spark/examples/jars/spark-examples_2.13-4.0.1.jar 100
```

The other, with `s3:`, is a local file: `spark-submit` uploads it to `s3a://<bucket>/nixlab-uploads/<host>/` for the pod to fetch (`spark.kubernetes.file.upload.path`). Nothing removes the uploads:

```sh
sudo -u spark spark-submit --deploy-mode cluster job.py
```

Without `s3:`, a local file has nowhere to go. The host gives Spark its address in `SPARK_LOCAL_HOSTNAME`, not in `spark.driver.host`, which Spark refuses in cluster mode.

What cluster mode leaves on the cluster:

- **The driver's configuration.** Spark copies it into a config map in the `spark` namespace, S3 key included (the token is only its file's path). Every driver's account can read config maps there. Any account that can create pods there could mount the others' token Secrets anyway, so the drivers of one k3s cluster share that namespace and trust each other. Drivers that mustn't see each other's keys need a k3s cluster each.
- **The driver pod.** It stays, `Completed`, with its config map, until it is deleted: `k3s kubectl -n spark delete pod -l spark-role=driver --field-selector=status.phase!=Running` on the first server. Executors' pods and config maps go when their application ends.

## Application settings

Keys of `spark-defaults.conf`, flat, in `app-settings/<network>/<host>.yaml` ([app-settings.yml](app-settings.yml)), for the applications run here and their executors: `spark.cores.max`, `spark.executor.memory`, `spark.executor.cores`, `spark.sql.*`. The same keys as on the master are refused. A bad value only shows when an application runs, which the deploy's job does.

```yaml
# app-settings/lab/batch.yaml
spark.cores.max: 4
spark.executor.memory: 2g
```

## Secrets

`SPARK_CONNECT_TOKEN`, its own, made by its first deploy whether or not `connect:` is on. Its deploy also reads its master's `SPARK_AUTH_SECRET`; deploy the master first. With `manager: kubernetes` it reads its service account's token from the k3s cluster instead ([above](#executors-on-kubernetes)), and with `s3:` its own `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY`, put there by hand ([S3 and cluster mode](#s3-and-cluster-mode)).

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration |
| `app-settings.yml` | How it takes application settings |
| `offers.yml` | What it offers other hosts: `spark-connect` |
| `secrets.yaml`, `env.example` | Its Connect token, and the S3 key's names |
| `tasks/` | prepare, configure, verify, ports, and `kubernetes-token.yml` (the token from the k3s cluster) |
