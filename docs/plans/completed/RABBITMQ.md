# Plan: RabbitMQ

A new host type, `rabbitmq`, runs [RabbitMQ](https://www.rabbitmq.com/) (`pkgs.rabbitmq-server`), a message broker for AMQP 0-9-1 and 1.0, and with plugins MQTT, STOMP and streams. It works as one node, or as a cluster of peers.

It sits beside `nats`. Use nats for lightweight subjects and JetStream. Use RabbitMQ when an application speaks AMQP, or needs RabbitMQ's routing (exchanges, bindings, dead-lettering) or quorum queues.

## Progress

Done (2026-12-25): every phase is built and was checked live, in [NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#progress)'s M8. Each story was committed and pushed on its own.

Settled while building:
  - **Node names** (1.2): `rabbit@<address>` with long names, not `rabbit@<name>.<domain>` (decision 2). RabbitMQ keeps a node's data under its name, so the name must hold from the first deploy, and on the VM the host's own name resolves to loopback. Phase 2's `cluster_formation.classic_config.nodes` lists the same names. epmd and distribution listen on the address, closed in the firewall until phase 2 opens them to the cluster's nodes by source (F2).
  - **The cookie** (1.2): a root (`+`) `ExecStartPre` copies it from its root-only file into the data folder each start, as the folder is also made again there once the data disk is mounted. Root's own `~/.erlang.cookie` lets `rabbitmqctl` in.
  - **Definitions** (1.2): salted SHA-256 hashes (`rabbit_password_hashing_sha256`), the salt derived from the user and password so the file only changes with a password; loaded at boot through `LoadCredential`, imported after each switch, and users it doesn't list deleted. The app user has no management tag, so the deploy's message check uses the admin through the management API, and checks the app user's password with `rabbitmqctl authenticate_user`.

  - **Rolling deploys** (2.2): the wait before a switch is on the nodes that have joined (`cluster_status`'s `disk_nodes`), not the file's, so a new cluster's first deploys don't wait for nodes that don't exist yet. Feature flags go on in `configure.yml` once `cluster_status` shows every file node running with one `rabbitmq_version`: on a move, that's the last node's deploy. This is the finalisation shape Kafka's feature level reuses.
  - **Removing nodes** (2.3): `forget_cluster_node` in 4.2 shrinks what's left itself, but the hook shrinks quorum queues and streams first, explicitly, so a failure there stops before the node is forgotten. It runs on the first node, so a node that's off can still go, and it needs the node stopped, so the hook stops it first if the VM answers.
  - **Declared users and vhosts** (3.1): the app user stays whatever `users` lists, since consumers already use it (and 3.4's contract offers it). Decision 4 removes vhosts the file doesn't list; the role does that only for empty ones, and stops with the names of any that have queues unless `-e rabbitmq_drop_vhosts=true`, as a typo in the file shouldn't delete messages.
  - **Plugins** (3.2): `web_mqtt` and `web_stomp` need `mqtt` and `stomp` listed too: RabbitMQ would otherwise start those itself, listening on every interface on their defaults, outside the firewall's list and the port checks. The web plugins' plain listener goes off with `<plugin>.tcp.listener = none`, which 4.2.9's schemas have. A stream's clients are sent to `stream.advertised_host`, the node's DNS name, since the host's own name is loopback on the VM.

  - **The contract** (3.4): `offers.yml` gained what RabbitMQ needed, generically: `tls_port` (clients use the TLS port with an OpenBao PKI, the plain one otherwise or when it's 0), a login `from: cluster` (the first node's secrets, whichever node is named) with `users:` (a named declared user instead of the app user, its password at `<first node>-users`, checked against the first node's `users`), `when_listed` (mqtt and stomp only while the cluster's `plugins` list them), and `default: true` (naming only the host means `amqp`). `nixlab.amqp(name, vhost="/")` connects by address: the node's certificate has its address, so TLS needs no DNS.

3.5, live on the same network, after 3.4 (2026-12-25), with test-mq's MQTT over TLS (8883) and its management UI forwarded to the workstation only:
  - **A second vhost** (3.1's declared user): `shop-app`, declared on `shop`, worked there and was refused on `/` (3.4's cell, above).
  - **MQTT over TLS** (3.2): from the workstation through the router's forward, with the network's root CA, as the app user: TLS 1.3, a QoS 1 publish came back to the subscriber. A wrong password and an anonymous client were refused; the system's CAs alone failed the certificate check; plain MQTT (1883) isn't forwarded and timed out. Each deploy's plugin check passed with `mqtt` on.
  - **Hand-made users and vhosts** (3.1): a user `handmade` and an empty vhost made through the management API were removed by the next deploy, which named them. A vhost with a queue stopped the deploy, naming it; with `-e rabbitmq_drop_vhosts=true` it was removed.
  - `verify-network` passed. The network was destroyed, bridge included, and its files, secrets and the destroy's OpenBao backup deleted.

  Fixed there, in 3.1: `rabbitmqctl list_queues --formatter json` prints an empty list on two lines, so the check for queues compared text that never matched, and called every vhost full; the output is now parsed (`rabbitmq_with_queues`). And the removal's message says "vhost" for one.

3.4, live on the test network (2026-12-25): test-router, test-vault (the PKI), test-mq (vhost `shop` with the declared user `shop-app`, the `mqtt` plugin) and test-jupyter, whose `data` kernel has `pika` and connections to test-mq as the app user and as `shop-app`. The cell ran in the kernel's Python, in a unit with a dynamic user and the connections' logins, as a user's server has them:
  - `nixlab.connections()` gave both; `nixlab.amqp()` was `amqps://…@10.9.0.21:5671/%2F`, checked against the network's CA. It declared a quorum queue, published and got `hello from jupyter` back.
  - `shop-app` on `shop` published and got its message; on `/` it was refused (access denied), and it can't see `/`'s queue from `shop`.
  - `verify-network` passed once test-router had been redeployed for its certificate (the network's first deploy makes the router before its OpenBao).

3.3, live on the test network (2026-12-25): test-router, test-ldap (lldap 0.6) and test-mq, AMQP and the management UI forwarded to the workstation. Checked first, with `ldapsearch` from test-mq: RabbitMQ's `in_group` is a base-scope search of the group's entry for `(member=<user's DN>)`. Bound as themselves, a member found its group, and a user outside it found nothing (lldap shows a user only its own groups), so the lookups work over the user's own bind (`other_bind = as_user`), and the plan's bind password isn't needed. A search account in `lldap_strict_readonly` gave the same answers. Then, with `auth: ldap` and the group, from the workstation with `pika`:
  - carol, in the group, logged in to `/`, declared a quorum queue, published and got her message back; dave, outside it, was refused (access denied); carol with a wrong password was refused (authentication).
  - With `management_group` the same group, `/api/whoami` as carol gave `management`, not an internal user; dave got 401.
  - With `vhost: shop`: carol declared a queue on `shop` and was refused on `/`; without `management_group`, the UI refused her.
  - The deploy's own checks passed each time, the app user's password among them: the internal backend comes first.

  Fixed while doing it, in 3.2's plugin check: `rabbitmq-diagnostics listeners` and `rabbitmq-plugins list` give `{listeners: [...]}` and `{plugins: [...]}` in JSON; plugins start a little after the node, so the listing waits up to a minute for them; and the check's own variable had the name of a result registered earlier, which outranks it.

  The network was destroyed, bridge included, and its files and secrets deleted.

2.4, live on the test network (2026-12-25): test-router, test-vault (the network's PKI and secrets), and test-mq-1 to test-mq-3, test-mq-2 and test-mq-3 joining test-mq-1, each node's AMQPS forwarded to the workstation on its own router port. A publisher on the workstation sent numbered messages with publisher confirms to the quorum queue `r24`, moving to the next node when its connection closed. Checked:
  - The first deploy formed the cluster: three disk nodes running 4.2.9, every feature flag on, Khepri the metadata store, the queue's three members voters.
  - **Rolling deploys.** A new application setting on every node, then `deploy-network`: test-mq-1, test-mq-2 and test-mq-3 restarted in turn about two minutes apart, each after its wait, which passed without retrying. The publisher lost its node three times and kept publishing; the longest time without a confirmed publish was 1.1 s. A second run with another value: 17,990 confirmed, every one in the queue afterwards, and 2 more there that had been sent as a node shut down, never confirmed.
  - **A node powered off.** test-mq-2 stopped hard from Proxmox: writes went on through test-mq-1. Deploying test-mq-3 then waited 5 minutes and stopped before switching, naming `rabbit@10.9.0.22`. Started again, test-mq-2 rejoined and caught up the queue's log.
  - **Removing a node.** `destroy-host` on test-mq-3 refused (two nodes would be left); with `-e force=true` it shrank test-mq-3 out of the queue, stopped it, had test-mq-1 forget it, and deleted the VM. The queue went on with two members and the publisher didn't notice.
  - **Adding it back.** `deploy-host` made a new test-mq-3, which joined as it started but wasn't in the queue's members; `rabbitmq-queues grow rabbit@10.9.0.23 all` made it a voter at the others' commit index. Documented in the role's README.
  - A second `deploy-network` changed only what every deploy changes, and `verify-network` passed. The network was destroyed, bridge included, and its files, secrets, OpenBao files and backup deleted.

  Found:
  - `destroy-host` revokes a host's read token, and only its network's OpenBao deploy makes another, so a node put back with `deploy-host` alone has none until then. The README says to put a node back with `deploy-network`. A RabbitMQ node doesn't use that token (joining nodes get the first node's secrets through the deploy), so nothing broke; it's the platform's behaviour for every type.

1.5, live on the test network (2026-12-25): test-router, test-vault (the network's PKI and secrets), test-proxy, and test-mq with 5671 forwarded to the workstation only and the management UI as an external route `rabbit`. Checked:
  - Every host deployed, test-mq's own checks passing (running, listeners, the app user's password, a message through the management API). A second run changed only what every deploy changes, and the network's checks passed.
  - From the workstation, `pika` over AMQPS through the router's forward, checking the certificate against the network's root CA: a message to a quorum queue and back. With the system's CAs alone it was refused.
  - The management UI through the router's 443 and the proxy: 200, after the fix below.
  - `vm_memory_high_watermark.relative: 0.5` reached the node (`rabbitmqctl environment`). `lots` stopped it; the deploy rolled back, named the key, and the node ran again with 0.5.
  - The network was destroyed, bridge included, and its files, secrets, OpenBao files and backup deleted.

  Fixed while doing it:
  - The proxy only spoke plain HTTP to its backends, and the management UI serves HTTPS where the network has a PKI, so the route gave 502. A route now knows when its backend serves the port with its own certificate (`backend_tls`, from `_serves_tls`), and Caddy connects with `https://`, checking the backend's name against the system's roots.

- [x] Phase 1: one node
- [x] Phase 2: clusters
- [x] Phase 3: users, vhosts and plugins

## 1. Target

```yaml
hosts:
  - name: mq-1
    type: rabbitmq
    data_disk: {size_gb: 20, storage: local-lvm}   # /var/lib/rabbitmq: metadata, quorum queues, streams
    settings:
      # All optional; these are the defaults.
      port: 5672               # AMQP, plain; 0 turns it off
      tls_port: 5671           # AMQPS, with the network's PKI certificate, where it has one
      management: {enabled: true, port: 15672}
      prometheus: {enabled: true, port: 15692}
      plugins: []              # phase 3: mqtt, stomp, stream, web_mqtt, shovel, federation
    proxy:
      - {name: rabbit, port: 15672}   # the management UI

  - name: mq-2                 # phase 2: a peer that joins mq-1's cluster
    type: rabbitmq
    data_disk: {size_gb: 20, storage: local-lvm}
    settings:
      join: mq-1
  - name: mq-3
    type: rabbitmq
    data_disk: {size_gb: 20, storage: local-lvm}
    settings:
      join: mq-1
```

A cluster is named by its first node, the one without `join:`. Cluster-wide settings (`plugins`, and the `users` and `vhosts` of phase 3) sit on the first node, and the others follow it.

## 2. What exists and what has to change

### What nixpkgs gives (nixos-26.05, `cf9d2fb`)

| Piece | What's there | Consequence |
|---|---|---|
| `pkgs.rabbitmq-server` | 4.2.9 | RabbitMQ 4: classic mirrored queues are gone. Replicated queues are quorum queues or streams, and both need a majority of nodes up. |
| `services.rabbitmq` | `listenAddress`, `port`, `dataDir`, `configItems` (free-form `rabbitmq.conf` keys), `config` (advanced.config, Erlang terms), `plugins`, `pluginDirs`, `managementPlugin.{enable,port}`, `unsafeCookie` | `configItems` is the application-settings option, as `services.postgresql.settings` is postgres's. The old `cookie` option was removed for putting the cookie in the store. `unsafeCookie` still does, so the role writes `.erlang.cookie` itself, root-only, from the host's secrets (decision 3). The module sets logs to stdout (the journal) and `listeners.tcp.1` with `mkDefault`. |

### The project

| Area | Change |
|---|---|
| `plugins/filter/network_config.py` | `HOST_TYPES` and `DATA_DISK_TYPES` get `rabbitmq`, and so does `SECRET_TYPES`. Plus `check_rabbitmq` ([Validation](#validation)) and a `host_relations` edge from each joining node to the first node. |
| `networks/schema/rabbitmq.json` | Ports, management, prometheus, plugins, `join`. In phase 3 also `users` and `vhosts`, with `x-advanced: true` on the rarely changed ones. |
| `roles/rabbitmq/` | README, defaults, `files/configuration.nix`, `templates/rabbitmq.nix.j2`, the four task files, `secrets.yaml` and `env.example`, `app-settings.yml`. It's one role for single nodes and cluster members alike (decision 1). |
| TLS | Where the network has a PKI, `nixos_base`'s certificate tasks issue the node a certificate for its names. `ssl_options.*` points at it, and listeners come up on `tls_port` and, for management, on HTTPS. Without a PKI, only the plain ports are open. |
| Application settings | `option: services.rabbitmq.configItems`, `depth: 1`. `rabbitmq.conf` is flat `dotted.key = value`, so each key is one entry, dots and all. [Reserved keys](#reserved-application-settings). |
| Catalogue | RabbitMQ's keys are defined by cuttlefish schema files in the package (`priv/schema/*.schema`, one per plugin). `scripts/app-settings-keys rabbitmq` reads their `mapping` names, so unknown keys are warned about with the closest known one, as for gitea and postgres (story 1.3). |
| Health check | `nixos_base_app_settings_health: http://127.0.0.1:<prometheus port>/metrics` when prometheus is on (no login, answers 200 once the node is up), else `tcp://127.0.0.1:<port>`. |
| Monitoring | Nothing new: a monitoring host's `settings.scrape` naming `mq-1:15692` is already detected as a relationship. The README shows the scrape job, and Grafana's RabbitMQ dashboards work with it. |
| UI | Nothing type-specific to build: the palette and forms come from the schema. Check it in the headless harness. |

### Ports

| Port | Setting | Open to |
|---|---|---|
| 5672 AMQP | `port` (0 = off) | the network, plus `expose:`/`reach:` |
| 5671 AMQPS | `tls_port` | the network, plus `expose:`/`reach:` |
| 15672 management (HTTP/HTTPS) | `management.port` | the network and the proxy |
| 15692 Prometheus | `prometheus.port` | the network |
| 4369 epmd, 25672 distribution (`port` + 20000) | worked out by the role | the cluster's nodes only (phase 2); loopback only on a single node |
| 5552 / 5551 streams, 1883 / 8883 MQTT, 61613 / 61614 STOMP, 15675 Web MQTT | per plugin, phase 3 | the network, plus `expose:`/`reach:`; only when the plugin is on |

The CLI tools (`rabbitmqctl`) open a short-lived port in 35672–35682 while they run. The role binds them to loopback with `RABBITMQ_CTL_DIST_PORT_MIN`/`MAX` and the distribution's `inet_dist_use_interface` where that works for local CLI use. Story 1.2 confirms that `verify-network` doesn't see them.

### Validation

`check_rabbitmq` refuses:

- a `join:` that isn't a `rabbitmq` host without `join:` on the same network;
- a node in another zone than its first node. Erlang distribution needs every node to reach every other on 4369 and 25672, and to resolve their names;
- a cluster's nodes on different template releases (decision 6);
- a cluster-wide setting on a joining node;
- `port: 0` with no TLS listener: the node would take no AMQP clients;
- two ports of one node that are the same, including a plugin's;
- in phase 3: a user naming a vhost not in `vhosts`, a permission that isn't a valid regex, or a reserved user name (`guest`, and the role's admin).

It warns:

- when a cluster has two nodes. Quorum queues and streams need a majority, so a two-node cluster stops accepting writes to them when either node is down. One node, or three or more, is the intent;
- when plain AMQP (5672) is reachable from outside the network, through `expose:` or a transit or upstream `reach:`. Passwords cross the wire in clear; `tls_port` is the one to open;
- when management is exposed without `from:`.

### Reserved application settings

What the role or the module works out, with `use:` naming the setting to change instead:

- `listeners.*`, `management.tcp.*`, `management.ssl.*`, `prometheus.tcp.*`, `prometheus.ssl.*`, and the plugins' listeners (`mqtt.listeners.*`, `stomp.listeners.*`, `stream.listeners.*`, `web_mqtt.*.port`);
- `ssl_options.*`;
- `cluster_formation.*`, `cluster_name`;
- `default_user`, `default_pass`, `default_vhost`, `default_permissions.*`, `default_user_tags.*`, `loopback_users.*`;
- `load_definitions`, `definitions.*`;
- `auth_backends.*`, `auth_ldap.*` (the role sets them if LDAP comes later);
- `log.file*`, `log.dir`.

Left open, because people tune them: `vm_memory_high_watermark.*`, `disk_free_limit.*`, `heartbeat`, `channel_max`, `frame_max`, `consumer_timeout`, `default_queue_type`, `quorum_queue.*`, `queue_leader_locator`, `collect_statistics_interval`, `log.console.level`, `max_message_size`.

`advanced.config` (the module's `config`) isn't taken. Erlang terms don't fit the checker's values, and anything that needs it is the role's to add.

## 3. Decisions

1. **One type, not a server/peer split.** Unlike Spark and k3s, every RabbitMQ node runs the same daemon on the same ports with the same settings. The only difference is whether it joins another. Recommended: **one `rabbitmq` type with `join:`**, the way garage's nodes are all one type.

2. **How a cluster forms.** Recommended: **classic peer discovery (`cluster_formation.classic_config.nodes`) listing every node of the cluster**, with node names `rabbit@<name>.<domain>` (long names, resolved by the router's DNS, or `.home.arpa` on a home network). A node with data from another cluster refuses to join, and the deploy stops and says so. It never resets a node's data by itself. RabbitMQ 4.2's metadata store (Khepri or Mnesia, whichever 4.2.9 defaults to) is left at its default. Story 2.1 records which one it is: **Khepri** (found in 2.4: the `khepri_db` feature flag is on in a new 4.2.9 cluster, and `rabbit_khepri:is_enabled()` is true).

3. **Secrets.** In `secrets.yaml`, made on the first deploy:
   - `RABBITMQ_ERLANG_COOKIE` (`generate: password`, 64): written to `/var/lib/rabbitmq/.erlang.cookie`, mode 0400, owned by `rabbitmq`, before the switch. Never in the store, so `unsafeCookie` stays unset.
   - `RABBITMQ_ADMIN_USER` (`default: admin`), `RABBITMQ_ADMIN_PASSWORD`: the management login, tagged `administrator`.
   - `RABBITMQ_USER` (`default: app`), `RABBITMQ_PASSWORD`: one application user on `/`, as nats has.

   Joining nodes use the first node's cookie and users, read with `host_secrets_name` as `gitea_runner` does ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), story 1). A cluster is on one network, so nothing crosses one. Clients on other networks get their login into their own store by hand. `guest` is deleted (it only works from localhost anyway).

4. **How users get applied.** Recommended: **a definitions file**: users with password hashes, plus vhosts and permissions (phase 3). `prepare.yml` writes it root-only outside the store, and `configure.yml` imports it after the switch with `rabbitmqctl import_definitions`. RabbitMQ also loads it at boot (`load_definitions`). Importing only adds and updates, so the role then deletes users and vhosts it doesn't list. The role owns them, the way the postgres role owns its roles. A user made by hand in the management UI goes on the next deploy. The README says so, and the deploy names what it removes.

5. **Deploying a cluster safely.** `deploy-network` deploys in parallel, and restarting two of three nodes at once loses quorum. Recommended: **cluster members deploy one at a time, and each waits before restarting**. It waits until `rabbitmq-diagnostics check_if_node_is_quorum_critical` passes and the other nodes report running. Joining nodes already depend on the first node through their edge. The others are serialised in the same way, as a chain. A deploy that would take a quorum-critical node down stops, unless `-e force=true`.

6. **Same release across a cluster.** RabbitMQ allows mixing versions only one minor apart during a rolling upgrade, and gates newer features behind feature flags. Recommended: **refuse mixed template releases in a cluster**, and move the whole cluster one node at a time (decision 5). After every node is on the new release, the deploy enables the new stable feature flags (`rabbitmqctl enable_feature_flag all`) and says which.

7. **TLS and plain AMQP.** Recommended: **both on by default on a network with a PKI, plain only without one**, and the warning above when plain AMQP leaves the network. Turning plain off (`port: 0`) is one setting. Client certificates (mutual TLS) are out of scope.

## 4. Phases

Each story is committed and pushed when done. `scripts/run-tests.sh` passes after every one. The live stories use a copy of `networks/examples/test.yaml` and destroy it afterwards. Never use agent-developer or VMs 301–310.

### Phase 1: one node

- **1.1 Registration, schema, validation.** `HOST_TYPES`, `DATA_DISK_TYPES`, `SECRET_TYPES`, `networks/schema/rabbitmq.json`, and the single-node rules of `check_rabbitmq`. A stub in `scripts/check-eval/eval.yaml` (with a data disk) and `facts.yml`, and the types-with-secrets lists in `playbooks/destroy-host.yaml` and `ui/web/src/Secrets.tsx`. Tests in a new `tests/test_rabbitmq.py`, plus `tests/test_host_secrets_made.py`'s `SPEC_TYPES`.
- **1.2 The role.**
  - `services.rabbitmq` on the host's address, with `dataDir` on the data disk (`RequiresMountsFor`), and management and prometheus per settings.
  - The cookie and definitions written root-only before the switch (decisions 3 and 4), and `guest` deleted.
  - TLS listeners from the network's certificate.
  - The firewall, with epmd and distribution on loopback only.
  - `ports.yml`, confirming nothing else listens.
  - `verify.yml`: `rabbitmq-diagnostics check_running` and `check_port_connectivity`; through the management API, publish a message to a `nixlab-verify` queue as the app user and get it back; the admin login works; `guest` doesn't exist.
- **1.3 Application settings.** `app-settings.yml` with the reserved list above. The catalogue: `scripts/app-settings-keys rabbitmq` reads the package's cuttlefish schemas and writes `roles/rabbitmq/app-settings-keys.<release>.json`, run for every template's release. The health check. `tests/test_app_settings.py`'s `MoreTypes`, and its lists of types with application settings.
- **1.4 Docs.** The role's README: what it runs, settings, secrets and logins, TLS, connecting (Python `pika` and the management UI), application settings, monitoring's scrape job, and a Files table. Also the root `README.md` (host types, Services), `networks/README.md` (`type` and `data_disk` rows), `secrets/README.md`, `roles/README.md` and `docs/ARCHITECTURE.md`.
- **1.5 Live.**
  - One node on the test network. Deploy twice; the second run changes nothing important. `verify-network`.
  - From the workstation through `expose:` of 5671 with `from:`: publish and consume with `pika` over TLS, checking the certificate against the network's CA.
  - The management UI through the proxy.
  - Change `vm_memory_high_watermark.relative` and redeploy. Then a bad value: the rollback happens.

### Phase 2: clusters

- **2.1 Joining.**
  - `join:`, its validation and the two-node warning.
  - The joining nodes' cookie and users from the first node (decision 3; [HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), story 1, built here if no other plan has yet).
  - `cluster_formation.classic_config.nodes`, long names, and epmd and distribution opened between the cluster's nodes only.
  - `verify.yml` checks `cluster_status` lists exactly the file's nodes, all running.
  - Record the metadata store in use (decision 2).
- **2.2 Deploying one at a time.** The chain of deploy edges and the quorum-critical wait (decision 5). `deploy-network` on a cluster restarts one node at a time, and a quorum queue keeps accepting publishes throughout. Feature flags after a release move (decision 6).
- **2.3 Removing nodes.**
  - `destroy-host` on a joining node: first `rabbitmq-queues shrink` it out of its quorum queues and streams, then `rabbitmqctl forget_cluster_node` from a remaining node.
  - It refuses the first node while others still name it, unless `-e force=true`.
  - It refuses a removal that would leave a two-node cluster, unless `-e force=true`.
- **2.4 Docs and live.**
  - Three nodes.
  - A quorum queue with a publisher running while: `deploy-network` restarts the nodes one at a time; one node is powered off (writes continue); `destroy-host` removes a joining node (the queue shrinks and stays writable).
  - Add the node back, and `rabbitmq-queues grow` puts it back in the queue's members. Document that last step.

### Phase 3: users, vhosts and plugins

- **3.1 Declared users and vhosts.**
  - On the first node: `vhosts: [name, …]`, and `users: [{name, vhost, configure, write, read, tags}]`.
  - Each user's password is at `<network>/<first node>-users` (`RABBITMQ_USER_<NAME>_PASSWORD`), made on the first deploy from a spec built from `users` ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), story 2, built here if no other plan has yet, with an `openbao-ops` review).
  - The definitions file gains them. The phase 1 app user stays as the default when `users` is empty.
- **3.2 Plugins.** `plugins:` from an allowed list: `mqtt`, `stomp`, `stream`, `web_mqtt`, `web_stomp`, `shovel`, `federation`. Each one turns on its listeners and ports (settings with schema defaults, TLS variants where the network has a PKI), `ports.yml` and the firewall. `verify.yml` checks each enabled plugin is running and listening.
- **3.3 LDAP login (optional).** `auth: ldap` with `ldap: {host}` on the first node, naming a host that offers `ldap`, uses `rabbitmq_auth_backend_ldap` against it, with the address and `base_dn` from its contract ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)): a `host_relations` edge, the bind password in secrets, and the internal backend kept for the admin and declared users. Skip it if lldap's LDAP doesn't give RabbitMQ the group lookups it needs; that is the first thing to check.
- **3.4 The `amqp` contract.** `offers.yml`: `amqp` (the TLS port where there's a PKI), plus `mqtt` and `stomp` when those plugins are on, with the app login and declared users as logins ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)). Any consumer can then name a RabbitMQ host. If [Jupyter's](JUPYTER.md) `nixlab` module has no `amqp()` helper yet, add one, giving a `pika` URL over TLS with the network's CA. The app login comes from the first node on the same network, or a `hand:` key from another ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md)). Tests, and a cell that publishes and gets a message.
- **3.5 Docs and live.** A second vhost with its own user, which can't see the first vhost's queues. MQTT over TLS through `expose:` from the workstation. A user added by hand in the UI is removed by the next deploy, which names it.

## 5. Out of scope

- Mutual TLS (client certificates) and OAuth 2.
- `advanced.config`.
- Federation or shovels between clusters on different networks, beyond turning the plugins on: each link is application config, set through the management UI or definitions by hand.
- Automatic backups of definitions or messages. Definitions come from the file. Message durability is the cluster's job, and RabbitMQ has no consistent online backup.
- A RabbitMQ operator on the k3s cluster ([K3S.md](K3S.md)). This type runs on VMs.
