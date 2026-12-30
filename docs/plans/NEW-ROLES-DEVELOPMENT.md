# Development plan: the new host types

The order to build [K3S.md](completed/K3S.md), [JUPYTER.md](completed/JUPYTER.md), [SPARK.md](SPARK.md), [RABBITMQ.md](completed/RABBITMQ.md) and [KAFKA.md](completed/KAFKA.md) in, and the pieces they share. Each shared piece is built once, just before the first story that needs it, so the second type to use it only reuses it.

Story IDs are the plans' own: **K** k3s, **J** Jupyter, **S** Spark, **R** RabbitMQ, **Q** Kafka, **H** [HOST-SECRETS-SHARING.md](completed/HOST-SECRETS-SHARING.md), **F** the shared foundations below. Each story is committed and pushed when done, and `scripts/run-tests.sh` passes after every one. Never use agent-developer or VMs 301–310.

## Progress

- [x] M1 k3s, one server and agents (F1, F2, F3, H1, F9)
  - [x] F1 the cluster model: `CLUSTER_RULES`, `check_clusters`, `host_cluster`, `cluster_addresses`, `cluster` edges ([tests/test_clusters.py](../../tests/test_clusters.py))
  - [x] K1.1 k3s types, schemas and validation ([tests/test_k3s.py](../../tests/test_k3s.py)); the roles refuse to deploy until K1.2 and K1.3
  - [x] F2 ports open only to some sources: `nixos_base_source_firewall`, `tasks_from: source-firewall`, `source_firewall_lines` ([tests/test_source_firewall.py](../../tests/test_source_firewall.py))
  - [x] F3 family roles: `roles/k3s_common/` rendered by each k3s role and by check-eval
  - [x] K1.2 a single k3s server: `plugins/filter/k3s.py`, `roles/k3s_common/templates/k3s.nix.j2`, the server's tasks and application settings. Evaluates against both templates' nixpkgs; the listening ports are checked live in K1.6
  - [x] H1 reading another host's secrets: `host_secrets_readers`, `host_secrets`' `tasks_from: readers`, docs ([tests/test_host_secrets_sharing.py](../../tests/test_host_secrets_sharing.py))
  - [x] K1.3 k3s agents: join with the first server's agent token and check themselves with their own node credentials. The pod-to-pod check across nodes is part of K1.6's live test
  - [x] K1.4 API access: `playbooks/k3s-kubeconfig.yaml`, `k3s_api_address`, `k3s_kubeconfig`
  - [x] K1.5 docs: the roles' READMEs, `networks/README.md` (Clusters), `secrets/README.md`, `roles/README.md`, the root README and `docs/ARCHITECTURE.md`
  - [x] K1.6 live on the test network: see [K3S.md](completed/K3S.md#progress). Fixed there: node names from the network file, the readiness check's quoting, and a failed switch with new application settings now rolls back
  - [x] F9 the running host name: `switch.yml` sets the kernel's name from `/etc/hostname` after every switch (NixOS only reads it at boot: no DHCP or cloud-init is involved), and `network_verify` warns about a wrong one ([tests/test_running_hostname.py](../../tests/test_running_hostname.py)). Checked live with K2.4's test network: every fresh clone ran under its own name
- [x] M2 k3s, high availability (F4, F5)
  - [x] F4 one node at a time: `rolling` in `CLUSTER_RULES` and `rolling` edges, `safe-to-restart.yml` before every switch ([tests/test_clusters.py](../../tests/test_clusters.py))
  - [x] K2.1 joining servers: etcd with more than one server (or `cluster_init`), the first server's tokens, etcd's ports between servers, `safe-to-restart.yml` waiting for the other etcd members, the members checked against the file
  - [x] K2.2 agents keep every server: nothing to build; checked live in K2.4
  - [x] F5 before a node is destroyed: `before-destroy.yml` and the first-node refusal in `destroy-host` ([tests/test_clusters.py](../../tests/test_clusters.py))
  - [x] K2.3 removing k3s nodes: drained and deleted from Kubernetes on the first server (`roles/k3s_common/tasks/before-destroy.yml`)
  - [x] K2.4 live: rolling deploys, failover with the first server off, the restart refused without quorum, removal and rejoin ([K3S.md](completed/K3S.md#progress))
- [x] M3 Jupyter, one hub (F6, F7)
  - [x] J1.1 the jupyter type, its schema (kernels as a list of objects, which the UI's forms already handle, as monitoring's scrape) and validation ([tests/test_jupyter.py](../../tests/test_jupyter.py)); the role refuses to deploy until J1.2
  - [x] J1.2 the role: JupyterHub with PAM for the local user (a system user with no shell, denied over SSH, password set by `chpasswd` after the switch), SystemdSpawner's dynamic users with homes on the data disk, the port open to the proxy only, a user's server started and each kernel run through the hub's API. The pinned SystemdSpawner names a dynamic user after its unit, so local and LDAP users get the same kind of home (decision 3). Checked live in J1.6
  - [x] J1.3 kernels: from `settings.kernels`, and a missing package's build error names the kernel (a `throw` in the template, so no rewriting is needed); evaluated against the pin (`NIXLAB_TEST_NIX=1`, `tests/test_jupyter.py`)
  - [x] J1.4 application settings: `roles/jupyter/app-settings.yml` (`nixlab.jupyterhub.settings`, depth 2, read from JSON when the hub starts). No catalogue: `jupyterhub --help-all` leaves out SystemdSpawner's and the authenticators' traits, so it would warn about valid keys
  - [x] J1.5 docs: the role's README (kernels, what the deploy does, application settings, homes), the root README, and the rows J1.1 added
  - [x] F6 the test pair: `networks/examples/test-transit/` (test, test2 and the gateway test-tgw), validated together by `tests/test_network_config.py`. It showed validation didn't know a proxy listens on 443 and 80, so a `reach:` to one warned; it does now
  - [x] J1.6 live with F6's networks: see [JUPYTER.md](completed/JUPYTER.md#progress). Fixed there: homes' folder mode, restarting a server, Jupyter's own kernel names. F7 is needed: route names don't resolve from another network
  - [x] F7 route names across networks: a router answers for a reached proxy's route names, the external ones across a transit gateway (not NATed; internal routes take only their own network), every one from an upstream (masqueraded into the upstream's subnet). A data change in the inventory; the router's template already writes every name ([tests/test_route_names.py](../../tests/test_route_names.py)). Checked live with J3.4: from test2, test's external route names resolved and answered
- [x] M4 Jupyter, LDAP, limits, connections (F8, H2, H3)
  - [x] F8 service contracts: `offers.yml` for postgres, nats, garage and ldap, `service_endpoint`, `SERVICE_USES` with validation by service and `service` edges ([tests/test_services.py](../../tests/test_services.py)), and [tests/test_role_coupling.py](../../tests/test_role_coupling.py)
  - [x] J2.1 LDAP logins: `auth: ldap` with `ldap: {host, group}`, the host found by its `ldap` contract (the first `SERVICE_USES` consumer). Users bind as themselves and the group is a `search_filter` on their own `memberOf`, so the plan's search account isn't needed (jupyterhub-ldapauthenticator 2.0.2 checks groups on the user's own connection anyway). The local user goes to PAM through a small subclass. Checked live in J2.3
  - [x] J3.2 limits: `limits: {memory, cpus, idle}` as SystemdSpawner's limits and, for idle, jupyter_server's own culling (`shutdown_no_activity_timeout`, `cull_idle_timeout`): the pin has no `jupyterhub-idle-culler`, and this needs nothing more. Checked live in J3.4
  - [x] H2 secrets per declared entry: `host_secrets_key` and `host_secrets_entries_spec`; a role passes the spec with `host_secrets_name: <host>-users`. No change to `host_secrets` was needed, as hoped (checked by running the role, `tests/test_host_secrets_sharing.py`); nothing touches OpenBao's requests or policies
  - [x] J3.3 more local users: `local_users`, their passwords made per user at `<host>-users` (H2's first user), set with `chpasswd` like the local user's, and logged in with PAM, LDAP or not. Checked live in J3.4
  - [x] H3 `hand:` keys: never made, and `host_secrets` stops before anything changes, naming each missing one and where its value is (`host_secrets_hand_missing`)
  - [x] J3.1 connections: kernels' `connections: [{host, service, user}]` to hosts offering postgresql, nats or s3, by contract (`plugins/filter/jupyter.py`); logins read from the target on the hub's network or `hand:` keys from another, loaded into users' servers with `LoadCredential`; the `nixlab` module gives `postgresql()`, `s3()` and `nats()`. Checked live in J3.4
  - [x] J3.4 live, with J2.3's LDAP checks and F7's: see [JUPYTER.md](completed/JUPYTER.md#progress). Fixed there: the ldap role's lldap reset (`always`), the hub's secrets spec evaluated in its own role, a boolean `when:`, hand-key hints without OpenBao
- [x] M5 k3s, ingress, registry, images
  - [x] K3.1 Traefik on fixed NodePorts: `ingress: {enabled, http_node_port, https_node_port}` on the first server (off by default, cluster-wide), a `HelmChartConfig` in `services.k3s.manifests`, the ports in the firewall of nodes that run pods. Validation now knows a setting's nested `*_port`s, so a proxy route to the ingress port doesn't warn. Checked live in K3.5
  - [x] K3.2 proxy routes to the ingress: docs (one route per app, as the proxy has no wildcards; the `Ingress` matches `<route>.<domain>`, which Caddy passes on as the `Host`). The validation came with K3.1. Checked live in K3.5
  - [x] K3.3 `node_ports` on the first server (cluster-wide): opened on nodes that run pods, validated (range, repeats, the ingress's), and known ports for `expose:`. Checked live in K3.5
  - [x] K3.4 pods reaching out: validation warns when a cluster's nodes have different `reach:` entries; docs on how pod traffic looks to routers. Checked live in K3.5
  - [x] K3.5 live: Traefik on its NodePorts, an app through the proxy by name, a NodePort through the router, pods on both nodes reaching another network ([K3S.md](completed/K3S.md#progress)). Fixed there: manifests under the data disk's mount, and a webserver's port 80 for validation
  - [x] K4.1 the gitea registry: gitea's `oci-registry` contract (`service_endpoint` now also gives a host's proxy routes, and `tls: pki_on_home`), `registry: {host, private}` on the first server, `registries.yaml` on every node (the route's HTTPS name, gitea's own, or plain HTTP; the proxy's CA where needed), a private registry's login as `hand:` keys. Checked live in K4.4
  - [x] K4.2 images built in gitea: [docs/examples/k3s-image](../examples/k3s-image/) (a flake with `dockerTools` on the project's nixpkgs pin, which a test keeps equal to `flake.lock`, and a workflow for a runner's Nix container pushing with `skopeo`). Checked live in K4.4
  - [x] K4.3 storage: local-path on the data disk is k3s's own default; the first server's deploy checks it's the default StorageClass, and the README says what a node-local volume means. Checked live in K4.4
  - [x] K4.4 live: the example's workflow built and pushed the image, the cluster pulled it from gitea through the proxy's route, and a volume survived its pod being replaced ([K3S.md](completed/K3S.md#progress)). Fixed there: the proxy ordered before a service reached under its CA, and the example's workflow
- [x] M6 Spark, standalone, Connect, S3
  - [x] S1.1 types, schemas, validation: `spark_master`, `spark_worker` (with a data disk) and `spark_driver`; the master's cluster rule (workers and drivers attach with `cluster:`; `manager`, `version` and `s3` cluster-wide; a Connect driver may leave the master's zone, as `same_zone` can now be a function); `check_spark` (port ranges that meet on a host, a worker's `memory`, no worker, several drivers without a share of the cores, read from application settings); `spark_port_ranges`. Only the master is in `SECRET_TYPES`: workers and drivers read its secret, as k3s agents do. Skeleton roles refuse to deploy
  - [x] S1.2 `roles/spark_common` (F3: `spark.nix.j2` from the `spark_node` filter, `nixlab.spark.settings` into a `spark-defaults.conf` confDir, the cluster's ports by source (F2), the UIs to the network) and `spark_master` (bound to its address, REST off, a reverse proxy with a route, the secret by `EnvironmentFile`, waits for `ALIVE`, health check on `/json/`, application settings). Decisions 3 and 5 settled ([SPARK.md](SPARK.md#progress)); executors' ports and the shuffle service moved to the master; reserved application settings can be patterns (`match:`). Evaluates on both templates
  - [x] S1.3 `spark_worker`: pointed at its master, its work folder and `spark.local.dir` on the data disk (`RequiresMountsFor`, and tmpfiles again once mounted), `cores` and `memory`, the master's secret read on the same network (H1, through `spark_common`'s shared tasks), the cluster's executor ports and shuffle service, a wait for the master to list it `ALIVE`, a health check on its UI, application settings
  - [x] S1.4 `spark_driver`, classic, and the master's `driver:` block: `pyspark`, `spark-submit`, `spark-shell` and `spark-sql` reading a client `spark-defaults.conf` with the secret (a driver insists on `spark.authenticate.secret` in its own configuration; made at boot, outside the store, for the `spark` group), the driver port ranges open to the workers, a small job run as `spark` that must come back and show up on the master, application settings
  - [x] S1.5 docs: the three roles' and `spark_common`'s READMEs, the root README's host types, a Spark example under networks/README.md's Clusters, secrets/README.md, roles/README.md, docs/ARCHITECTURE.md
  - [x] S1.6 live: a master with a `driver:` block, two workers and a driver host; two applications at once with a core each, an application setting and a rolled-back bad one, the master's UI through the proxy with its worker links ([SPARK.md](SPARK.md#progress)). Fixed there: the check job's path, and the check waiting for an alive worker
  - [x] S2.1 Spark Connect on driver hosts: `connect: {port, auth}`, `spark-connect.service` with the client configuration; `auth: token` (the default with an OpenBao PKI) behind Caddy with TLS and the host's certificate, the host's own `SPARK_CONNECT_TOKEN`; `none` plain. `offers.yml`'s `spark-connect`, for which contracts gained dotted settings, `plain_when` and extras `from: cluster`. Refused on Spark 3.5. Decision 6 settled ([SPARK.md](SPARK.md#progress)). The check-eval network has an OpenBao PKI now, so TLS paths evaluate
  - [x] S2.2 reaching Connect from elsewhere: a classic driver can't be `expose:`d; a Connect port forwarded without `from:` warns; a DMZ Connect driver gets a warning listing the `reach:` entries it needs (the master's port, every worker's executor ports); Spark hosts' known ports are their ranges; a driver uses its cluster's workers (CLUSTER_RULES' `member_uses`, edges that don't order deploys). `network_verify` knows the Connect port from `listen_ports` (S2.1)
  - [x] S2.3 PySpark at the cluster's version: `modules/pyspark-client.nix` (`pyspark-client` at each Connect version's release, on the pin's Python packages), on every VM beside `common.nix`; the driver's deploy runs a count over its own Connect server with it. A Connect server counts as a driver in the cores warning. A test keeps each release on its Spark version (and, with `NIXLAB_TEST_NIX`, equal to the pin's)
  - [x] S2.4 live: a Connect driver in the DMZ (`auth: none`) and one with a token behind TLS, each forwarded to the workstation only; `pyspark-client==4.0.1` from the workstation counted over both, and a wrong token was refused ([SPARK.md](SPARK.md#progress)). Fixed there: the Connect unit's path, and the master's UI port in the DMZ `reach:` list
  - [x] S3.1 S3 settings: the master's `s3: {host | endpoint, bucket, region, path_style}`, checked (one of host or endpoint, a bucket name, an endpoint URL, a host that offers s3 by contract); the master's service use of the host (edge, `uses:` and `reach:` hints), and a warning for each worker and driver without `reach:` to a host on another network; `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY` as the master's `hand:` keys, read by the rest; `spark_node`'s `s3` (endpoint from the contract, region from its extras)
  - [x] S3.2 the S3A connector: `hadoop-aws` and the AWS SDK bundle it was built against (fetched by hash; the pin's lean Hadoop leaves it out) on drivers' and executors' classpaths on every host; endpoint, region and path style as role keys, the key in the client configuration at boot; the S3A keys reserved; a driver's check job writes and reads a Parquet file under `s3a://<bucket>/nixlab-verify/`. Evaluates on both templates
  - [x] S3.3 live: a garage's key made by hand and stored in the master's OpenBao entry; a driver's job wrote and read Parquet on `s3a://` by `host:`, then by `endpoint:` ([SPARK.md](SPARK.md#progress)). Fixed there: a `when:` on a driver host without Connect, and workers no longer hold the S3 key
- [x] M7 Jupyter's Spark kernel
  - [x] J2.2 a Spark Connect kernel: `spark: {connect}` is a connection to `spark-connect` (edge, `reach:` hint, the driver's token read on the same network or a `hand:` key, through `LoadCredential`); the kernel has `pyspark-client` at the cluster's version, `SPARK_REMOTE`, and a launcher that hands PySpark the token; validation refuses another release than the cluster's and a host that doesn't offer `spark-connect` (offers gained `when_set`), and warns about `pyspark` in packages; the deploy runs a count in each Spark kernel, reported when the cluster doesn't answer. Evaluates on both templates
  - [x] J2.3's Spark checks live: a notebook cell in a `spark` kernel ran a DataFrame job on the test cluster through a token and TLS, the job on the cluster's UI; with the Connect server stopped, the cell failed with `RETRIES_EXCEEDED` after PySpark's 10 minutes and the hub stayed up ([JUPYTER.md](completed/JUPYTER.md#progress))
- [x] M8 RabbitMQ
  - [x] R1.1 registration, schema, validation: `rabbitmq` (a data disk, secrets: the Erlang cookie, the admin login, an app user); the schema has phase 1's ports, TLS port, management and Prometheus (`join` with R2.1, `plugins` with R3.2); `check_rabbitmq` refuses a node without an AMQP listener (TLS only with an OpenBao PKI) and ports that clash, Erlang's 4369 and 25672 included, and warns about plain AMQP forwarded out or reached from another network, and the management UI forwarded without `from:`. The role is a skeleton that refuses to deploy
  - [x] R1.2 the role: `services.rabbitmq` on its address with its data on the data disk, the node `rabbit@<address>` with long names, the Erlang cookie and a definitions file (hashed users) root-only outside the store, users it doesn't list deleted, AMQPS and HTTPS management with the host's certificate where there's a PKI, epmd and distribution closed in the firewall; the deploy checks the node, its listeners, the app user's password, and a message through the management API; health check on Prometheus's `/metrics`. Evaluates on both templates
  - [x] R1.3 application settings: `nixlab.rabbitmq.settings` into `configItems` as text (that option takes only strings), the reserved keys as patterns, a catalogue per release from the package's cuttlefish schemas (`scripts/app-settings-keys rabbitmq`: 886 keys in 4.2.9, 1087 in 4.3.1), whose `$name` segments the flat check now takes as any one segment
  - [x] R1.4 docs: the role's README (what runs, settings, secrets and logins, TLS, connecting with `pika` and the management UI, the scrape job, application settings, Files), the root README, and the lists of types
  - [x] R1.5 live: one node with its own OpenBao's PKI; `pika` over AMQPS from the workstation, checked against the network's CA; the management UI through the proxy; an application setting and a rolled-back bad one ([RABBITMQ.md](completed/RABBITMQ.md#progress)). Fixed there: the proxy reaches a backend that serves its port over TLS (`backend_tls`)
  - [x] R2.1 joining: `join:` through the cluster model (F1: same network, zone and release, the edge to the first node, the two-node warning), the first node's cookie and users read by the others (H1), peer discovery (`classic_config`) listing every node's `rabbit@<address>`, epmd and distribution open to the cluster's nodes only (F2); each deploy checks the running nodes are the file's, and stops without resetting a node that has other data. Checked live in R2.4
  - [x] R2.2 one at a time: `rolling: "peers"` chains the nodes' deploys; `safe-to-restart.yml` waits until every joined node runs and `rabbitmq-queues check_if_node_is_quorum_critical` passes, and stops unless `-e force=true`; once every node in the file runs one version (after a release move), the deploy enables the stable feature flags that are off and names them. Checked live in R2.4
  - [x] R2.3 removing nodes: `before-destroy.yml` (F5) shrinks the node out of its quorum queues and streams from the first node, stops it if it answers, and has the first node `forget_cluster_node` it; it refuses a removal leaving two nodes, and F5 the first node while others join it, both unless `-e force=true`. Checked live in R2.4
  - [x] R2.4 docs and live: three nodes with a publisher on a quorum queue throughout: a rolling `deploy-network` (one node at a time, at most 1.1 s without a confirmed publish, no confirmed message lost), a node powered off (writes went on; a deploy of another node waited, then refused), `destroy-host` of a joining node (refused, then forced: shrunk, forgotten, the queue writable), and the node added back with `rabbitmq-queues grow`; Khepri is the metadata store ([RABBITMQ.md](completed/RABBITMQ.md#progress))
  - [x] R3.1 declared users and vhosts: `vhosts:` and `users: [{name, vhost, configure, write, read, tags}]` on the first node (cluster-wide), validated (names, the vhost, the permissions' regular expressions, tags, keys that would clash); each password at `<first node>-users` from H2's spec, read by the joining nodes; the definitions gain them, the app user stays; users the file doesn't list are removed and named, and vhosts too when empty, a vhost with queues stopping the deploy unless `-e rabbitmq_drop_vhosts=true`. Checked live in R3.5
  - [x] R3.2 plugins: `plugins:` from `mqtt`, `stomp`, `stream`, `web_mqtt`, `web_stomp`, `shovel`, `federation` on the first node (cluster-wide, with their management pages); each node's `{port, tls_port}` per plugin (TLS with the PKI, 0 for off), on its address and in its firewall, `ports.yml` and the port checks; no anonymous MQTT; streams advertise the node's DNS name; the web plugins need their base plugin; a proxy route to a web plugin's TLS port uses HTTPS; their keys reserved from application settings; each deploy checks every plugin runs and listens. Checked live in R3.5
  - [x] R3.3 LDAP logins: checked first, live, that lldap gives RabbitMQ its group lookups over the user's own bind (a member sees its group, a non-member sees nothing), so no search account or bind password; `auth: ldap` with `ldap: {host, group, vhost, management_group}` on the first node, through the `ldap` contract (an edge, the address and `base_dn`); the internal backend first; live on the test network: a member logged in and published, a non-member and a wrong password were refused, the group's vhost only, the management UI by its group ([RABBITMQ.md](completed/RABBITMQ.md#progress)). Fixed there: R3.2's plugin check (the CLI's JSON shapes, plugins starting after the node, a variable a registered one shadowed)
  - [x] R3.4 the `amqp` contract: `roles/rabbitmq/offers.yml` offers `amqp` (the default), and `mqtt` and `stomp` while the cluster runs those plugins, any node by name, the TLS port with a PKI, the app login or a declared user from the first node; F8 gained `tls_port`, `from: cluster` logins with `users:`, `when_listed` and `default`; validation names an undeclared user and a plugin that's off. Jupyter's `nixlab.amqp()` gives a `pika` URL, `amqps://` with the network's CA. Live: a kernel published and got a message over AMQPS, and a declared user kept to its vhost ([RABBITMQ.md](completed/RABBITMQ.md#progress))
  - [x] R3.5 docs and live: MQTT clients in the role's README; live, a declared user on its own vhost refused on `/`, MQTT over TLS from the workstation through `expose:` (wrong password, anonymous and the system's CAs refused), a user and an empty vhost made by hand removed by the next deploy and named, a vhost with a queue refused unless `-e rabbitmq_drop_vhosts=true` ([RABBITMQ.md](completed/RABBITMQ.md#progress)). Fixed there: R3.1's check for a vhost's queues (the CLI's empty list is two lines)
- [x] M9 Kafka
  - [x] Q1.1 registration, schema, validation: `kafka` (a data disk, secrets: the `admin` super user's password and an app user); the schema has phase 1's `roles`, `node_id`, the four ports and `heap` (`join` with Q2.1); `check_kafka` refuses a node alone that isn't both broker and controller, a bad `node_id` or heap, ports that clash, and an `expose:` of any listener but `external_port`, and warns about `external_port` forwarded without `from:` and a node reached from outside without a PKI; `kafka_cluster_id` from the network and first node. The role is a skeleton that refuses to deploy
  - [x] Q1.2 the role, one combined node: `kafka_node` (listeners, advertised addresses, voters, cluster ID, firewall); `services.apache-kafka` with SCRAM-SHA-512 on every listener (SASL_SSL with the PKI's PEM certificate, else SASL_PLAINTEXT), passwords through the file config provider from a systemd credential, the format with the SCRAM users on a new disk, `StandardAuthorizer` with `admin` the super user and the app user on every topic and group; an exposed broker's certificate has the router's address; the deploy checks the quorum, a message out and back as the app user, and refuses a client without a login. Checked on a test network: the deploy's checks, and from the workstation through `EXTERNAL` with `confluent-kafka` (metadata advertising the router's address)
  - [x] Q1.3 application settings: `services.apache-kafka.settings`, flat, with the listeners, roles, IDs, quorum, SASL/SSL, the authorizer, config providers and log dirs reserved, `${provider:...}` values refused, and the role's replication and topic defaults `mkDefault`; a catalogue from the broker configs' documentation (`scripts/app-settings-keys kafka`, both releases); the health check on CLIENT's port. Live: a setting reached `server.properties`, and a value Kafka refuses was rolled back
  - [x] Q1.4 docs: the role's README (what runs, settings, the listeners and what they advertise, TLS, secrets, connecting with the Java tools, kcat and `confluent-kafka`, application settings, files), the root README's host types; the other lists came with Q1.1
  - [x] Q1.5 live: one node on a test network with a PKI, deployed again with only routine changes, `verify-network`; kcat and `confluent-kafka` from the workstation through `EXTERNAL` (the router's address advertised, the certificate checked, a wrong password refused); kcat from another host on the network through `CLIENT` by name ([KAFKA.md](completed/KAFKA.md#progress)). kcat needs librdkafka 2.0 or later for SCRAM against Kafka 4
  - [x] Q2.1 joining: `join:` with `node_id` required and unique, a broker and a controller in each cluster, the shared voter warnings (two, or an even number); joining nodes read the first node's secrets; the file's controllers as static voters, INTERNAL and CONTROLLER open only to the cluster's nodes, replication defaults by broker count; the deploy checks the voters and registered brokers against the file. Found live with three nodes, fixed: CONTROLLER takes PLAIN (SCRAM needs metadata the quorum doesn't have yet), the unit restarts (a broker gives up after a minute without a quorum), the checks wait for a majority and for every broker, each node's message check has its own group ([KAFKA.md](completed/KAFKA.md#progress))
  - [x] Q2.2 separate roles: controller-only and broker-only nodes (what each opens and checks; a broker-only node maps CONTROLLER, found live), the refusal to change a running cluster's controllers without `-e force=true`, and the README's ways to change them. Live: the refusal, and a broker-only node joining the running cluster through `deploy-network`
  - [x] Q2.3 rolling deploys and upgrades: one node at a time (`rolling: peers`), each waiting for a whole, caught-up quorum and no under-replicated partitions, refusing to take a partition's last in-sync replica down; `-e kafka_finalize_upgrade=true` raises `metadata.version` only. Live: four nodes restarted in turn after their waits ([KAFKA.md](completed/KAFKA.md#progress))
  - [x] Q2.4 external access for a cluster: every broker's `external_port` exposed, or none; each on its own `wan_port`. Live: a client from the workstation bootstrapped from one forward and reached the leaders of four partitions on four brokers
  - [x] Q2.5 removing a broker: `before-destroy.yml` moves only the partitions with a replica on it (`kafka_reassignment`), waits for the move, stops and unregisters it; refuses a controller, and topics with more replicas than the brokers left, unless `-e force=true`. Live: a controller refused, a broker-only node removed with its partitions moved
  - [x] Q2.6 docs and live: the README's Clusters section (joining, roles, one node at a time, removing a broker, changing the controllers, external access). Live with a producer writing `acks=all` throughout: a rolling deploy of four nodes, a node powered off and back, and a broker-only node added then removed: 158,942 confirmed, all in the topic, no errors ([KAFKA.md](completed/KAFKA.md#progress))
  - [x] Q3.1 declared users and ACLs: `users` and `acls: [{user, resource, name, pattern, operations}]` on the first node, validated (names, the secrets they'd share, operations by resource); passwords at `<first node>-users` from H2's spec; SCRAM credentials set where a login fails, other users and ACLs removed and named; the app user's allow-everything goes once `acls` is set, keeping the deploy's check. Checked live in Q3.5
  - [x] Q3.2 declared topics: `topics: [{name, partitions, replication_factor, config}]` on the first node, validated (names, Kafka's own refused, replicas no more than brokers, config keys and values); the deploy creates, raises partitions and sets configs where they differ, never deletes or lowers, and warns about topics not in the file. Checked live in Q3.5
  - [x] Q3.3 metrics: `prometheus: {enabled, port}` (on, 9404) runs nixpkgs' JMX exporter agent with rules after its Kafka example, on the node's address; its port in the firewall, `ports.yml` and the port checks; the deploy checks it answers; the README's scrape job. Checked live in Q3.5
  - [x] Q3.4 the `kafka` contract: `roles/kafka/offers.yml` (CLIENT, TLS with the PKI, the app login or a declared user from the first node), and F8's `outside:` (an upstream consumer gets EXTERNAL through the router's forward); Jupyter's `nixlab.kafka()`, a `confluent-kafka` configuration. Checked live in Q3.5
  - [x] Q3.5 docs and live: the README's users, ACLs, topics, monitoring and contract sections. Live: a user writing one topic and refused another, a declared topic given more partitions, a hand-made topic warned about and left alone, a hand-made user and ACL removed, a Jupyter cell producing and consuming, the metrics in Grafana ([KAFKA.md](completed/KAFKA.md#progress)). Fixed there: the topic warnings' text
- [x] M10 Spark on k3s ([SPARK.md](SPARK.md#phase-5-executors-on-kubernetes), phase 5)
  - [x] S5.1 settings, contract and validation: `manager`, `version` and `kubernetes: {executor_port, max_executors}` on `spark_driver` (its `cluster` reference takes a `k3s_server` too: `x-host-ref` may be a list, in the forms); `CLUSTER_RULES`' `members_unless` takes a Kubernetes driver out of the Spark cluster model; `kubernetes-api` in `roles/k3s_server/offers.yml` (contracts gained `tls: own`) and the driver's use of it, the edge that deploys the cluster first; `check_spark_kubernetes` (the first server on this network, its zone and release, executor ports clear of k3s's, the Kubernetes settings only with `kubernetes`, Connect's 4.0 from the driver's own `version`); a standalone driver naming a k3s server gets a hint. The role refuses to deploy with `kubernetes` until S5.3 ([tests/test_spark.py](../../tests/test_spark.py), `Kubernetes`)
  - [x] S5.2 what the cluster ships: `k3s_node`'s `spark` (the drivers that name the cluster, the images and executors' ports of a node that runs pods, the first server's manifests); on each such node `services.k3s.images` with `nixlab/spark:<version>` built from the node's own pin (Spark's jars, Python and scripts copied without R, Hadoop's classpath folders only: 1.2 GB with zstd; built by hand on both pins and a PySpark job run in it), and the executors' ports open to the drivers and the cluster's other nodes, in `ports.yml` too; the first server's `nixlab-spark` manifest (namespace, Role, `spark` account, and each driver's `nixlab-<driver>` account, token Secret and binding). The NixOS module never removes a link it stops giving, so the deploy removes stale image links and, with no driver left, the manifest; it restarts k3s for an image it hasn't imported, waits for each driver's token, and deletes the labelled accounts of drivers no longer in the file. A Kubernetes driver's name fits its account (56 characters). Evaluates on both templates with a stub driver, which check-eval gets in S5.3 ([tests/test_k3s.py](../../tests/test_k3s.py), `Spark`)
  - [x] S5.3 the driver on Kubernetes: `spark_node` for a Kubernetes driver (`k8s://` the cluster's `kubernetes-api`, the `spark` namespace, `pullPolicy: Never`, the driver and block manager ports, executors' `spark.blockManager.port` from `kubernetes.executor_port`, no master secret: Spark makes one per application), the template's image tag from the package's version and the executors' pod template (`hostNetwork`, `ClusterFirstWithHostNet`); `prepare.yml` reads the account's token and the cluster's CA from the first server over SSH (`kubernetes-token.yml`), `configure.yml` installs the CA, the token goes to the client configuration at boot; the driver's ports open to the cluster's nodes; the check job runs with two executors and requires them on the nodes' addresses. Connect is unchanged. check-eval has a Kubernetes driver stub (a second stub of a type gets its own folder), and every stub evaluates on both templates ([tests/test_spark.py](../../tests/test_spark.py), `KubernetesNode`)
  - [x] S5.4 docs: spark_driver's README (the settings, Executors on Kubernetes: what the cluster ships, the token, executors on their node's network, one network, zone and release, sizes, cluster mode), k3s_server's (Spark drivers: the image, the accounts, the executors' ports, the order to deploy in), k3s_common's and spark_common's, the root README, networks/README.md's Spark section, secrets/README.md, docs/ARCHITECTURE.md, and K3S.md's section 5 pointing at Spark's phase 5
  - [x] S5.5 live on the test network: executors in pods on both nodes with a shuffle and 24 MB of task results through the driver's route, Connect from the workstation, a second driver's account made and removed ([SPARK.md](SPARK.md#progress)). Fixed there: executors are pods with a route to them (decision 11, which had `hostNetwork`; S5.1's `kubernetes:` settings and S5.2's executor ports went), stale image links, `registry.yml`'s and `destroy-host`'s conditionals under Ansible 2.21
  - [x] S5.6 cluster mode: the driver's address from `SPARK_LOCAL_HOSTNAME`, as Spark refuses `spark.driver.host` in cluster mode; `/opt/spark` and the examples in the image
  - [x] S5.7 S3 settings and validation: a Kubernetes driver's own `s3:`, its `uses:` edge, the `reach:` warning on the cluster's nodes
  - [x] S5.8 S3A on Kubernetes: `modules/spark-s3a.nix` on the host and in the image (one store path, built and compared by hand on 26.11: the image is 1.7 GB with it), the upload path for cluster mode, the clients' own Spark home with the S3A jars on every wrapper's classpath (`spark-class` resets it), the driver's own key (`hand:`), the check job through S3; check-eval's Kubernetes stub has `s3:`
  - [x] S5.9 docs and live, with a garage: the check through S3, cluster mode from the image (SparkPi) and from a local file uploaded through S3; the token read from a file, as Spark copies a cluster-mode driver's configuration into a config map ([SPARK.md](SPARK.md#progress))
- [ ] Later: Spark on YARN (Spark phase 4)

## 1. Where the plans overlap

| Shared piece | Plans using it | Built as | First used by |
|---|---|---|---|
| **A cluster in a network file:** a first node, peers that `join:`, members that attach to it, and cluster-wide settings only on the first node | k3s, Spark, RabbitMQ, Kafka | F1 | K1.1 |
| **The same rules for every cluster:** same network, same zone, same template release; a warning about even quorums (etcd, RabbitMQ, Kafka controllers) | k3s, Spark, RabbitMQ, Kafka; Jupyter's `spark:` (same release as its cluster) | F1 | K1.1 |
| **Ports open only to the cluster's own addresses** (etcd, flannel, Erlang distribution, Kafka's internal listeners, Spark's port ranges) | k3s, Spark, RabbitMQ, Kafka | F2 | K1.2 |
| **One Nix template shared by a family of roles** (`k3s-common`, `spark-common`) | k3s, Spark | F3 | K1.2 |
| **Reading the first node's secrets** on the same network, and knowing who reads them | k3s, Spark, RabbitMQ, Kafka, Jupyter | H1 | K1.3 |
| **Restarting a cluster one node at a time**, waiting before each until it's safe | k3s (etcd servers), RabbitMQ, Kafka | F4 | K2.1 |
| **Before a node is destroyed:** drain it, move its data, leave the cluster; refuse the first node while others name it | k3s, RabbitMQ, Kafka | F5 | K2.3 |
| **Two test networks and a transit gateway** for live checks across networks | Jupyter, Spark (Connect), Kafka (`CLIENT` across transit), k3s (pods reaching out) | F6 | J1.6 |
| **DNS for proxy route names** from a network that reaches the proxy | Jupyter, k3s (ingress routes), Spark (master UI), any proxied service | F7 | J1.6 |
| **A schema with arrays of objects**, and the UI's form for one | Jupyter (`kernels`), RabbitMQ (`users`), Kafka (`acls`, `topics`) | in J1.1 | J1.1 |
| **Secrets per declared entry** at `<host>-users` | Jupyter, RabbitMQ, Kafka | H2 | J3.3 |
| **`hand:` keys** for credentials from another network | Jupyter, Spark (S3 key) | H3 | J3.1 |
| **The role owns its users,** and removes those it doesn't list (postgres's pattern) | RabbitMQ, Kafka | in each plan | R3.1 |
| **A finalisation step after a release move** (RabbitMQ feature flags, Kafka feature level) | RabbitMQ, Kafka | in each plan; Kafka reuses R's shape | R2.2 |
| **Images built from the pin** with `dockerTools` and pushed to gitea | k3s, Spark on k3s | K4.2 | K4.2 |
| **PySpark at the cluster's version** | Spark, Jupyter | S2.3 | S2.3 |
| **Service contracts:** what a type offers to other hosts (port, TLS, login, extras), read by consumers instead of the target role's internals | Jupyter (`connections`, `spark.connect`, `ldap`), Spark (`s3`, Kubernetes), k3s (`registry`), RabbitMQ (`ldap`) | F8 | J2.1 |
| **Jupyter's client helpers**, one per protocol (`nixlab.postgresql()`, `nixlab.s3()` and so on) | Jupyter | J3.1 for the protocols that exist, then one per new protocol | J3.1 |

The two `<x>-common` templates, F3's pattern, and the cluster helper F1 are the pieces most worth getting right first. Every later type sits on them.

## 2. Shared foundations

Each **F** story is its own commit, made just before the story that first needs it, with tests that don't depend on that type.

- **F1 The cluster model.**
  - In `network_config.py`: `cluster_of(inventory, host)` returns the first node and the members of a host's cluster. `check_cluster(...)` takes per-type rules, all of them optional:
    - the attach key and the peer key (decision 1);
    - same zone;
    - same template release;
    - an odd-size warning, and for which members;
    - which settings are cluster-wide;
    - which types may attach.
  - The `host_relations` edges for joining and attaching. The member addresses, for F2.
  - Tests with a fake type. `check_k3s` is its first user. `check_spark`, `check_rabbitmq` and `check_kafka` then reuse it.
- **F2 Ports open to the cluster's addresses only.** The VMs use NixOS's default iptables firewall (`modules/common.nix` sets no backend). A shared Nix fragment, `modules/cluster-firewall.nix.j2`, takes a list of `{ports or a range, proto, sources}`, and turns each into rules accepting those sources and dropping the rest. It does this through `networking.firewall.extraCommands`/`extraStopCommands`, or `extraInputRules` if story K1.2 moves k3s's VMs to nftables. `ports.yml` doesn't change, since it lists listening ports, not who may use them. Tests render it; a NixOS evaluation checks it builds. This replaces the plans' comparison with postgres, which limits by `pg_hba`, not the firewall.
- **F3 One template for a family of roles.** The shared Nix lives in a role of its own with no host type, `roles/k3s_common/` (later `roles/spark_common/`), which every role of the family renders. So neither `k3s_server` nor `k3s_agent` reaches into the other (section 7). Write the pattern down in `roles/README.md` in K1.2, and use it again for Spark. `tests/test_host_types.py` learns that `*_common` roles aren't types.
- **F4 One node at a time.**
  - Deploy order: the members of a cluster get a chain of `order` edges (first node, then each joining node in file order). So `deploy-network`'s parallel deploys never restart two at once, without touching `-e deploy_parallel`.
  - A role hook, `roles/<type>/tasks/safe-to-restart.yml`, which `nixos_base` runs before the switch when it exists. It waits, with a timeout, until the role says the node may go down: etcd healthy without it, `check_if_node_is_quorum_critical` passing, or no under-replicated partitions. On a timeout, it stops unless `-e force=true`.
  - Tests for the chain. A fake role's hook checks the order and the stop.
- **F5 Before a node is destroyed.** `destroy-host` runs `roles/<type>/tasks/before-destroy.yml` when it exists, against the VM, before the VM is deleted, and stops if it fails, unless `-e force=true`. This is the same shape as OpenBao's backup step there today. Plus one generic rule from F1: the first node can't be destroyed while others join or attach to it, unless `-e force=true`, as for a transit gateway with attachments. `destroy-network` skips the hooks, since the whole cluster goes.
- **F6 A test network pair with a transit gateway.**
  - `networks/examples/test-transit.yaml`: two small isolated test networks attached to a transit gateway, with route tables both ways.
  - The README's steps to copy it and destroy it.
  - VM IDs from the test range, never 301–310.
  - Every live story "across networks" uses it.
- **F7 Route names across networks.** When a network's host has a `reach:` to another network's `proxy`, that network's router also answers DNS for the proxy's route names (`notebooks.lab.home.arpa`), not only its host names. The same goes for upstream `reach:`. This is a router change with validation and tests, and `network_verify` resolves one route name from the reaching side. Build it only if J1.6 finds the names don't resolve; otherwise it's a check and a note.
- **F8 Service contracts.** The design is in [section 7](#7-coupling-between-roles). `roles/<type>/offers.yml`, a `service_endpoint` filter, validation by service instead of by type, and contracts for the existing types other hosts use: `postgres`, `nats`, `garage`, `ldap`. New types add their own in their own stories: `gitea` (`oci-registry`) in K4.1, `spark_driver` (`spark-connect`) in S2.1, `rabbitmq` and `kafka` in R3.4 and Q3.4, `k3s_server` (`kubernetes-api`) with Spark phase 5. Built just before J2.1, its first consumer.
- **F9 The running host name.** Found in K1.6. A switch sets a VM's static host name (`networking.hostName`, `/etc/hostname`), but its running (transient) host name, which the kernel and most programs use, stays the template's `nixos` until the VM reboots. Every deployed VM has it: `hostnamectl` on test-router showed `Transient hostname: nixos`, `Static hostname: test-router`. k3s named its node after it, which K1.6 worked around with an explicit `nodeName`, and the node's `Hostname` address still says `nixos`. Logs, prompts and anything else that asks the kernel get the wrong name too.
  - **Found:** nothing sets it to `nixos` after boot. NixOS writes `networking.hostName` to `/etc/hostname`, which systemd reads only at boot, and a switch never updates the kernel's name, so a clone keeps the template's. `/etc/hostname` is a link into the Nix store, so the fix writes the kernel's name (`/proc/sys/kernel/hostname`) rather than using `hostnamectl hostname`.
  - **First, find what sets it.** Check on a fresh clone whether the template's DHCP client or cloud-init sets the transient name at boot, and whether NixOS's activation ever changes the kernel's name on a switch. The fix depends on which: stop the template setting it, or set it on the switch.
  - **The fix in `nixos_base`.** After the switch (`switch.yml`), if `hostname` isn't the host's name, set it (`hostnamectl hostname <name>`, which sets both), before anything that reads it starts. Template moves (`move-verify.yml`) and the UI machine (`ui-host-configure.yml`) switch too, so check they get it as well.
  - **A check.** The deploy's identity checks, or `verify-network`, compare the running host name with the network file's and report a difference.
  - **Tests** for the task's condition, and a live check on the test network: a redeploy of `test-router` and the k3s nodes changes their running host name to their own without a reboot, and a second deploy changes nothing. k3s nodes keep their `nodeName` either way: the network file stays the source of the name.

## 3. Corrections this pass makes to the plans

- **k3s 2.1:** joining servers restart one at a time (F4), with `safe-to-restart.yml` waiting until etcd stays healthy without the node. The plan only ordered first-before-joiners. *Applied to [K3S.md](completed/K3S.md).*
- **Spark and k3s, ports:** "the way postgres limits its port with `allowed_networks`" is wrong. Postgres limits in `pg_hba`, not the firewall. They now point at F2. *Applied.*
- **Jupyter 3.1:** connection kinds come in two steps. J3.1 does `postgres`, `nats` and `garage`, which exist today. `rabbitmq` and `kafka` are added by a story in those plans (R3.4, Q3.4) once their types exist. *Applied to [JUPYTER.md](completed/JUPYTER.md), [RABBITMQ.md](completed/RABBITMQ.md) and [KAFKA.md](completed/KAFKA.md).*
- **Jupyter 2.2** (the Spark kernel) moves after Spark's phase 2, as M7. The rest of Jupyter's phase 2 and 3 doesn't wait for Spark. Its story 2.3's Spark checks move with it.

## 4. Decisions

1. **One name for joining and one for attaching.** *Decided:* **`join:` for a peer of the same type** (k3s servers, RabbitMQ and Kafka nodes) and **`cluster:` for a member that attaches to one** (k3s agents, Spark workers and drivers). F1 takes exactly those two keys. The k3s and Spark plans use them already. Jupyter's `spark.connect` isn't a cluster member; it names a service (section 7).
2. **Foundations as their own stories.** Recommended: **yes**, F1–F7 and H1–H3 as separate commits just before their first user. The second type then reuses them without refactoring, and each one has tests of its own.
3. **k3s phases 3–4 after Jupyter.** They're only needed before Spark's phase 5, and phase 3's proxy routes benefit from F7, which Jupyter builds. Recommended: **k3s 1–2, Jupyter, then k3s 3–4, then Spark**. That keeps "k3s and Jupyter before Spark", with the k3s HA work done while it's fresh.
4. **RabbitMQ and Kafka after Spark.** Their order doesn't depend on the others once F1, F2, F4 and F5 exist (after M2). Recommended: **RabbitMQ then Kafka**. RabbitMQ is the simpler second user of F4 and F5, and Kafka adds the listener work. Either can move before Spark without changing anything else.

## 5. The sequence

### M1 k3s, one server and agents

F1 → K1.1 → F2 → F3 (inside K1.2) → K1.2 → H1 → K1.3 → K1.4 → K1.5 → K1.6 → F9

This builds the cluster model, the source-limited firewall, the family template and same-network secret reads, all tried first on the simplest cluster: one server and two agents.

### M2 k3s, high availability

F4 → K2.1 → K2.2 → F5 → K2.3 → K2.4

K2.4's live test is also F4's and F5's: restarting servers one at a time, and destroying a joining server.

### M3 Jupyter, one hub

J1.1 (the array-of-objects schema and its form) → J1.2 → J1.3 → J1.4 → J1.5 → F6 → J1.6 (with the check across the transit gateway) → F7 if J1.6 needs it

### M4 Jupyter, LDAP, limits, connections

F8 → J2.1 → J3.2 → H2 → J3.3 → H3 → J3.1 (`postgresql`, `nats`, `s3`) → J3.4, plus J2.3's LDAP checks

### M5 k3s, ingress, registry, images

K3.1 → K3.2 (with F7's route names) → K3.3 → K3.4 → K3.5 (across F6's networks) → K4.1 → K4.2 → K4.3 → K4.4

### M6 Spark, standalone, Connect, S3

- S1.1 (F1, with decision 1's names) → S1.2 (F3's pattern, F2's ranges) → S1.3 (H1) → S1.4 → S1.5 → S1.6
- S2.1 → S2.2 (across F6's networks) → S2.3 → S2.4
- S3.1 → S3.2 → S3.3

### M7 Jupyter's Spark kernel

J2.2 (S2.3's PySpark, `SPARK_REMOTE`, H1 or H3 for a token), then J2.3's Spark checks

### M8 RabbitMQ

- R1.1–R1.5
- R2.1 (F1, H1) → R2.2 (F4's chain and hook) → R2.3 (F5's hook) → R2.4
- R3.1 (H2) → R3.2 → R3.3 → R3.4 (F8 contract `amqp`) → R3.5

### M9 Kafka

- Q1.1–Q1.5
- Q2.1 → Q2.2 → Q2.3 (F4, and R2.2's finalisation shape) → Q2.4 → Q2.5 (F5) → Q2.6 (across F6's networks for `CLIENT`)
- Q3.1 (H2) → Q3.2 → Q3.3 → Q3.4 (F8 contract `kafka`) → Q3.5

### Later

- Spark phase 5 (Kubernetes): needs M5's K4.2 images, and the k3s plan's section 5.
- Spark phase 4 (YARN): needs nothing new from the others.

## 6. Shortcuts that aren't

- **One generic "cluster" role** for k3s, RabbitMQ and Kafka. Their daemons, ports and safety checks differ too much. What they share is the network file's shape (F1), the firewall (F2), deploy order (F4) and destroy hooks (F5), and those are what's shared.
- **Doing F4 with `-e deploy_parallel=1`.** It would serialise every host on the network, and nothing would wait for the cluster to be safe before a restart.
- **Building every foundation up front.** Each one is easier to get right with its first real user beside it.

## 7. Coupling between roles

The aim: **a role knows its own type, its own cluster, and the platform (router, proxy, OpenBao, `nixos_base`). Everything else it learns from the network file.** A dependency exists because a host's settings name another host, and it shows as a `host_relations` edge. No role reads another role's code, defaults, settings names or secret key names.

### What the plans had before this pass

| Coupling | Where | Problem |
|---|---|---|
| Validation by type name | Jupyter: `spark.connect` must be a `spark_driver`, `ldap.host` of type `ldap`, `connections:` of types the `nixlab` module knows. Spark: `s3.host` a garage. k3s: `registry.host` a gitea. | Another S3 server, registry or LDAP would need every consumer changed. |
| Reading the target's settings | Spark gets garage's endpoint "from that host's settings". Jupyter gets each connection's port. k3s gets gitea's proxy name. | Renaming a setting in one role breaks another. |
| Reading the target's secret key names | Jupyter's connections read `KAFKA_USER`/`RABBITMQ_PASSWORD`, and so on. | The same problem, for secrets. It's what `gitea_runner` does today with `GITEA_ADMIN_USER`. |
| Kind stories in the target plans | R3.4 and Q3.4 changed Jupyter's code for each new type. | Every new service type needed a Jupyter change. |
| One family role reading another's templates | `k3s_agent` rendering `k3s_server`'s template (the old F3). | Changing the server role could break the agent role. |

### F8: service contracts

- **What a type offers.** `roles/<type>/offers.yml` lists the services a type offers to hosts outside its own cluster. For each one it gives:
  - the port, as the name of its setting;
  - whether it uses TLS, and with which CA (the network PKI, k3s's own, none);
  - the client login: which secret path and keys hold a login a consumer may use, or `none`, or `hand` (it's always made by hand);
  - extras a client needs, such as `version` for `spark-connect` or `base_dn` for `ldap`.

  For example, `garage` offers `s3`, `postgres` offers `postgresql`, `nats` offers `nats`, and `ldap` offers `ldap`. In the new plans, `gitea` offers `oci-registry`, `spark_driver` with `connect:` offers `spark-connect`, `rabbitmq` offers `amqp` (and `mqtt`, `stomp` with those plugins), `kafka` offers `kafka`, and `k3s_server` offers `kubernetes-api`.
- **`service_endpoint(inventory, host_id, service)`** in `network_config.py` returns:
  - the address, full name and port;
  - the TLS details and the CA file;
  - the login: same network gives a secret path and keys (H1); another network gives the `hand:` keys to ask for (H3);
  - the extras.

  It's the only way a role learns about a host that isn't in its own cluster.
- **Consumers name a host and, if it offers more than one, a service:** `s3: {host: garage}`, `registry: {host: gitea}`, `ldap: {host: ldap}`, `spark: {connect: spark-connect}`, `connections: [postgres, {host: mq-1, service: amqp}]`. Validation checks the host offers that service, not what type it is. The edge comes from the endpoint's port, so `uses:` checks, `reach:` hints and deploy order all follow the file.
- **Logins come from the contract, not from guessing.** A consumer that wants a specific user names one the target declares: `{host: kafka-1, user: analytics}`, a user in Kafka's `users` (phase 3). The login is then that user's key at `<host>-users` (H2). The target owns its users, and no consumer creates users on another host.
- **Client helpers are per protocol.** Jupyter's `nixlab` module has `postgresql()`, `s3()`, `nats()`, `amqp()` and `kafka()` helpers, keyed by service, not by type. A new provider of an existing protocol, such as another S3 server, needs no Jupyter change. So R3.4 and Q3.4 become each type's `offers.yml`, plus the protocol's helper only if Jupyter doesn't have it yet.
- **Enforced by a test.** `tests/test_role_coupling.py` scans `roles/*/tasks` and `templates`:
  - `host_secrets_name` must be the host's own name, its `-users`, its own cluster's first node (F1), or a login that `service_endpoint` returned;
  - no role may read another role's `defaults/` or `vars/`.

  `gitea_runner` is the known exception, listed by name until it moves to a contract. That's a small follow-up: gitea offering a `runner-registration` service.

### Running dependencies

- **Within a cluster** the dependency is real: a joining node needs its first node up, and F4 orders it.
- **Between services, a deploy never needs the other host running.** `configure.yml` only writes configuration from the file and the store. Checks that use another host (a Jupyter kernel running a Spark job, k3s pulling from gitea, a kernel reaching Kafka) run in `verify.yml`, and when the other host doesn't answer they report "`<host>` (`<service>`) isn't answering" as a warning. `verify-network` counts them as failures, since there the whole network is meant to be up. So a host deploys while what it uses is down, and starts working when it comes back.
- **Changes travel by relation.** When a host's offered port, CA or login changes, its deploy lists the hosts whose edges use it: H1's readers, widened to every F8 consumer. It says to redeploy them, as it does for routers after `expose:` changes. It doesn't redeploy them itself.

### Coupling once the plans are built

| Between | Coupled through | How tight |
|---|---|---|
| `k3s_server` and `k3s_agent`; `spark_master`, `spark_worker` and `spark_driver` | their family's `*_common` role, their cluster's secrets, `cluster:`/`join:` | Tight, on purpose: one plan, released together, same template release enforced |
| Nodes of one RabbitMQ or Kafka cluster | the same role, `join:` | One type |
| Jupyter and postgres, nats, S3, RabbitMQ, Kafka | `connections:` and each target's `offers.yml` | Loose: the service name and the contract's fields |
| Jupyter and Spark | `spark: {connect: …}` and `spark-connect`'s contract (port, `version`, token login) | Loose, plus one real constraint: the same template release, because PySpark must match the cluster |
| Spark and S3; k3s and a registry; Jupyter and RabbitMQ and LDAP; Spark and Kubernetes | `s3:`, `registry:`, `ldap:`, `cluster:` on a `kubernetes-api` host, and the contracts | Loose |
| Every role and the platform (router, proxy, OpenBao, PKI, `nixos_base`) | as today | Unchanged |
| Roles and the F1, F2, F4 and F5 foundations | a role opts in: F1's rules in its check, F2's fragment in its Nix, `safe-to-restart.yml`, `before-destroy.yml` | Loose: a foundation never names a type |

What's left is either within one plan's family, or a protocol fact that isn't the project's to remove: PySpark matching its cluster, and Kafka handing out addresses. Everything else is a host named in the network file and a contract the target publishes.
