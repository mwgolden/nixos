# RabbitMQ

A NixOS VM running [RabbitMQ](https://www.rabbitmq.com/) 4: an AMQP message broker, with its metadata, quorum queues and streams on a data disk, the management UI, and Prometheus metrics.

**Being built** ([docs/plans/completed/RABBITMQ.md](../../docs/plans/completed/RABBITMQ.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)); phases 1 and 2 were checked live. Single nodes and clusters deploy, one node at a time, with application settings, declared users and vhosts, plugins and LDAP logins, and `destroy-host` takes a node out of its cluster; the `amqp` contract comes with the plan's later stories.

```yaml
hosts:
  - name: mq-1
    type: rabbitmq
    vm_id: 150
    ip: 10.1.0.50
    data_disk: {size_gb: 20, storage: local-lvm}   # /var/lib/rabbitmq
    settings:
      # All optional; these are the defaults.
      port: 5672               # AMQP, plain; 0 turns it off
      tls_port: 5671           # AMQPS, with the network's PKI certificate, where it has one
      management: {enabled: true, port: 15672}
      prometheus: {enabled: true, port: 15692}
    proxy:
      - {name: rabbit, port: 15672}   # the management UI
```

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `port` | 5672 | Plain AMQP; 0 turns it off. |
| `tls_port` | 5671 | AMQPS with the host's certificate, where the network has an OpenBao PKI; 0 turns it off. |
| `management` | on, 15672 | The management UI and HTTP API. |
| `prometheus` | on, 15692 | Metrics for a monitoring host's scrape job. |
| `join` | | The cluster's first node, for a node that joins it ([Clusters](#clusters)). |
| `vhosts` | `[]` | Vhosts besides `/`, on the first node only ([Users and vhosts](#users-and-vhosts)). |
| `users` | `[]` | More logins, on the first node only. |
| `plugins` | `[]` | Plugins for the whole cluster, on the first node only ([Plugins](#plugins)). |
| `auth`, `ldap` | `internal` | LDAP logins too, on the first node only ([LDAP logins](#ldap-logins)). |
| `mqtt`, `stomp`, `stream`, `web_mqtt`, `web_stomp` | see below | Each plugin's listeners on this node: `{port, tls_port}`. |

Validation refuses a node with no AMQP listener and two of its ports that are the same (Erlang's 4369 and 25672 included). It warns when plain AMQP is forwarded out of the network or reached from another one, and when the management UI is forwarded without `from:`.

## Users and vhosts

The admin login and the app user are always there, the app user with every permission on `/`. More logins, and the vhosts they use, go on the first node, for the whole cluster:

```yaml
settings:
  vhosts: [shop]
  users:
    - {name: orders, vhost: shop, configure: '^orders\.', write: '^orders\.', read: '^orders\.'}
    - {name: reports, vhost: shop, configure: '', write: '', read: '.*', tags: [monitoring]}
    - {name: jobs}                 # /, every permission, no management UI
```

Each user has one vhost (`/` by default), and `configure`, `write` and `read`: regular expressions for the queue and exchange names it may declare or delete, publish to or bind, and consume from (`.*` by default; `''` for none). `tags` give it the management UI: `management`, `policymaker`, `monitoring` or `administrator`. Validation warns about `administrator`.

The first node's deploy makes each user's password, `RABBITMQ_USER_<NAME>_PASSWORD` in `<first node>-users` (its name upper-cased, anything but letters and digits as `_`). The other nodes read them. Take one out of OpenBao, or `secrets/<network>/<first node>-users.env`, as for any host's secret.

The role owns the cluster's users and vhosts. A user the file doesn't list goes on the next deploy, which names it: one made by hand in the management UI too. An empty vhost the file doesn't list goes the same way. One with queues stops the deploy, which names it, since its queues and their messages would go with it: add it to `vhosts`, or deploy with `-e rabbitmq_drop_vhosts=true` to delete it.

## LDAP logins

With `auth: ldap` on the first node, the users of a host that offers `ldap` (an [ldap](../ldap/README.md) host) can log in too, over AMQP, the plugins' protocols and the management UI:

```yaml
settings:
  auth: ldap
  ldap:
    host: users              # a host that offers ldap; <network>.<host> on another network
    group: rabbitmq          # its members may log in (the default)
    vhost: /                 # and use this vhost, with every permission there (the default)
    management_group: mq-admins   # its members also get the management UI; leave it out for none
```

The role's own users come first: the admin, the app user and `settings.users` log in as before, and an LDAP user with one of their names never does. Any other login is checked against the ldap host, by binding as `uid=<user>,ou=people,<base_dn>` with the user's password. Its groups are looked up over that same bind: a member of `group` may use `vhost`, and a member of `management_group` gets the `management` tag. The address, the port and `base_dn` come from the ldap host's contract. Make the groups in lldap and put users in them; nothing is made for you.

lldap shows a user only the groups it's in, which is all RabbitMQ asks about, so no search account is needed. LDAP is plain: users' passwords go between the nodes and the ldap host in clear, so validation warns about an ldap host on another network.

## Plugins

`plugins:` on the first node turns plugins on for the whole cluster, each with its page in the management UI where there is one:

| Plugin | Listeners (`port`, `tls_port`) | What it is |
|---|---|---|
| `mqtt` | 1883, 8883 | MQTT 3.1, 3.1.1 and 5, on the same users and vhosts. No anonymous clients. |
| `stomp` | 61613, 61614 | STOMP 1.0 to 1.2. |
| `stream` | 5552, 5551 | Streams' own binary protocol, much faster than AMQP for streams. |
| `web_mqtt` | 15675, 15676 | MQTT over WebSockets, for browsers. Needs `mqtt`. |
| `web_stomp` | 15674, 15673 | STOMP over WebSockets. Needs `stomp`. |
| `shovel` | none | Moves messages from a queue to another broker or queue, set up in the UI or by policy. |
| `federation` | none | Links exchanges and queues to other brokers'. |

```yaml
settings:
  plugins: [mqtt, web_mqtt, stream]
  mqtt: {port: 0}        # MQTT over TLS only, on 8883
```

A node's own `mqtt:`, `stomp:` and so on set its listeners, the plain one and the TLS one. TLS needs the network's OpenBao PKI and uses the host's certificate, as AMQPS does. `0` turns either listener off, but not both: take the plugin out instead. Every listener is on the node's address and open in its firewall, as AMQP is. Validation warns about a plain one forwarded out of the network. The web plugins serve their TLS listeners with the host's certificate, so a `proxy:` route to one connects over HTTPS.

Stream clients are told to reconnect to a stream's members by name: each node advertises its DNS name (`<name>.<domain>`, or `<name>.home.arpa`), the name its certificate has.

Each deploy checks every plugin is running and every listener is up.

MQTT clients log in as any RabbitMQ user (the app user, a declared user), on `/` unless the user name says otherwise (`<vhost>:<user>`). From the workstation, with `expose: [{port: 8883, from: [<its address>]}]` and the network's root CA, with [paho-mqtt](https://pypi.org/project/paho-mqtt/):

```python
import paho.mqtt.client as mqtt
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.username_pw_set("app", "<RABBITMQ_PASSWORD>")
client.tls_set(ca_certs="nixlab-root.crt")
client.connect("mq-1.lab.home.arpa", 8883)   # the router's address, by that name in /etc/hosts
```

## What runs

`services.rabbitmq` 4.2 on the host's address, with its data on the data disk (the server won't start without it), the management UI and Prometheus as set, and:

- **Its node name is `rabbit@<address>`**, with long names. RabbitMQ keeps a node's data under its name, so it never changes, and it needs no DNS. Erlang's epmd (4369) and distribution (25672) listen on the address, but the firewall keeps them closed: a single node's are for its own CLI tools.
- **The Erlang cookie** is written root-only at `/etc/nixlab/rabbitmq/erlang-cookie` (and root's own `~/.erlang.cookie`, for `rabbitmqctl` as root), and copied into the data folder, readable by `rabbitmq` only, each time the server starts. It's never in the Nix store.
- **Users** come from a definitions file: the admin, tagged `administrator`, and the application user, both with full permissions on `/`, with salted SHA-256 hashes rather than passwords. RabbitMQ loads it at boot, and each deploy imports it, then deletes every user it doesn't list (`guest` included) and names them. A user made by hand in the management UI goes on the next deploy.
- **TLS**, where the network has an OpenBao PKI: AMQPS on `tls_port` and the management UI on HTTPS, with the host's certificate; no client certificates. Without one, plain AMQP and HTTP only.

The deploy waits for the node to be running, checks its listeners and the application user's password, and through the management API publishes a message to a `nixlab-verify` queue and gets it back. The switch's health check is Prometheus's `/metrics` (or the AMQP port without Prometheus), so application settings that stop the node are rolled back.

```sh
sudo rabbitmqctl list_queues       # on the VM, as root: the environment names the node
```

## Clusters

More nodes join a first node with `join:`, on the same network, zone and template release:

```yaml
  - {name: mq-1, type: rabbitmq, vm_id: 150, ip: 10.1.0.50, data_disk: {size_gb: 20, storage: local-lvm}}
  - {name: mq-2, type: rabbitmq, vm_id: 151, ip: 10.1.0.51, data_disk: {size_gb: 20, storage: local-lvm}, settings: {join: mq-1}}
  - {name: mq-3, type: rabbitmq, vm_id: 152, ip: 10.1.0.52, data_disk: {size_gb: 20, storage: local-lvm}, settings: {join: mq-1}}
```

Every node lists the cluster's nodes for peer discovery (`classic_config`, by their `rabbit@<address>` names), so a blank node joins the others as it first starts. The joining nodes use the first node's cookie and users, read from its secrets; nothing is made for them, and the first node deploys first. epmd and distribution are open to the cluster's nodes alone, by source address. Each deploy checks the running nodes are the file's, this one and the first node among them.

RabbitMQ 4.2 keeps the cluster's metadata (users, vhosts, queues' definitions) in Khepri, which is a Raft store as quorum queues are. Quorum queues, streams and Khepri all need a majority, so validation warns about a cluster of two: one node, or three or more. A node that already has data (it ran alone, or in another cluster) keeps it and doesn't join; the deploy stops, says so, and never resets it.

### Deploying a cluster

`deploy-network` deploys a cluster's nodes one at a time, the first node first, then the others in file order, so it never restarts two at once. Before each switch (`tasks/safe-to-restart.yml`), a node waits up to 5 minutes until every node that has joined is running, and then until `rabbitmq-queues check_if_node_is_quorum_critical` passes: no quorum queue or stream would lose its majority without it. A node that doesn't get there stops its deploy and says why. `-e force=true` skips the wait. A node alone, or not running yet, doesn't wait.

### Removing a node

`destroy-host` on a joining node takes it out of its cluster before deleting the VM (`tasks/before-destroy.yml`). From the first node, it removes the node's replicas from every quorum queue and stream (`rabbitmq-queues shrink`, `rabbitmq-streams shrink`); it stops RabbitMQ on the node if the VM answers; and then the first node forgets it (`rabbitmqctl forget_cluster_node`). Take its entry out of the network file afterwards. A node that's down is taken out the same way, and a node already forgotten is left alone. If a step fails, nothing is deleted.

It refuses:
- the first node while others join it, since they name it;
- a removal that leaves two nodes, which can't lose either.

`-e force=true` does either anyway. Destroying the first node takes nothing out of the cluster, and its file must then name a new first node.

### Adding a node back

A new node, or one put back after `destroy-host`, joins as it first starts. But RabbitMQ doesn't add it to the quorum queues and streams that already exist, so they keep the members they had. Deploy it with `deploy-network`, which deploys the network's OpenBao first and so makes the node's read token again; then, on any node, as root:

```sh
rabbitmq-queues grow rabbit@<its address> all     # each quorum queue gets a member on it
rabbitmq-streams grow rabbit@<its address> all    # and each stream
rabbitmq-queues quorum_status <queue>             # it's a voter, at the others' commit index
```

`even` instead of `all` only grows queues with an even number of members. `--vhost-pattern` and `--queue-pattern` limit them. Queues declared after it joined can have a member on it from the start, without this step.

### Moving to a new release

A cluster's nodes are on one template release, so a move changes every node's `template:` in the file, then moves them one at a time (`move-template.yaml`), each waiting as above. RabbitMQ runs nodes one minor version apart while that goes on, and keeps the new version's features off until every node has them. Once all the file's nodes run, on one version, the deploy turns on the stable feature flags that are off (`rabbitmqctl enable_feature_flag all`) and says which. Feature flags can't be turned off, so a cluster can't go back to the old release after that; a one-node move does the same.

## Connecting

With the application login (`RABBITMQ_USER`, `RABBITMQ_PASSWORD` in the host's secrets), from Python with [pika](https://pika.readthedocs.io/):

```python
import pika, ssl
# Plain, on a network without a PKI (or one you trust):
params = pika.URLParameters("amqp://app:<password>@10.1.0.50:5672/%2F")
# AMQPS, with the network's root CA:
context = ssl.create_default_context(cafile="nixlab-root.crt")
params = pika.ConnectionParameters("mq-1.lab.home.arpa", 5671, "/",
                                   pika.PlainCredentials("app", "<password>"),
                                   ssl_options=pika.SSLOptions(context, "mq-1.lab.home.arpa"))
channel = pika.BlockingConnection(params).channel()
channel.queue_declare("jobs", durable=True, arguments={"x-queue-type": "quorum"})
```

### From other hosts

Other roles reach RabbitMQ through its contract, [offers.yml](offers.yml): `amqp`, and `mqtt` and `stomp` when the cluster's `plugins` list them. A consumer names any node of the cluster, by its name or `<network>.<host>`, and gets that node's address and port: the TLS port where the network has an OpenBao PKI (and `tls_port` isn't 0), else the plain one. Naming only the host means `amqp`. It logs in as the app user, or as one of the first node's `users` when it names one with `user`; the passwords are the first node's (`<first node>` and `<first node>-users`), so deploy the cluster first. A user that isn't declared, or a plugin's service while the cluster doesn't run it, stops validation. From another network the login is a `hand:` key in the consumer's own secrets, as for any contract.

A [Jupyter](../jupyter/README.md) kernel does this with a connection, and `nixlab.amqp()` gives the URL:

```yaml
          packages: [pika]
          connections:
            - {host: mq-1}                    # the app user, on /
            - {host: mq-1, user: shop-app}    # a declared user
```

```python
import nixlab, pika
connection = pika.BlockingConnection(pika.URLParameters(nixlab.amqp("mq_1")))
channel = connection.channel()
channel.queue_declare("notebook", durable=True, arguments={"x-queue-type": "quorum"})
channel.basic_publish("", "notebook", b"hello from jupyter")
method, properties, body = channel.basic_get("notebook", auto_ack=True)
print(body)
# A declared user on its own vhost:
pika.URLParameters(nixlab.amqp("mq_1_shop_app", vhost="shop"))
```

The management UI, with the admin login, is best reached through the network's proxy: `proxy: [{name: rabbit, port: 15672}]` gives `https://rabbit.<domain>`. Where the network has a PKI it serves HTTPS itself, and the proxy connects to it over HTTPS, checking its certificate. Other networks reach AMQPS through `reach:` (or `expose:` from home); plain AMQP leaving the network is warned about.

## Monitoring

Prometheus's plugin is on by default, on `prometheus.port` without a login. A monitoring host scrapes it like any target, and Grafana's RabbitMQ dashboards read its metrics:

```yaml
    settings:
      scrape:
        - {job: rabbitmq, targets: ["mq-1:15692"]}
```

## Application settings

Keys of `rabbitmq.conf`, flat, in `app-settings/<network>/<host>.yaml` ([app-settings.yml](app-settings.yml)), checked against the package's own cuttlefish schemas (a catalogue per release: `scripts/app-settings-keys rabbitmq`), so a misspelt key is named with the closest one:

```yaml
# app-settings/lab/mq-1.yaml
vm_memory_high_watermark.relative: 0.6
disk_free_limit.absolute: 2GB
default_queue_type: quorum
```

The keys the role sets are refused: every listener (`listeners.*`, the plugins', the management's and Prometheus's: use the settings), the streams' advertised host, anonymous logins, `ssl_options.*`, `cluster_formation.*`, `cluster_name`, the default user's, `loopback_users`, the definitions, `auth_backends.*` and `auth_ldap.*`, and the log file. A key RabbitMQ won't start with is rolled back.

## Secrets

Made by the first deploy ([env.example](env.example)): `RABBITMQ_ERLANG_COOKIE` (Erlang distribution's), the management login `RABBITMQ_ADMIN_USER` and `RABBITMQ_ADMIN_PASSWORD`, and an application user `RABBITMQ_USER` and `RABBITMQ_PASSWORD`.

The users of `settings.users` have theirs at `<first node>-users`, made by the first node's deploy ([Users and vhosts](#users-and-vhosts)).

## Data disk

Its data disk is mounted at `/var/lib/rabbitmq`, where it keeps its data. It can grow (raise `size_gb` and redeploy) but can't be removed: it goes only with the host. To mount it elsewhere, give it a `mount`; it is then bound onto `/var/lib/rabbitmq` too, so the service doesn't change. A host can have more disks under `data_disks:`, each mounted where it says. See [Data disks](../../networks/README.md#data-disks).

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration, with the data disk |
| `templates/rabbitmq.nix.j2` | RabbitMQ, from the `rabbitmq_node` filter ([plugins/filter/rabbitmq.py](../../plugins/filter/rabbitmq.py)) |
| `secrets.yaml`, `env.example` | Its secrets |
| `app-settings.yml`, `app-settings-keys.<release>.json` | How it takes application settings, and the keys each release knows |
| `tasks/` | prepare, configure, verify, ports; `safe-to-restart.yml`, the wait before a cluster's node restarts; `before-destroy.yml`, taking a node out before `destroy-host` deletes it |
