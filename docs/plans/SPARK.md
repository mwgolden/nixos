# Plan: Spark clusters for PySpark

Three new host types run a Spark cluster that PySpark jobs use: `spark_master`, `spark_worker` and `spark_driver`. The cluster manager, where drivers run, how users reach them, and how several drivers share a cluster are all set in the network file, not fixed by the roles.

This plan does **phases 1–3**:

1. a standalone cluster with classic drivers;
2. Spark Connect, so machines the project doesn't manage can be drivers;
3. S3 storage, through Garage or any other endpoint.

YARN and Kubernetes come later ([section 5](#5-later-phases)). The settings that choose them (`manager`, `cluster`) exist from phase 1, so adding them later needs no renames and no changes to existing network files.

## Progress

Phases 1 to 3 are done ([NEW-ROLES-DEVELOPMENT.md](NEW-ROLES-DEVELOPMENT.md#progress)); YARN and Kubernetes ([section 5](#5-later-phases)) are later work. Each story was committed and pushed on its own.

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

## 5. Later phases

These aren't part of this plan. The settings above leave room for them.

4. **`manager: yarn`.** The ResourceManager on `spark_master` and NodeManagers on `spark_worker`, using the nixpkgs Hadoop modules, with the YARN shuffle service. `spark.yarn.stagingDir` would be on S3 (phase 3) instead of HDFS, if Hadoop 3.4's S3A allows it; otherwise this needs an `hdfs` type. Queues come from a second application-settings file (`capacity-scheduler.xml`).
5. **`manager: kubernetes`.** Needs the [k3s plan](completed/K3S.md)'s phase 1, and its phase 4 for images; [section 5](completed/K3S.md#5-what-the-spark-plan-gets) there describes the shape:
   - No master or worker VMs: a `spark_driver` with `manager: kubernetes` and `cluster:` naming a host that offers `kubernetes-api` (a k3s first server).
   - The `spark` namespace and RBAC are shipped by the k3s server.
   - Drivers run inside the cluster: `--deploy-mode cluster`, which PySpark supports on Kubernetes, or a Connect server pod. No routing from pods back to a VM is needed.
   - Images are built from the pin's `pkgs.spark` and pushed to gitea.

## 6. Out of scope

- The Spark history server, which would need event logs on S3 or a shared disk. It's an easy follow-up after phase 3.
- High availability for the master (ZooKeeper, or recovery to a filesystem).
- Classic drivers on other networks, and unmanaged classic drivers on isolated networks: only Connect is supported for those.
- Spark through a gRPC proxy route.
- Creating Garage keys and buckets automatically (decision 9).
- Notebooks, which are the [Jupyter plan](completed/JUPYTER.md)'s.
