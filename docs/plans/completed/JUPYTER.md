# Plan: Jupyter notebooks

A new host type, `jupyter`, runs [JupyterHub](https://jupyterhub.readthedocs.io/) with JupyterLab: notebooks for several users, each with their own server and home directory. Its kernels are declared in the network file and built from the pin, so every user gets the same packages and nothing drifts on the VM.

The hub is useful on its own, for Python against the network's postgres, garage, nats, [RabbitMQ](RABBITMQ.md) or [Kafka](KAFKA.md). It is also the [Spark plan](../SPARK.md)'s notebook: a kernel with `spark:` is a Spark Connect client of a `spark_driver` with `connect:` on. A notebook is therefore never a Spark driver itself (Spark plan, decision 7).

## Progress

Done (2026-12-25): phases 1 to 3 are built and were checked live, the Spark kernel (2.2) included, in [NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#progress)'s M3, M4 and M7. Each story was committed and pushed on its own.

2.3's Spark checks, live on the test network (2026-12-25): test-router, test-vault (the network's PKI and secrets), test-proxy, the Spark master test-spark, the worker test-spark-w1, the Connect driver test-connect (the default `auth: token`, behind TLS) and test-jupyter with a `spark` kernel (`spark: {connect: test-connect}`). Checked:
  - Every host deployed; the hub's deploy ran a count in the `spark` kernel (1000, Spark 4.0.1).
  - Through the hub's API, a `spark` kernel in the local user's server ran a notebook cell, `SparkSession.builder.getOrCreate()` with no arguments and a `groupBy` count: `Row(k=0, count=14286)` from 4.0.1. That went through the kernel's launcher, the token from `LoadCredential` and TLS to Caddy. The master listed the `Spark Connect server` application running, and its own UI showed the jobs, the last `SUCCEEDED`.
  - With `spark-connect` stopped on test-connect, a cell retried for about 10 minutes, PySpark's own default, then failed with `RETRIES_EXCEEDED`; the hub's API answered throughout. The README says how to fail sooner.
  - `verify-network` passed once the router was redeployed (it had gone before test-vault had its PKI, as a first deploy of a network with its own OpenBao does). The network was destroyed and its files deleted.

Not checked here: 2.3's LDAP checks were done in 3.4.

3.4 (with 2.3's LDAP checks), live on the test networks (2026-12-24): F6's networks, with test-ldap, test-garage and test-jupyter on `test` (LDAP logins for group `jupyter`, `local_users: [alice]`, limits of 1G, 1 CPU and 10m idle, a `data` kernel connected to test-garage and, at first, to `test2.test2-nats`). Checked:
  - The connection to test2-nats stopped the first deploy before anything changed, naming CONN_TEST2_TEST2_NATS_USER and _PASSWORD and where they are (H3). Copying them is a person's job, so that connection was then dropped.
  - `deploy-network` on both networks, twice: everything `ok`, the second run changing only what every deploy changes; `verify-network` passed.
  - Logins through the proxy: an lldap user in group `jupyter` logged in; one outside it, and a wrong password, got 403; hubadmin and alice logged in with PAM.
  - Two users' servers ran as different dynamic users, each with its own home; systemd mounts each home id-mapped, so on disk the files are `nobody`'s and inside the server the user's, and `/var/lib/private` is root's only. Writing a file through a user's server worked.
  - The server's unit had its limits (`MemoryMax` 1 GB, one CPU) and the connection's login (`nixlab_test_garage.json`); with them, the `data` kernel's Python listed garage's buckets through `nixlab.s3()`.
  - With `idle: 1m`, a server stopped itself a minute after its last activity.
  - F7: from test2-web, across the gateway, `notebooks.test.home.arpa` and `web.test.home.arpa` resolved to test's proxy and answered.
  - The networks were destroyed, and their files and secrets deleted.

  Fixed while doing it:
  - The `ldap` role's `LLDAP_FORCE_LDAP_USER_PASS_RESET=true` made lldap 0.6.3 reset the admin password and stop; it's `always` now, which resets it and goes on. Not this plan's role, but it kept any ldap host from starting on the pin.
  - The hub's secrets spec is worked out before including host_secrets: include_role's vars are evaluated in host_secrets' context, where `role_path` is host_secrets'.
  - The limits check's `when:` gave a string where Ansible wants a boolean.
  - A hand key's hint says `secrets/<network>/<host>.env` for a network without OpenBao, and `bao kv get` only with one.

1.6, live on the test networks (2026-12-24): F6's `test`, `test2` and `test-tgw`, with test-jupyter (VM 904) on `test` behind an external route `notebooks`, with two kernels, `data` and `plots`. Checked:
  - `deploy-network` on `test`, twice: every host `ok`, and the second run changed only what every deploy changes. `verify-network` passed on both networks, the proxy's check of the `notebooks` route included.
  - From the workstation, through the router's 443 and the proxy, over HTTPS with the proxy's CA: `/hub/health` answered; a wrong password got 403; the local user logged in and spawned a server; JupyterLab loaded; a kernel of each kind started; a terminal opened; the server stopped through the hub's API. Kernels' execution wasn't checked over WebSockets from here; the deploy runs each kernel's Python on the VM.
  - `seaborn` added to `plots` was importable in that kernel after a redeploy. A package that isn't in python3Packages stopped the deploy with "kernel plots lists no-such-package, which isn't in python3Packages", and the VM's system didn't change.
  - Application settings (`Spawner.http_timeout`, `JupyterHub.shutdown_on_logout`) applied; `JupyterHub.log_level: NOPE` failed the health check and was rolled back, the hub healthy again.
  - From test2-web, across the gateway: `test-proxy.test.home.arpa` resolved and the hub answered by the proxy's address, but `notebooks.test.home.arpa` didn't resolve. So F7 is needed ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md)).
  - The networks were destroyed, bridges included, and their files and secrets deleted.

  Fixed while doing it:
  - Users' homes: the data disk's root, `/var/lib/private`, was 0755, and systemd starts no dynamic user under a folder that isn't 0700. A `jupyter-homes` unit sets it after every mount, before the hub.
  - A server could only start once: with a dynamic user, systemd leaves `/run/<unit>` as a dangling link when it stops, and the spawner fails on it. A `pre_spawn_hook` removes it. JupyterHub 5.4 also answers 500 to a slow or failed spawn through the API, so the deploy's check accepts that and waits for the server instead.
  - Kernels: `python` and `python3` are jupyter_client's names for its own Python, so a kernel called `python` was never used; validation refuses both, and the default kernel is `data`. JupyterLab's own `python3` kernel is hidden (`allowed_kernelspecs`), and the first declared kernel is the default.
  - The deploy's kernel check reads `JUPYTER_PATH` from the hub's configuration (the spawner passes it in an environment file, not the unit's `Environment`), and a failed server check reports the server's journal.
  - Not this plan's, seen on test-web's first deploy: the webserver's `logrotate-checkconf` can fail its first switch (`stat of /var/log/nginx/*.log failed: Permission denied`) while nginx is creating its log folder. It passes on the next run. The schema takes only what phase 1 builds (`port`, `admins`, kernels' `name`, `display_name` and `packages`); `auth`, `ldap`, `limits` and kernels' `spark` and `connections` come with their stories. Whether `admins` names users that exist is checked by the deploy, which knows the local user's name.

- [x] Phase 1: one hub, a local user, declared kernels
- [x] Phase 2: LDAP login and Spark
- [x] Phase 3: connections to other hosts, limits, more local users

## 1. Target

```yaml
hosts:
  - name: jupyter
    type: jupyter
    data_disk: {size_gb: 50, storage: local-lvm}   # users' home directories
    settings:
      # All optional except kernels' contents; these are the defaults.
      port: 8000
      auth: local                 # phase 2: ldap
      # ldap: {host: ldap, group: jupyter}          # phase 2
      admins: []                  # extra admin users; the local user is always one
      kernels:
        - name: python
          display_name: Python 3
          packages: [numpy, pandas, matplotlib, requests]
        - name: spark             # phase 2
          display_name: PySpark (Connect)
          packages: [pandas, pyarrow, matplotlib]
          spark: {connect: spark-connect}   # a spark_driver with connect:
        - name: data              # phase 3
          display_name: Data
          packages: [pandas, sqlalchemy, psycopg, confluent-kafka, pika, boto3]
          connections: [postgres, garage, {host: kafka-1, user: analytics}]   # any host offering a known service
      limits: {memory: 4G, cpus: 2, idle: 1h}   # phase 3, per user
    proxy:
      - {name: notebooks, port: 8000}           # the only way in: HTTPS from the network's PKI
```

## 2. What exists and what has to change

### What nixpkgs gives (nixos-26.05, `cf9d2fb`)

| Piece | What's there | Consequence |
|---|---|---|
| `services.jupyterhub` | `authentication` (default `jupyterhub.auth.PAMAuthenticator`), `spawner` (default `systemdspawner.SystemdSpawner`), `extraConfig` (Python, in the store), `jupyterhubEnv`, `jupyterlabEnv`, `kernels`, `host`, `port`, `stateDirectory` | `kernels` is a set of kernel specs, which the role builds from `settings.kernels`. `extraConfig` is in the store, so it holds no secrets (decision 5). The hub makes its cookie secret and proxy token itself in its state directory. |
| Packages | JupyterHub 5.4.6, JupyterLab 4.5.7; `jupyterhub-systemdspawner`, `jupyterhub-ldapauthenticator`, `oauthenticator`, `jupyterhub-tmpauthenticator` | LDAP login needs nothing packaged. SystemdSpawner runs each user's server as its own systemd unit, which gives limits (`mem_limit`, `cpu_limit`), its own credentials (`LoadCredential`), and dynamic users for LDAP accounts with no local user (decision 3). |
| `python3Packages.pyspark` | 4.1.1, newer than `pkgs.spark` 4.0.1 | Not used. Spark kernels take PySpark at their cluster's version from the Spark plan's story 2.3 (its decision 10). |

### The project

| Area | Change |
|---|---|
| `plugins/filter/network_config.py` | `HOST_TYPES`, `DATA_DISK_TYPES` and `SECRET_TYPES` get `jupyter`. Plus `check_jupyter` ([Validation](#validation)) and `host_relations` edges: to its `ldap` host (phase 2), to each kernel's `spark.connect` driver (phase 2), and to each host in its kernels' `connections` (phase 3). Each edge has the port, so `uses:` checks and the `reach:` hint work. |
| `networks/schema/jupyter.json` | `port`, `auth`, `ldap`, `admins`, `kernels` (an array of objects: `name`, `display_name`, `packages`, `spark`, `connections`), `limits`. |
| `roles/jupyter/` | README, defaults, `files/configuration.nix`, `templates/jupyter.nix.j2` (the hub, the kernels, the spawner), the four task files, `secrets.yaml` and `env.example`, `app-settings.yml`. |
| Kernels | One Python environment per kernel: `python3.withPackages (ps: [ ps.ipykernel ] ++ <packages>)`, plus PySpark at the cluster's version for `spark:`, plus a small `nixlab` module for `connections:` (phase 3). Package names are attributes of the pin's `python3Packages`. A wrong name fails the NixOS build, which happens before anything on the VM changes. The deploy rewrites Nix's "attribute missing" error into one naming the kernel and the package (story 1.3). |
| Application settings | JupyterHub's configuration is traitlets (`c.<Class>.<trait> = value`). So `option: nixlab.jupyterhub.settings` at `depth: 2`, a section per class and a key per trait, written into `extraConfig` as `c.<Class>.<trait> = <JSON value>`. Catalogue: `jupyterhub --help-all` lists every configurable class and trait, so `scripts/app-settings-keys jupyter` can make one (story 1.4). [Reserved keys](#reserved-application-settings). |
| Health check | `http://127.0.0.1:<port>/hub/health`, which answers 200 without a login. |
| UI | Nothing type-specific to build: the palette and forms come from the schema. Check the kernels array's form, a list of objects, in the headless harness; it's the first type with one this deep. |

### Ports

| Port | What | Open to |
|---|---|---|
| `port`, 8000 | the hub's proxy (configurable-http-proxy): every user's page | the network's proxy only (decision 6) |
| 8081 | the hub's API | loopback |
| ephemeral | each user's single-user server | loopback: SystemdSpawner's default `127.0.0.1`, which `ports.yml` doesn't count |

### Validation

`check_jupyter` refuses:

- a kernel name used twice, a name that isn't a valid kernel directory name (letters, digits, `-`, `_`), or a kernel with no `packages` list;
- `spark.connect` naming a host that doesn't offer `spark-connect`, or one whose cluster is on a different template release (Spark plan, decision 10). Validation checks the service, never the target's type ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles));
- `auth: ldap` without `ldap.host`, or naming a host that doesn't offer `ldap`;
- a `connections:` entry naming a host that offers no service the `nixlab` module has a helper for (phase 3: `postgresql`, `nats`, `s3`; `amqp` and `kafka` come with the RabbitMQ and Kafka plans' contracts, R3.4 and Q3.4), or a host offering several without `service:`;
- an `expose:` of `port`. It's plain HTTP carrying passwords, so the way in from outside is an external `proxy:` route (decision 6);
- `admins:` with `auth: local` naming anyone but the local user, until phase 3 adds more local users.

It warns:

- when the host has no `proxy:` route, since then no one can reach it;
- when LDAP or a Connect server is on another network. Plain LDAP's passwords and Spark Connect's traffic cross the transit gateway or upstream in clear. Both are allowed: only secrets in the store stay in their network;
- when a kernel's packages include `pyspark`: the kernel gets the cluster's PySpark from `spark:`, and the pin's is a different version.

### Reserved application settings

What the role works out, with `use:` naming the setting to change instead:

- `JupyterHub`: `bind_url`, `ip`, `port`, `hub_ip`, `hub_port`, `hub_bind_url`, `authenticator_class`, `spawner_class`, `cookie_secret*`, `proxy_auth_token`, `db_url`, `services`, `load_roles`;
- `Authenticator`: `allowed_users`, `admin_users`, `enable_auth_state`;
- every trait of `PAMAuthenticator` and `LDAPAuthenticator`;
- `SystemdSpawner`: `dynamic_users`, `unit_extra_properties`, `mem_limit`, `cpu_limit`, `user_workingdir`, `default_shell`;
- `Spawner`: `ip`, `port`, `cmd`, `environment`;
- `ConfigurableHTTPProxy`: everything.

Left open, because people tune them: `Spawner.default_url` (such as `/lab`), `Spawner.http_timeout`, `Spawner.start_timeout`, `JupyterHub.shutdown_on_logout`, `JupyterHub.template_vars`, `JupyterHub.allow_named_servers`, `JupyterHub.named_server_limit_per_user`, `Authenticator.auto_login`.

## 3. Decisions

1. **JupyterHub, not single-user Jupyter.** nixpkgs also has `services.jupyter`, one server with one password. Recommended: **JupyterHub from the start**, even for one person. Several users, LDAP, per-user limits and per-user credentials all need it, and moving from one to the other later would change where notebooks live.

2. **Kernels belong to the project.** Recommended: **kernels are declared in `settings.kernels` and built from the pin**. A package that's missing is a network-file change. `pip install --user` in a notebook still works (it goes into the user's home), but the README calls it unsupported: it isn't rebuilt, isn't the same for other users, and can shadow a kernel's packages. Per-user virtualenv kernels are out of scope.

3. **Users and their homes.** Every user's server is a SystemdSpawner unit with `dynamic_users = True`, with its home as the unit's `StateDirectory` under `/var/lib/private`, on the data disk.
   - **LDAP users** need no local account: systemd makes a dynamic one.
   - **The local user** (phase 1) is a real NixOS user, because PAM logs it in. systemd then runs the unit as that existing user instead of a dynamic one.

   Recommended: **this one scheme for both**, so phase 2 changes only the login and not where homes live. Story 1.2 confirms that a static user and `dynamic_users` work together. If they don't, local users get `SystemdSpawner.user_workingdir` on the data disk instead.

4. **Login.** Recommended:
   - **Phase 1: PAM with one local user** from fixed secrets (`JUPYTER_USER`, `default: admin`, and `JUPYTER_PASSWORD`). The password reaches NixOS as `hashedPasswordFile`, written root-only by `prepare.yml`.
   - *As built (2.1): no search account. jupyterhub-ldapauthenticator 2.0.2 checks groups over the user's own connection, so the group is a `search_filter` on the user's own `memberOf` instead, which lldap gives every user to read. No secret is added.*
   - **Phase 2: LDAPAuthenticator** against the network's `ldap` host. Users bind as themselves (`bind_dn_template` under lldap's `ou=people`). A group (`ldap.group`) limits who may log in. Checking it needs a search account, `JUPYTER_LDAP_BIND_PASSWORD`, which the README says to create in lldap with that password. The local user stays, so the hub can still be used when LDAP is down.

5. **Credentials in notebooks.** Kernels run as the user, and `extraConfig` and kernel specs are in the store. Recommended: **systemd credentials**. The root-only files that `prepare.yml` writes are passed to each user's server unit with `LoadCredential` (SystemdSpawner's `unit_extra_properties`), and reach the kernel through `$CREDENTIALS_DIRECTORY`. The `nixlab` module reads them from there (phase 3), and so does a Spark Connect token (Spark plan, decision 6). Credentials are the target's shared application login, the same for every notebook user. Where they come from depends on the target's network ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md)):
   - **On the hub's network,** they're read from the target with `host_secrets_name` (story 1).
   - **On another network,** they're `hand:` keys in the hub's own secrets, which someone fills in once (story 3). The connection itself still crosses networks through `reach:` and the transit tables.

   Per-user logins on postgres, Kafka or RabbitMQ are out of scope.

6. **Only through the proxy.** The hub's port is plain HTTP and carries passwords. Recommended: **open it only to the network's proxy**, refuse `expose:` of it, and reach it from outside through an external `proxy:` route, with the network's PKI certificate. WebSockets go through Caddy as they are. Story 1.2 checks the terminal and the kernel channels.

   From another network, the way in is a transit or upstream `reach:` to the proxy on 443, or an external route through the router's forward. One gap to check (story 1.6): a reaching network's router answers DNS for the reached *host's* names (`proxy.lab.home.arpa`), and maybe not for its *route* names (`notebooks.lab.home.arpa`). If it doesn't, the router's DNS also answers for the proxy's route names whenever the proxy is reached. That's a router change, shared by every proxied service reached across networks.

7. **Who can be an admin.** Recommended: **the local user always, plus `admins:`**. JupyterHub admins can open any user's server, and so read their notebooks, so the README says so beside the setting.

## 4. Phases

Each story is committed and pushed when done. `scripts/run-tests.sh` passes after every one. The live stories use a copy of `networks/examples/test.yaml` and destroy it afterwards. Never use agent-developer or VMs 301–310.

### Phase 1: one hub, a local user, declared kernels

- **1.1 Registration, schema, validation.** `HOST_TYPES`, `DATA_DISK_TYPES`, `SECRET_TYPES`, and `networks/schema/jupyter.json`. The rules of `check_jupyter` that don't need phases 2–3. A stub in `scripts/check-eval/eval.yaml` (with a data disk and one kernel) and `facts.yml`, and the types-with-secrets lists in `playbooks/destroy-host.yaml` and `ui/web/src/Secrets.tsx`. Tests in a new `tests/test_jupyter.py`, plus `tests/test_host_secrets_made.py`'s `SPEC_TYPES`.
- **1.2 The role.**
  - `services.jupyterhub` on the host's address and `port`, with PAM and the local user (decision 4), SystemdSpawner with dynamic users and homes on the data disk (decision 3, checked here), and `jupyterlabEnv` for the users' servers.
  - The firewall opens `port` to the proxy's address only (decision 6). `ports.yml`.
  - `verify.yml`, as the local user through the hub's REST API: log in, start the server, run `1 + 1` in each kernel with a one-cell notebook (`jupyter nbconvert --execute`, as that user), and stop the server. An unknown user is refused.
  - Through the proxy route: the hub page answers, and a kernel's WebSocket connects.
- **1.3 Kernels.** `settings.kernels` becomes `services.jupyterhub.kernels`, one environment each, with `display_name`. Rewrite a missing package's Nix error into the kernel's and package's names. A test renders the template for two kernels and evaluates it (`NIXLAB_TEST_NIX=1`). `scripts/check-eval.sh jupyter`.
- **1.4 Application settings.** `nixlab.jupyterhub.settings` declared in the template and written as `c.<Class>.<trait>` lines, with `app-settings.yml`'s reserved list. The catalogue from `jupyterhub --help-all` for every template's release. The health check. `tests/test_app_settings.py`'s `MoreTypes` and its lists of types.
- **1.5 Docs.** The role's README: what it runs, logging in, admins (decision 7), kernels and how to add a package, what `pip --user` means (decision 2), where homes live and what destroying the host or its disk does to them, application settings, and a Files table. Also the root `README.md` (host types, Services), `networks/README.md` (`type` and `data_disk` rows), `secrets/README.md`, `roles/README.md` and `docs/ARCHITECTURE.md`.
- **1.6 Live.**
  - The hub on the test network, behind its proxy. Deploy twice; the second run changes nothing important. `verify-network`.
  - From the workstation: log in, open JupyterLab, run a cell in each kernel, and use a terminal.
  - Add a package to a kernel and redeploy: it's importable without a restart of the user's server, after a kernel restart.
  - A wrong package name stops the deploy with the kernel's name and changes nothing.
  - Set `Spawner.default_url` and redeploy. Then a bad value: the rollback happens.
  - From a host on another test network attached through a transit gateway, with a `reach:` to the proxy on 443: `notebooks.<domain>` resolves and the hub opens (decision 6's DNS gap).

### Phase 2: LDAP login and Spark

- **2.1 LDAP login.** `auth: ldap` and `ldap: {host, group}`: LDAPAuthenticator with `bind_dn_template` and the group check through the search account (decision 4), and an edge to the host with the port from its `ldap` contract (`base_dn` comes from there too, [NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)). `verify.yml` logs in as a test LDAP user the README says to create, starts their server as a dynamic user, and checks the home is on the data disk. Users outside the group are refused, and the local user still works.
- **2.2 A Spark Connect kernel.**
  - `spark: {connect: <driver>}`: the kernel gets PySpark at the cluster's version (Spark plan, story 2.3) and `SPARK_REMOTE=sc://<driver's name>:<port>` in its environment. So `SparkSession.builder.getOrCreate()` connects without arguments.
  - A Connect token, if the Spark plan's decision 6 adds one, comes through `LoadCredential` (decision 5).
  - The edge to the driver, and the `reach:` hint when it's on another network. Connect is one port, so a transit or upstream `reach:` is enough. A token, if there is one, is read from the driver on the same network, or is a `hand:` key otherwise ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), stories 1 and 3).
  - `verify.yml` runs `spark.range(1000).count()` in that kernel.
  - This needs the Spark plan's phase 2.
- **2.3 Docs and live.**
  - LDAP users log in. Two of them have separate homes, and neither can read the other's.
  - A notebook in the Spark kernel runs a DataFrame job on the test network's Spark cluster, and the job shows in the master's UI.
  - Stopping the Connect server gives the notebook a clear connection error, and the hub stays up.

### Phase 3: connections to other hosts, limits, more local users

- **3.1 Connections.**
  - `connections: [<host> or {host, service, user}, …]` on a kernel. For each one, `service_endpoint` ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)) gives the address, port, TLS and CA, and the login. The kernel gets them as environment variables, with the credentials through `LoadCredential` (decision 5). The role never reads the target's settings or key names.
  - A `nixlab` Python module in the kernel turns them into clients' arguments: one helper per **service**, not per type. `nixlab.postgresql()` gives a SQLAlchemy URL, `nixlab.nats()` a URL and login, and `nixlab.s3()` `boto3` arguments for any S3 host. `nixlab.amqp()` and `nixlab.kafka()` come with R3.4 and Q3.4.
  - Each needs the target role's application login: read from the target on the hub's network, or a `hand:` key in the hub's secrets for a target on another network, with the stop message naming where the value is ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), stories 1 and 3).
  - The edges and `reach:` hints, and tests for each kind.
- **3.2 Limits and idle servers.** `limits: {memory, cpus, idle}` become SystemdSpawner's `mem_limit` and `cpu_limit`. Idle servers are stopped after `idle` by `jupyterhub-idle-culler` as a hub service; check the pin has it, else package it. `verify.yml` checks a user's unit has the limits.
- **3.3 More local users.** `local_users: [name, …]` for hubs without LDAP. Each one's password is at `<network>/<hub>-users`, generated per user ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), story 2). `admins:` may then name them.
- **3.4 Docs and live.**
  - A `data` kernel reads a postgres table, produces and consumes on Kafka, and writes an object to garage, all through `nixlab`, with no credentials in the notebook.
  - A user's server is stopped after the idle time, and a cell that allocates past the memory limit kills the kernel and not the hub.

## 5. Out of scope

- Classic Spark drivers inside notebooks. That would mean driver port ranges on the hub, and executors connecting back to every user's kernel. It could come later by reusing `spark_driver`'s template, if Connect proves too limited.
- JupyterHub on the k3s cluster (Zero to JupyterHub, [K3S.md](K3S.md)). This type runs on a VM.
- R, Julia and Scala kernels. `kernels` could take a `language` later; the Nix for them is different.
- Per-user virtualenv kernels, and conda.
- Per-user logins on the hosts in `connections`.
- GPUs, real-time collaboration, nbgrader.
- Backups of users' homes beyond the data disk's own: the README says what destroying the host does.
