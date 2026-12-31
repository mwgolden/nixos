# Plan: Spark clusters for PySpark

Three new host types run a Spark cluster that PySpark jobs use: `spark_master`, `spark_worker` and `spark_driver`. The cluster manager, where drivers run, how users reach them, and how several drivers share a cluster are all set in the network file, not fixed by the roles.

This plan does **phases 1–3**, and **phase 5** after them:

1. a standalone cluster with classic drivers;
2. Spark Connect, so machines the project doesn't manage can be drivers;
3. S3 storage, through Garage or any other endpoint;
5. executors on a k3s cluster (`manager: kubernetes` on a driver).

YARN comes later ([section 5](#5-later-phases)). The settings that choose them (`manager`, `cluster`) exist from phase 1, so adding them later needs no renames and no changes to existing network files.

## Progress

Phases 1 to 3 and 5 are done ([NEW-ROLES-DEVELOPMENT.md](NEW-ROLES-DEVELOPMENT.md#progress); phase 5's stories are in [Phase 5](#phase-5-executors-on-kubernetes), M10 there). Phase 5's follow-ups, cluster mode and S3 for Kubernetes drivers (5.6 to 5.9), are done too. YARN ([section 5](#5-later-phases)) is later work. Each story was committed and pushed on its own.

5.5, live on the test network (2026-12-30): test-router, the k3s server test-k3s-1 and agent test-k3s-a1 (2 cores, 4 GB, 20 GB data disks), and test-batch, a Kubernetes driver (`version: "4.0"`, `connect: {port: 15002}`, `auth: none` as the network has no OpenBao PKI), its Connect port forwarded to the workstation only. Checked:
  - `deploy-network` deployed the cluster before the driver; each node built `nixlab/spark:4.0.1` and k3s imported it (1.71 GB in containerd); the first server made test-batch's account and token, which its deploy read. The driver's check job ran with two executors in pods, and the Connect server's count came back. Two more runs in a row changed only what every deploy changes. `verify-network` passed.
  - From test-batch, as `spark`: a job whose executors were pods on both nodes (10.42.0.8 and 10.42.1.5) ran a shuffle between them (100 groups of 200,000 numbers), and `collect()`ed eight task results of 3 MB each, which the driver fetched from the executors' block managers through its route: 25,165,824 bytes.
  - From the workstation, `pyspark-client==4.0.1` in a Python 3.13 container, over `sc://192.168.1.90:15002/`: Spark 4.0.1, and a `groupBy` count on the cluster.
  - A second driver, test-adhoc, added to the file: `deploy-network` made its account first, then deployed it, its check job passing. Destroyed and taken out of the file, then test-k3s-1 redeployed: its account, token and binding were gone. k3s itself had pruned them as the manifest changed; the deploy's own deletion found nothing left.
  - The network was destroyed, bridges included, and its file and secrets deleted.

  Fixed while doing it:
  - Decision 11: executors with `hostNetwork` were never scheduled past one a node (Spark's declared port is a host port then); they're pods now, and the driver has a route to them through the first server.
  - The cleanup of stale image links compared against tmpfiles' rules, which quote their paths, so every link looked stale and was removed; and tmpfiles doesn't put a link back on a switch unless its rules change. The pattern leaves the quote out, and the deploy runs tmpfiles for the images folder after the cleanup.
  - Not this plan's, but every k3s cluster without a registry hit it: `registry.yml`'s `when:` gave the empty registry mapping where this Ansible (2.21) wants a boolean.
  - Not this plan's: `destroy-host` failed for any host in no cluster, as this Ansible renders an assertion's `fail_msg` even when it passes, and that message read the cluster's nodes.

5.9, live on the test network (2026-12-30): test-router, test-garage (bucket `spark`), test-k3s-1 and test-k3s-a1 as in 5.5, and test-batch, a Kubernetes driver with `s3: {host: test-garage, bucket: spark}`, the garage's key put in its secrets by hand. Checked:
  - `deploy-network`: the nodes built the image with the S3A jars, and the driver's check job wrote and read its Parquet file on the garage from executors in pods. A second run changed only what every deploy changes; `verify-network` passed.
  - `--deploy-mode cluster` from test-batch: SparkPi from `local:///opt/spark/examples/jars/...` (Pi is roughly 3.1406), and a local PySpark file, which `spark-submit` uploaded to `s3a://spark/nixlab-uploads/test-batch/` and the driver pod fetched from there, writing and reading 5,000 rows of Parquet on the garage.
  - The driver pod's config map holds the driver's configuration. As 5.8 left it, that included the service account's token and the S3 key. The token is now read from a file (`spark.kubernetes.authenticate.oauthTokenFile`, `/run/spark-kubernetes/token`), so only its path is copied; the S3 key stays, as the driver pod needs it. The README says so: the drivers of one k3s cluster share the `spark` namespace, where any account that can create pods could mount the others' token Secrets anyway. Executors' config maps in client mode hold neither. A finished driver pod and its config map stay until deleted; the README's command does it.
  - The network was destroyed, bridges included, and its file and secrets deleted.

Settled while building:
  - **Decision 3** (1.2): the secret reaches every JVM as `_SPARK_AUTH_SECRET` in its environment, from a root-only `/etc/nixlab/spark/auth.env` that systemd reads (`EnvironmentFile`). `spark.authenticate.secret.file` is refused outside Kubernetes ("Secret keys provided via files is only allowed in Kubernetes mode"), and `spark.authenticate.secret` in `spark-defaults.conf` would put it in the Nix store. A worker hands the secret on to the executors it starts.
  - **Decision 5** (1.2): the shared Nix is `roles/spark_common/templates/spark.nix.j2`, a family role as for k3s (F3), rendered from the `spark_node` filter (`plugins/filter/spark.py`).
  - **Ports** (1.1, 1.2): executors take their port settings (`spark.blockManager.port`, `spark.shuffle.service.port`, `spark.port.maxRetries`) from their application's driver, not from their worker's configuration. So the executors' first port (`executor_port`) and the shuffle service are the master's settings, for the whole cluster, and a worker's `max_executors` says how many of those ports it opens. Drivers set `spark.port.maxRetries` to the larger of their `max_apps` and the cluster's largest `max_executors`.
  - **Decision 6** (2.1): Spark 4.0.1 takes a token (`spark.connect.authenticate.token`), but PySpark's client only sends one over TLS (except to `localhost`), and the Connect server has no TLS. So `connect.auth` chooses: `token`, the default where the network has an OpenBao PKI, puts Caddy on the port with the host's certificate in front of Spark on loopback; `none`, the default elsewhere, is plain gRPC limited only by who reaches the port. The token is the driver host's own `SPARK_CONNECT_TOKEN`. Connect is refused on Spark 3.5, whose package has no Connect server (it would need a download at run time). Connect is on driver hosts only, not the master's `driver:` block. `verify.yml`'s remote count waits for 2.3's PySpark library; 2.1 checks the port.
  - **Decision 10** (2.3): Connect clients need only `pyspark-client`, the thin client without Spark's jars, which PyPI has from 4.0 on. [modules/pyspark-client.nix](../../modules/pyspark-client.nix) builds it at the cluster's release (4.0.1) with the pin's Python packages (pandas, pyarrow, grpcio, protobuf), much newer than 4.0.1 was released with; a count and `toPandas()` against the pinned 4.0.1 server worked, and a wrong token was refused. nixos_base puts the file beside `common.nix` on every VM, so the Jupyter role can import it without reaching into the Spark roles. Classic drivers keep the Spark package's own PySpark.
  - **S3A** (3.2): the pin's Hadoop 3.4.2 is the lean build, with `hadoop-aws` but without the AWS SDK bundle it needs, so `HADOOP_OPTIONAL_TOOLS=hadoop-aws` alone isn't enough. The template fetches the bundle hadoop-aws 3.4.2 was built against (2.29.52) from Maven Central by hash, and puts it with `hadoop-aws` and the analytics accelerator on `spark.driver.extraClassPath` and `spark.executor.extraClassPath`; Nix refuses another Hadoop version. The key goes in the client configuration under `/run` (`spark.hadoop.fs.s3a.access.key`, `secret.key`), read with `SimpleAWSCredentialsProvider`: executors take `spark.hadoop.*` from their driver, so the workers never hold it.
  - **Reserved keys** (1.2): application settings' reserved entries can be patterns (`match:`), for flat keys such as `spark.*.port`.

1.6, live on the test network (2026-12-24): test-router, test-proxy, the master test-spark (a `driver:` block with `max_apps: 2`, its UI as an external proxy route `spark`), the workers test-spark-w1 and test-spark-w2 (2 cores, 4096 MB, 10 GB data disks) and the driver host test-batch, with `spark.cores.max: 1` on test-spark and test-batch. Checked:
  - `deploy-network` deployed every host. test-batch's job came back and the master listed it; the master's own job was skipped, as no worker was up yet. A second run changed only what every deploy changes, and both the master's and test-batch's jobs came back.
  - `verify-network` passed: no unexpected listeners.
  - A job from test-batch and one from the master's `driver:` block ran at once, one core each, on different workers, and both finished.
  - `spark.deploy.defaultCores: 1` reached the master's `spark-defaults.conf`. `spark.deploy.defaultCores: lots` stopped the master; the deploy rolled it back and named the key, and both workers registered with the restarted master again by themselves.
  - The master's UI through the router's 443 and the proxy, by name, with its worker links going through the master (`/proxy/worker-…`) to each worker's UI.
  - The network was destroyed, bridge included, and its file, application settings and secrets file deleted.

  Fixed while doing it:
  - The check job sat in `/etc/nixlab/spark`, the secret's root-only folder, where the `spark` user couldn't read it; it's `/etc/spark/nixlab-check.py` now.
  - A master deploys before its workers, so its first deploy can't run a job. Hosts that run applications now run the check only when the master lists an alive worker (a driver host waits up to 3 minutes for one, as it may deploy alongside the workers), and otherwise say so.

- [x] Phase 1: standalone cluster, classic drivers
2.4, live on the test network (2026-12-25): test-router, test-vault (an OpenBao with the network's PKI), the master test-spark, the workers test-spark-w1 and test-spark-w2 (`max_executors: 2`), and two Connect driver hosts with `spark.cores.max: 1`: test-connect in the DMZ (`auth: none`, forwarded on 15002 to the workstation only, with the `reach:` entries validation's warning listed) and test-tls on the LAN (the default `auth: token` behind Caddy, forwarded on 15003 to the workstation only). Checked:
  - Every host deployed. On both driver hosts, the classic job and a count over the host's own Connect server (`modules/pyspark-client.nix`) came back, test-connect's from the DMZ with the executors on the LAN connecting back to it.
  - From the workstation, `pip install pyspark-client==4.0.1` in a Python 3.13 container: a count over `sc://<router>:15002/` (test-connect, plain) returned Spark 4.0.1 and 1000; over `sc://test-tls.test.home.arpa:15003/;use_ssl=true;token=…` trusting the network's root CA (`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH`) too; with a wrong token it was refused. Caddy served the host's certificate with ALPN h2. Plain gRPC to the TLS port hangs rather than failing.
  - The router drops new connections to both forwards from anything but the workstation's address (its `expose_from` rules), so another home host can't reach them; there was no second home machine to try from.
  - `verify-network` passed. The network was destroyed, bridge included, and its file, application settings, secrets and OpenBao files deleted.

  Fixed while doing it:
  - `spark-connect.service` had no `bash` on its path, which `spark-daemon.sh` runs; it gets what the module gives its own services.
  - A Connect driver in the DMZ couldn't ask the master's UI for alive workers, so its deploy skipped its checks; validation's `reach:` list now includes the master's UI port.

- [x] Phase 2: Spark Connect
3.3, live on the test network (2026-12-25): test-router, test-vault (the network's secrets and PKI), test-garage (bucket `spark`), the master test-spark with `s3: {host: test-garage, bucket: spark}`, the worker test-spark-w1 and the driver host test-batch. Checked:
  - On the garage, `garage key create` and `garage bucket allow --read --write`, as the master's README says; the key went from the garage VM straight into the master's entry in test-vault's KV (`test/test-spark`), never printed or written to a file.
  - `deploy-network` deployed everything, the master keeping the key and adding its shared secret. test-batch's check job wrote a Parquet file under `s3a://spark/nixlab-verify/test-batch` and read it back (100 rows); the bucket held its 3 objects. A second run changed only what every deploy changes.
  - `s3:` moved to `{endpoint: "http://10.9.0.15:3900", bucket: spark, region: garage}` and the network redeployed: the job still wrote and read its file. The connector's configuration was the same, since the contract had given that URL; only the master's service edge went.
  - `verify-network` passed. The network was destroyed, bridge included, and its file, secrets, OpenBao files and backup deleted.

  Fixed while doing it:
  - A driver host without Connect failed its deploy on a `when:` that gave the empty `connect` mapping instead of true or false (from 2.1).
  - Workers got the S3 key in their root-only `auth.env`; only hosts that run applications do now, as executors take it from their driver.

- [x] Phase 3: S3 storage

## 1. Target

### Four separate choices

| Choice | Options | Where it's set |
|---|---|---|
| **Cluster manager**: who hands out executors | `standalone` (phase 1); `yarn`, `kubernetes` later | `spark_master`'s `settings.manager`. Workers and drivers follow the master they name, so they can't disagree. |
| **Where a driver runs** | the master, a `spark_driver` VM, or a machine the project doesn't manage | a `driver:` block on the master; any number of `spark_driver` hosts |
| **How users reach a driver** | classic (`pyspark`/`spark-submit` on the host), or a Spark Connect server that thin clients use: laptops and [Jupyter](completed/JUPYTER.md) kernels | the driver's `settings.connect` |
| **How drivers share the cluster** | port ranges, core caps, separate Connect servers | `settings.max_apps`, plus application settings (`spark.cores.max`, `spark.deploy.defaultCores`) |

Spark Connect isn't a cluster manager. It's a long-running driver that clients reach over one gRPC port, and it uses whichever manager the cluster has. That's why it's a setting of a driver.

### A network file

```yaml
hosts:
  - name: spark
    type: spark_master
    settings:
      manager: standalone          # the only value until phase 4
      version: "4.0"               # or "3.5": the whole cluster follows it
    proxy:
      - {name: spark, port: 8080}  # the master UI; the role turns on spark.ui.reverseProxy

  - name: spark-w1
    type: spark_worker
    data_disk: {size_gb: 200, storage: local-lvm}   # shuffle and spill
    settings:
      cluster: spark               # → host_relations edge; same network, zone and release
      cores: 8
      memory: 28g

  - name: batch                    # a team's driver host: classic PySpark, several apps at once
    type: spark_driver
    settings:
      cluster: spark
      max_apps: 8                  # fixed port ranges, opened to the workers only

  - name: spark-connect            # phase 2: for laptops, one port, nothing connects back
    type: spark_driver
    zone: dmz
    settings:
      cluster: spark
      connect: {port: 15002}
    expose:
      - {port: 15002, from: [192.168.1.50]}
    reach: [...]                   # DMZ → the cluster's ports, worked out by validation's hint

  - name: spark-w2                 # phase 3: storage
    type: spark_worker
    settings:
      cluster: spark
      s3: {host: garage, bucket: spark}   # or {endpoint: https://s3.example, bucket: …}
```

Phase 3 puts `s3` on the master, and workers and drivers follow it. The `spark-w2` line above only shows its shape.

## 2. What exists and what has to change

### What nixpkgs gives (nixos-26.05, `cf9d2fb`)

| Piece | What's there | Consequence |
|---|---|---|
| `pkgs.spark` | `spark_4_0` (4.0.1, the default), `spark_3_5` (3.5.5), `spark_3_4`. Built from the `-without-hadoop` tarball, with `SPARK_DIST_CLASSPATH` from Hadoop 3.4.2's `hadoop classpath`. PySpark's Python is the pin's `python3`. | `settings.version` picks a package. The pin decides the Python version, so every host in a cluster must use the same template release (decision 4). |
| `python3Packages.pyspark` | **4.1.1**, a newer version than `pkgs.spark`'s 4.0.1 | Never used as is: a PySpark client must not be newer than its cluster. Anything that needs the PySpark library, such as a Jupyter kernel or a script's Python environment, takes it at the cluster's version (decision 10). |
| `services.spark.master` | `bind`, `extraEnvironment`, `restartIfChanged`; `confDir` defaults to the package's `conf` | Has no `settings` option. Like nats, the role declares `nixlab.spark.settings` and writes its own `confDir` with `spark-defaults.conf`, `spark-env.sh` and log4j. |
| `services.spark.worker` | `master`, `workDir` (default `/var/lib/spark`), `extraEnvironment` | `workDir` goes on the data disk. |
| Spark Connect | `sbin/start-connect-server.sh` in the 4.0 package; no NixOS module | Phase 2 writes its own systemd unit. |
| Hadoop | `services.hadoop.yarn.*` modules; `share/hadoop/yarn` has Spark's YARN shuffle jar | Phase 4 can use them. `hadoop-aws` sits in `share/hadoop/tools/lib`, which `hadoop classpath` leaves out unless `HADOOP_OPTIONAL_TOOLS` names it (to confirm in story 3.2). |

### The project

| Area | Change |
|---|---|
| `plugins/filter/network_config.py` | `HOST_TYPES` gets the three types. `DATA_DISK_TYPES` gets `spark_worker`. `SECRET_TYPES` gets all three (decision 3). Plus `check_spark` (the rules in [Validation](#validation)) and `host_relations` edges: worker → master, driver → master, and in phase 3 master → its garage. |
| `networks/schema/` | `spark_master.json`, `spark_worker.json`, `spark_driver.json`. The checker only supports `type`, `enum`, `minimum`, `maximum` and `properties`, so rules across settings go in `check_spark`, not the schema. |
| `roles/spark_master`, `roles/spark_worker`, `roles/spark_driver` | Each role has its own tasks. All three import one shared module, `modules/spark.nix.j2` or a file of `nixos_base`'s (story 1.2 decides): the package, `confDir`, `spark-defaults.conf`, the auth secret's file, and the firewall for the cluster's ports. |
| Application settings | Each type's `app-settings.yml` has `option: nixlab.spark.settings`, `depth: 1` (`spark-defaults.conf` is flat `key value`), and a reserved list: [Reserved keys](#reserved-application-settings). It has no catalogue; `no_catalogue:` explains that Spark's keys come from many modules and nothing lists them all. |
| Ports | Every port is fixed and is a setting, so `ports.yml`, the firewall, and `reach:`/`expose:` validation all know it. [Ports](#ports). |
| Proxy | A `proxy:` route to the master's UI makes the role set `spark.ui.reverseProxy=true` and `spark.ui.reverseProxyUrl`, so links to worker and app UIs go through the master. |
| UI | Nothing type-specific to build: the palette and forms come from the schemas. The relation edges show in the diagram. Check it in the headless harness. |

### Ports

| Host | Setting | Default | Open to |
|---|---|---|---|
| master | `port` | 7077 | the cluster's workers and drivers |
| master | `ui_port` | 8080 | the network (and the proxy) |
| master | REST submission (6066) | off | never: `spark.master.rest.enabled=false`, reserved |
| worker | `port` | 7078 | the master, the cluster's drivers |
| worker | `ui_port` | 8081 | the network |
| worker | the master's `executor_port` + the worker's `max_executors` | 7079, 4 | the cluster's hosts: a range of `max_executors` ports |
| worker | the master's `shuffle_service` (`{enabled, port}`) | off, 7337 | the cluster's hosts |
| driver (and the master's `driver:`) | `driver_port`, `block_manager_port` + `max_apps` | 7100, 7200, 4 | the cluster's workers: a range of `max_apps` each |
| driver | `ui_port` + `max_apps` | 4040 | the network |
| driver | `connect.port` (phase 2) | 15002 | the network, and whatever `expose:`/`reach:` opens |

Spark tries port, port+1, and so on (`spark.port.maxRetries`). The role sets `spark.port.maxRetries` to the range's size (`max_apps` or `max_executors`) and opens exactly that range. The cluster's ports are opened only to the cluster's own addresses, by source in the firewall ([NEW-ROLES-DEVELOPMENT.md](NEW-ROLES-DEVELOPMENT.md), F2), and not to the whole network. The UI ports go to the network.

### Validation

`check_spark` refuses:

- a worker or driver whose `cluster` isn't a `spark_master` on the same network;
- a worker, or a classic driver (no `connect`), in another zone than its master. They talk in both directions on many ports, which DMZ rules aren't meant for;
- cluster hosts on different template releases (decision 4);
- a cluster's port ranges that overlap on one host (a master's `driver:` block shares the master's ports);
- `manager` other than `standalone`. The enum has only `standalone` until phase 4, so the UI never offers what doesn't work;
- in phase 2, a `connect`-less driver being reached from outside with `expose:`. Executors can't connect back to an unmanaged machine, so the job would hang.

It warns:

- when a cluster has more than one driver (including the master's `driver:`) and neither `spark.deploy.defaultCores` on the master nor `spark.cores.max` on each driver is set. Under standalone, the first app takes every core and the rest wait;
- when a Connect port is reachable from outside the network without `from:` (decision 6);
- when a cluster has no worker.

### Reserved application settings

What the role works out, with `use:` naming the setting to change instead:

- `spark.master`, `spark.driver.host`, `spark.driver.bindAddress`, `spark.*.port`, `spark.port.maxRetries`, `spark.ui.port`;
- `spark.ui.reverseProxy*`, `spark.master.rest.*`;
- `spark.authenticate*`, `spark.network.crypto.*`, `spark.io.encryption.*`;
- `spark.local.dir`, `spark.worker.dir`;
- `spark.pyspark.python`, `spark.pyspark.driver.python`;
- `spark.shuffle.service.*`;
- `spark.connect.grpc.*` (phase 2);
- `spark.hadoop.fs.s3a.endpoint`, `…access.key`, `…secret.key`, `…aws.credentials.provider` (phase 3). Their last word is a secret, so they're refused already.

Left open, because people tune them: `spark.executor.memory`, `spark.executor.cores`, `spark.cores.max`, `spark.deploy.defaultCores`, `spark.sql.*`, `spark.serializer`, `spark.dynamicAllocation.*`, the non-credential `spark.hadoop.fs.s3a.*` keys.

## 3. Decisions

1. **One type per node kind, not one `spark` type with a `role:` setting.** Recommended: **separate types**. The schema, data disk, ports, verify and secrets all differ per kind, and the schema checker has no conditionals. Precedent: `gitea` and `gitea_runner`. The cost is registering three types.

2. **The cluster manager as a setting of the master, not more types.** Recommended: **`settings.manager`**. Standalone and YARN masters and workers have the same shape: a JVM daemon, a data disk, fixed ports. If phase 4 finds YARN needs very different settings, split it into `yarn_resourcemanager` / `yarn_nodemanager` then. The enum is `[standalone]` until phase 4.

3. **Authentication.** Standalone with `spark.authenticate` needs one shared secret on every JVM of the cluster: master, workers, drivers and executors. Recommended: **on by default, with RPC encryption (`spark.network.crypto.enabled`)**. The master's `secrets.yaml` makes the secret on its first deploy. Workers and drivers read the master's with `host_secrets_name`, the way `gitea_runner` reads its gitea's ([HOST-SECRETS-SHARING.md](completed/HOST-SECRETS-SHARING.md), story 1). The whole cluster is on one network, so no secret crosses one. It reaches the JVM through a root-only file: `spark.authenticate.secret.file` if the 4.0 standalone path honours it, else a `spark-defaults.conf` written by `prepare.yml` outside the Nix store. Story 1.2 checks which works. Connect clients don't need it: they talk to the Connect server, not the cluster. They may be on other networks, the DMZ or the home LAN, reaching the Connect port through `reach:` or `expose:`. A Connect token, if decision 6 adds one, is the one secret such a client needs. On the driver's network it is read from the driver. Elsewhere it's put into the client's own store by hand, never copied by a deploy.

4. **Same release across a cluster.** PySpark needs the same Python minor version on the driver and the workers, and the pin decides both Python and Spark. Recommended: **refuse a cluster whose hosts use different template releases**. `settings.version` lives on the master, and workers and drivers follow it. To move a cluster, move all of it.

5. **Where the shared Nix lives.** Recommended: **a template in `roles/spark_master/templates/spark-common.nix.j2`, included by all three roles**, unless story 1.2 finds a cleaner home in `modules/`. The roles' `configuration.nix` files import it, so a fix applies to the whole cluster.

6. **Spark Connect's authentication.** Spark 4.0's Connect server has no user authentication by default. Recommended: **treat it like postgres on an `expose:`**: `from:` strongly suggested, and a warning when an outside-reachable Connect port has none. Story 2.1 checks whether 4.0.1 takes a token (`spark.connect.authenticate.token`). If it does, the token goes in the driver's `secrets.yaml` and is on by default. A proxy route for gRPC is out of scope.

7. **Notebooks.** Recommended: **not part of this plan**. Notebooks are their own `jupyter` type ([JUPYTER.md](completed/JUPYTER.md)), useful with or without Spark. Its kernels reach Spark as Spark Connect clients of a `spark_driver` with `connect:` on. A notebook is then a thin client: no driver port ranges, and nothing on the cluster connects back to it.

8. **S3 settings on the master, followed by the cluster.** Every JVM reads the same data, so `settings.s3` sits on the master. Workers and drivers get the endpoint and credentials from it. Recommended: **`{host: <a host offering s3, or network.host>, bucket}` or `{endpoint, bucket, region, path_style}`**. A `host:` gives a `host_relations` edge, and its endpoint, port and TLS come from the host's `s3` contract (`service_endpoint`, [NEW-ROLES-DEVELOPMENT.md](NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)), never from its settings. It also gives the hint for the `reach:` an isolated network needs. Garage is what offers `s3` today; another S3 server would only need its own `offers.yml`. The key is in the master's `secrets.yaml` (`S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`), filled by hand or by the operator for now (decision 9).

9. **Making the Garage key.** Recommended: **by hand in phase 3**, with `garage key create` and `garage bucket allow` documented in the role's README. Having the deploy make it would mean the spark deploy running commands on another network's garage host, which no role does today. It can come later.

10. **The PySpark library's version.** The pin's `python3Packages.pyspark` (4.1.1) is newer than its `pkgs.spark` (4.0.1), and a Spark Connect client mustn't be newer than its server. Recommended: **override `python3Packages.pyspark` to the cluster's version** (`src` from the same release as `pkgs.spark_<version>`), so its Python dependencies stay the pin's. Pointing `PYTHONPATH` at `pkgs.spark`'s own `python/` directory would also work, but would leave the dependencies to be listed by hand. Validation refuses a client (a Jupyter kernel's `spark:`) on a different template release from its cluster, as for the cluster's own hosts (decision 4).

## 4. Phases

Each story is committed and pushed when done. `scripts/run-tests.sh` passes after every one.

### Phase 1: standalone cluster, classic drivers

- **1.1 Registration, schemas, validation.** Add the types to `HOST_TYPES`, `DATA_DISK_TYPES` and `SECRET_TYPES`, and write the three schemas. Add `check_spark` with every refusal and warning above (phase 2's Connect rules can be added later), and the `host_relations` edges. Add stubs to `scripts/check-eval/eval.yaml` and `facts.yml`, and the types-with-secrets lists in `playbooks/destroy-host.yaml` and `ui/web/src/Secrets.tsx`. Tests in a new `tests/test_spark.py`. Empty roles, just enough for `tests/test_host_types.py`, are fine here and filled in the next stories.
- **1.2 Shared Nix and `spark_master`.**
  - The shared template: package by `version`, `confDir`, `spark-defaults.conf` from settings and `nixlab.spark.settings`, the firewall for the cluster's ports by source address, auth and encryption.
  - The master's role: `services.spark.master` on its address, REST off, reverse proxy when it has a `proxy:` route, the secret made by `secrets.yaml`, `ports.yml`, `verify.yml` (the UI answers, and `/json/` reports `ALIVE`), and the health check `nixos_base_app_settings_health: http://127.0.0.1:<ui_port>/json/`.
  - The `app-settings.yml`.
  - Settle decisions 3 and 5 here.
  - `scripts/check-eval.sh spark_master`.
- **1.3 `spark_worker`.**
  - `services.spark.worker` with `workDir` and `spark.local.dir` on the data disk, `RequiresMountsFor`.
  - `cores` and `memory` as `SPARK_WORKER_CORES`/`SPARK_WORKER_MEMORY`.
  - Its port ranges, the master's secret read with `host_secrets_name` ([HOST-SECRETS-SHARING.md](completed/HOST-SECRETS-SHARING.md), story 1, built here if no other plan has yet), the optional shuffle service.
  - `verify.yml` checks the master lists the worker as `ALIVE`.
  - Health check on its UI port.
- **1.4 `spark_driver`, classic.**
  - `pyspark` and `spark-submit` on the path with `spark-defaults.conf` pointing at its master, and the driver port ranges for `max_apps`, opened to the cluster's workers.
  - The master's `driver:` block, which takes the same keys and renders the same template on the master.
  - `verify.yml` runs a tiny PySpark job (`spark.range(1000).count()`) as the `spark` user, and checks it returns and that the job showed up on the master.
  - The multiple-driver warning.
- **1.5 Docs.** Each role's README (what it runs, settings, secrets, ports, application settings, the Files table). Also the root `README.md` (host types, Services), `networks/README.md` (`type` and `data_disk` rows, a short Spark section with the example above), `secrets/README.md`, `roles/README.md` and `docs/ARCHITECTURE.md`.
- **1.6 Live, on the test network.**
  - Copy `networks/examples/test.yaml` and add a master, two workers, and one driver host.
  - Deploy twice; the second run changes nothing important.
  - `verify-network -e network=test`.
  - Run a job from the driver while another runs from the master's `driver:` block, both with `spark.cores.max` set. Both get executors.
  - Change an application setting and redeploy. Then a bad one: the rollback happens.
  - The master's UI through the proxy, with worker links working.
  - Destroy the network afterwards. Never use agent-developer or VMs 301–310.

### Phase 2: Spark Connect

- **2.1 Connect server.** `spark_driver`'s `offers.yml`: `spark-connect`, with its port, `version` (the cluster's Spark), and its token login if decision 6 adds one ([NEW-ROLES-DEVELOPMENT.md](NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)).
  - `connect: {port}` on `spark_driver` and on the master's `driver:` block: a systemd unit running `start-connect-server.sh` in the foreground, as the `spark` user, with the cluster's `spark-defaults.conf`.
  - `ports.yml`, firewall, health check `tcp://127.0.0.1:<port>`.
  - `verify.yml` connects with `pyspark.sql.SparkSession.builder.remote(...)` from the host and runs a count.
  - Settle decision 6, and add the token if 4.0.1 has one.
- **2.2 Reaching it from elsewhere.**
  - The phase 2 rules in `check_spark`: refuse an outside driver without `connect`, warn about Connect exposed without `from:`.
  - Check that `expose:` (with `from:`), a DMZ host with `reach:` to the cluster, and a transit `reach:` from another network all validate and open what they should.
  - A DMZ Connect host needs `reach:` to the master's port and every worker's ranges. The validation hint lists them.
  - `network_verify` treats the Connect port like any listed port.
- **2.3 The PySpark library at the cluster's version.** A Nix expression in the shared template, `pysparkFor <version>`, gives the PySpark Python package at the cluster's Spark version (decision 10), with the Connect client's dependencies (`pandas`, `pyarrow`, `grpcio`, `grpcio-status`, `googleapis-common-protos`, `zstandard`). The driver hosts' `pyspark` and the Connect check in `verify.yml` use it, and so do the Jupyter plan's kernels. A test checks its version equals `pkgs.spark`'s for every version `settings.version` allows.
- **2.4 Docs and live.**
  - Docs.
  - On the test network: a Connect driver in the DMZ, exposed with `from:` naming the workstation. From the workstation, run `pip install pyspark-client==4.0.1` (the thin client), then a count over `sc://`. From another home host it times out.
  - The workstation's client is `pyspark-client` at the cluster's version, exactly. A newer one is refused by the server, or fails in ways the docs describe, and the README says which.

### Phase 3: S3 storage

- **3.1 Settings and validation.** `settings.s3` on `spark_master` (decision 8): `host:` naming a host that offers `s3`, or `endpoint:`. Its `host_relations` edge, a `uses:` hint, the `reach:` hint when the garage is on another network, and the keys in the master's `secrets.yaml`, read by workers and drivers. The key is entered by hand (decision 9), so a garage on another network needs no secret to cross networks ([HOST-SECRETS-SHARING.md](completed/HOST-SECRETS-SHARING.md)). Tests.
- **3.2 The S3A connector.**
  - Put `hadoop-aws` and its AWS SDK bundle on Spark's classpath: confirm `HADOOP_OPTIONAL_TOOLS=hadoop-aws` works with the pinned Hadoop, else add the jars' paths to `spark.driver.extraClassPath`/`spark.executor.extraClassPath` in the shared template.
  - Write the endpoint, path-style access (on for Garage) and region, and pass the credentials through `spark.hadoop.fs.s3a.aws.credentials.provider` reading the environment, or a root-only file. Never `spark-defaults.conf` in the store.
  - `verify.yml` on a driver writes and reads back a small Parquet file under `s3a://<bucket>/nixlab-verify/` when `s3` is set.
- **3.3 Docs and live.**
  - The README steps for making the Garage key and bucket (decision 9).
  - On the test network, with a garage host: a PySpark job writes and reads `s3a://`.
  - Then point `s3` at the same garage by `endpoint:` instead of `host:` and redeploy; it still works.

### Phase 5: executors on Kubernetes

A `spark_driver` with `manager: kubernetes` runs its applications' executors as pods on a k3s cluster ([K3S.md](completed/K3S.md), section 5), instead of on a standalone master's workers. There is no master or worker VM. Everything else about the driver stays as phases 1 to 3 built it: classic `pyspark` and `spark-submit` on the host, a Spark Connect server with its token and TLS, and Jupyter kernels connected to it.

```yaml
hosts:
  - name: k3s-1
    type: k3s_server
  - name: k3s-a1
    type: k3s_agent
    settings: {cluster: k3s-1}
  - name: batch
    type: spark_driver
    settings:
      manager: kubernetes
      cluster: k3s-1              # the k3s cluster's first server, on this network
      version: "4.0"              # the driver's own: there's no master to follow
      connect: {port: 15002}      # optional, as in phase 2
```

Decisions, made while writing these stories (2026-12-30):

11. **Executors are pods, and the driver has a route to them.** In client mode the driver is the VM, and it connects to its executors as well as they to it: for task results over 1 MB and blocks it fetches. So the driver VM gets a route to the cluster's pod range (`cluster_cidr`, 10.42.0.0/16 by default) through the first server. Flannel masquerades traffic from outside the cluster into pods on other nodes to that server's own address, so the answers come back the same way; executors reach the driver from their node's address, which flannel masquerades them to, and the driver opens its ports to the cluster's nodes. The plan's other ways, the driver in the cluster (`--deploy-mode cluster`) or a Connect server as a pod, would leave behind phase 2's Connect server, TLS and token, and the Jupyter kernels; cluster mode works with this too, for applications in the image (`local://`), and is documented, not checked. *It didn't, until 5.6 (decision 16).*

    *Changed in 5.5.* As first written, executors used their node's network (`hostNetwork: true`), on a range of ports each node opened, as a standalone worker's. Live, that couldn't work: Spark declares the block manager's port on every executor pod, which with `hostNetwork` the scheduler takes as a host port, so a node ran one executor at a time for all applications together, and the rest were never scheduled. The route replaced it, and with it the `kubernetes: {executor_port, max_executors}` settings and the nodes' executor ports went.
12. **The image is built on each node, from the node's own pin.** Every k3s node that runs pods, when a driver names its cluster, builds `nixlab/spark:<Spark version>` with `dockerTools` from the pin's `pkgs.spark_<version>` (without R) and its `python3`, and k3s imports it at start (`services.k3s.images`). Pods use it with `imagePullPolicy: Never`. No registry, runner or workflow is needed, which pushing to gitea would have needed in every network with Spark, and the executors run the driver's Spark and Python by construction: the cluster and the driver must be on one template release (decision 14), and a Spark version that differs shows as an image the node doesn't have.
13. **Credentials.** The k3s first server ships, through its manifests (K3S.md decision 6), the `spark` namespace, a `spark` Role (pods, services, configmaps and volume claims in that namespace), and for each driver that names the cluster a service account `nixlab-<driver>` bound to it, with a token Secret. Its deploy deletes the accounts of drivers the file no longer has. The driver's deploy reads its token and the cluster's CA from the first server over SSH, on the same network, and installs them root-only; they're never kept in a secrets store, as the cluster is where they live, and a secret never crosses networks. Spark's own `spark.authenticate` needs no shared secret here: on Kubernetes, Spark makes one for each application.
14. **One network, one zone, one release.** A driver names its cluster's first server on its own network (the token is read there), in the same zone (its route to the pods goes through that server, on its own subnet, and executors connect back to it on many ports), on the same template release as every node of the cluster (decision 4). `kubernetes-api`, in k3s_server's `offers.yml`, is the contract: the API's address and port, and that its CA is k3s's own.
15. **S3 isn't in this phase.** `s3:` is the master's setting, for the cluster; a Kubernetes driver has no master. It is a follow-up: the driver's own `s3:`, with the S3A jars at a fixed path in the image. *Done in 5.7 and 5.8 (decisions 18 and 19).*

- **5.1 Settings, contract and validation.** `manager` (`standalone` or `kubernetes`), `version` and `kubernetes: {executor_port, max_executors}` in `spark_driver.json`, and `cluster`'s host reference taking a k3s_server too (the web UI's forms take a list of types). A Kubernetes driver isn't a member of a Spark cluster (`CLUSTER_RULES` gains `members_unless`). `kubernetes-api` in `roles/k3s_server/offers.yml`, the driver's use of it in `SERVICE_USES` (the edge that deploys the cluster first). `check_spark_kubernetes`: the first server (not a joining one) of a k3s cluster on this network, in the same zone and release as its nodes, a cluster with a node that runs pods, executor ports that meet none of k3s's (6443 or the API's port, 10250, 2379-2380, NodePorts 30000-32767) or the node's other ports, `version` only with `kubernetes`, and Connect's 4.0. Connect drivers in the DMZ are refused with `kubernetes`. Tests. The driver's role refuses to deploy with `kubernetes` until 5.3.
- **5.2 What the cluster ships.** In `k3s_node`: the drivers that name the cluster, their Spark versions and executor ranges. On every node that runs pods: the image for each version (decision 12), the executors' ports open to the drivers and the cluster's nodes, and in `ports.yml`. On the first server: the namespace, Role, service accounts and tokens as manifests (decision 13); its deploy waits for each token, and deletes the accounts of drivers no longer in the file. `scripts/check-eval` gets a Kubernetes driver, so the image and manifests evaluate on both templates; the image is built once by hand and its entrypoint run. Tests.
- **5.3 The driver on Kubernetes.** `spark_node` for a Kubernetes driver: `k8s://https://<first server>:<api port>`, the namespace, the image and `Never`, the executors' pod template (`hostNetwork`, `ClusterFirstWithHostNet`), the block manager and driver ports, the token and CA files, no master secret. `prepare.yml` reads the token and CA from the first server (5.2's account, which must exist: "deploy the cluster's first server"); `configure.yml` installs them; the client configuration adds them. The check job runs in client mode with two executors on the cluster, and the master check becomes a check that the job's executors ran on the cluster's nodes' addresses (decision 11). Connect works unchanged, its executors on the cluster. Evaluates on both templates. Tests.
- **5.4 Docs.** The roles' READMEs (spark_driver, spark_common, k3s_server, k3s_common), the root README, networks/README.md's Spark section, docs/ARCHITECTURE.md, and K3S.md's section 5 pointing here.
Stories 5.1 to 5.3 are as they were written and built; 5.5 changed decision 11, which took out 5.1's `kubernetes:` settings and executor ports checks, 5.2's executor ports on the nodes, and 5.3's pod template, for the route.

- **5.5 Live, on the test network.** test-router, test-k3s-1 and test-k3s-a1, and test-batch, a Kubernetes driver with Connect. Deploy twice; `verify-network`. A job from test-batch with executors on both nodes and a shuffle between them, and one with a result over 1 MB; a count over Connect from the workstation, through a forward limited to it; a second driver added, then removed from the file, its account gone after the first server's redeploy. Destroy the network afterwards. Never use agent-developer or VMs 301–310.

#### Follow-ups: cluster mode and S3

Decisions, made while writing stories 5.6 to 5.9 (2026-12-30):

16. **Cluster mode needs the driver's address out of its configuration.** Spark 4.0.1 refuses `spark.driver.host` and `spark.driver.bindAddress` with `--deploy-mode cluster` (`DriverServiceFeatureStep`: the driver pod's address is its service's), and a Kubernetes driver's `spark-defaults.conf` set both, so cluster mode as 5.3 built it failed at submission, which 5.4's docs didn't know. The host gives its address in `SPARK_LOCAL_HOSTNAME` instead, which Spark's defaults for both keys read, in its clients' environment as its Connect server already has it; a driver pod never sees the host's environment.
17. **The image has `/opt/spark`.** Spark's own images keep it there, and Spark's docs run their examples from `local:///opt/spark/examples/jars/...`; the image links Spark's home there and carries the examples (9 MB), so a cluster-mode run needs nothing of the user's in the image.
18. **A Kubernetes driver's own `s3:`.** The same shape as a master's (decision 8): `{host, bucket}` or `{endpoint, bucket, region, path_style}`, on the driver, as it has no master; a standalone driver keeps its master's, and refuses one of its own. The key goes in the driver's own secrets by hand (`S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, decision 9). Executors in pods reach S3 from their node's address, as flannel masquerades them: with a garage on another network, every node of the cluster that runs pods needs the `reach:` entry, as a standalone cluster's workers do, and the driver its own.
19. **The S3A jars are at one store path everywhere.** `modules/spark-s3a.nix`, installed beside `pyspark-client.nix`, gives `hadoop-aws`, its accelerator and the AWS SDK bundle as one derivation from the package. The master's template, a Kubernetes driver's and the image (when a driver of that version with `s3:` names the cluster) all use it, so the same `spark.driver.extraClassPath` and `spark.executor.extraClassPath` hold on the host, in executor pods and in a driver pod: the release is one by decision 14. With `s3:`, `spark.kubernetes.file.upload.path` is `s3a://<bucket>/nixlab-uploads/<driver>`, so `--deploy-mode cluster` takes a local application, which `spark-submit` uploads there and the driver pod fetches. `spark-submit` leaves `spark.driver.extraClassPath` off its own classpath in cluster mode, and each of the package's wrappers, `spark-class`'s too, sets `SPARK_DIST_CLASSPATH` again, so with `s3:` the host's clients run from a Spark home of their own (`SPARK_HOME`): the package's, linked, with each wrapper that sets it copied and the S3A jars added.

- **5.6 Cluster mode.** `SPARK_LOCAL_HOSTNAME` for a Kubernetes driver's clients in place of `spark.driver.host` and `spark.driver.bindAddress` (decision 16); `/opt/spark` and the examples in the image (decision 17). Spark refuses the two keys in a driver's application settings already (they're the role's). Tests; evaluates on both templates.
- **5.7 S3 settings and validation.** `s3` in `spark_driver.json` (`x-visible-if` kubernetes); `check_spark_s3` for it, refused on a standalone driver; its `uses:` edge (`_spark_driver_uses`); the `reach:` warning on the k3s cluster's nodes that run pods when the garage is on another network. Tests.
- **5.8 S3A on Kubernetes.** `modules/spark-s3a.nix`, used by `spark.nix.j2` for a master's cluster and a Kubernetes driver, and by `k3s.nix.j2`'s image (`k3s_node`'s images gain `s3`); the driver's S3A keys and upload path; `prepare.yml` reads its own S3 key, which `host_secrets` requires (`hand:`); the clients' Spark home with `s3:` (decision 19); the check job writes and reads Parquet with executors in pods. check-eval's Kubernetes stub gets `s3:`. Tests; evaluates on both templates.
- **5.9 Docs and live.** The READMEs (spark_driver's S3 and cluster mode, k3s_server's image), networks/README.md, and K3S.md if it says more than a pointer. On the test network, with a garage: the driver's deploy check through S3; a cluster-mode SparkPi from `local:///opt/spark/examples/...`; a cluster-mode PySpark application from a local file, uploaded through S3, that writes Parquet there; whether the driver pod's configuration map holds the token or the S3 key, and the docs say what it holds. Destroy the network afterwards.

## 5. Later phases

These aren't part of this plan. The settings above leave room for them.

4. **`manager: yarn`.** The ResourceManager on `spark_master` and NodeManagers on `spark_worker`, using the nixpkgs Hadoop modules, with the YARN shuffle service. `spark.yarn.stagingDir` would be on S3 (phase 3) instead of HDFS, if Hadoop 3.4's S3A allows it; otherwise this needs an `hdfs` type. Queues come from a second application-settings file (`capacity-scheduler.xml`).
5. **`manager: kubernetes`.** Now [phase 5](#phase-5-executors-on-kubernetes), above.

## 6. Out of scope

- The Spark history server, which would need event logs on S3 or a shared disk. It's an easy follow-up after phase 3.
- High availability for the master (ZooKeeper, or recovery to a filesystem).
- Classic drivers on other networks, and unmanaged classic drivers on isolated networks: only Connect is supported for those.
- Spark through a gRPC proxy route.
- Creating Garage keys and buckets automatically (decision 9).
- Notebooks, which are the [Jupyter plan](completed/JUPYTER.md)'s.
