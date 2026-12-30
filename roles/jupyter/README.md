# Jupyter

A NixOS VM running [JupyterHub](https://jupyterhub.readthedocs.io/) with JupyterLab: notebooks for several users, each with their own server and home directory, and kernels declared in the network file and built from the pin.

**Being built** ([docs/plans/completed/JUPYTER.md](../../docs/plans/completed/JUPYTER.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)). Everything below deploys and was checked live.

```yaml
hosts:
  - name: jupyter
    type: jupyter
    vm_id: 140
    ip: 10.1.0.40
    data_disk:
      size_gb: 50           # users' home directories
      storage: local-lvm
    settings:
      # All optional; these are the defaults.
      port: 8000
      auth: local          # or ldap, with ldap: {host, group}
      admins: []
      kernels:
        - name: data
          display_name: Python 3
          packages: [numpy, pandas, matplotlib, requests]
    proxy:
      - {name: notebooks, port: 8000}   # the only way in
```

## Rules

Validation stops before anything changes if a kernel's name isn't valid or is used twice, a kernel has no `packages` list, a package isn't a python3Packages-style name, or the hub's port has an `expose:` entry (it's plain HTTP, carrying passwords: reach it from outside through an external `proxy:` route). It warns when the host has no `proxy:` route, since nothing else can reach it, and when a kernel lists `pyspark`.

## More local users

Without LDAP, more people can log in with passwords of their own:

```yaml
    settings:
      local_users: [alice, bob]
      admins: [alice]           # optional: may open other users' servers
```

The deploy makes each one's password the first time the user is declared, at `<host>-users` (`secrets/<network>/<host>-users.env`, or `<network>/<host>-users` in OpenBao) as `JUPYTER_USER_<NAME>_PASSWORD`, and keeps it. Hand it to them from there. Like the local user, they have no shell and can't log in over SSH. With `auth: ldap` they still log in with these passwords, not LDAP's.

## LDAP logins

With `auth: ldap`, the users of a host that offers `ldap` (an [ldap](../ldap/README.md) host, by its contract) log in with their own LDAP password:

```yaml
    settings:
      auth: ldap
      ldap:
        host: ldap          # a host on this network, or <network>.<host>
        group: jupyter      # only its members; empty lets every LDAP user in
```

Users bind as themselves (`uid=<name>,ou=people,<base DN>`), and the group is checked on their own entry (`memberOf`), so no search account or extra secret is needed. Create the group in lldap and add the users to it. The local user still logs in with its own password, so the hub can be used while LDAP is down. LDAP is plain: validation warns when the ldap host is on another network, since passwords would cross the gateway in clear.

## Connections to other hosts

A kernel can use other hosts' services without credentials in any notebook:

```yaml
    settings:
      kernels:
        - name: data
          display_name: Data
          packages: [pandas, sqlalchemy, psycopg, boto3, nats-py, pika]
          connections:
            - {host: postgres, user: analyst}   # one of its settings.users
            - {host: garage}                    # s3
            - {host: shared.nats}               # another network: see below
            - {host: mq-1}                      # amqp, a RabbitMQ node
```

```python
import nixlab, pandas, sqlalchemy, boto3
pandas.read_sql("select 1", sqlalchemy.create_engine(nixlab.postgresql()))
boto3.client("s3", **nixlab.s3()).list_buckets()
pika.BlockingConnection(pika.URLParameters(nixlab.amqp()))   # import pika; vhost= for another vhost
nixlab.connections()        # {'postgres_analyst': 'postgresql', 'garage': 's3', 'shared_nats': 'nats', 'mq_1': 'amqp'}
```

A connection names a host that offers `postgresql`, `s3`, `nats`, `amqp` or `kafka` (by its contract, whatever its type); `service` picks one when it offers several, and `user` one of a postgres host's users, or a RabbitMQ or Kafka cluster's declared users. `nixlab.kafka()` is a `confluent-kafka` configuration (`Producer(nixlab.kafka())`, `Consumer(nixlab.kafka(**{"group.id": ...}))`), with SCRAM-SHA-512 and, where the brokers have the network's certificate, TLS against its CA. `nixlab.amqp()` is `amqps://` checked against the network's CA where the RabbitMQ node has the network's certificate (`NIXLAB_<NAME>_TLS` is `pki`), else `amqp://`. The kernel gets the address, port and extras as `NIXLAB_*` variables, and the login as a file only its user's server can read (`$CREDENTIALS_DIRECTORY`). On the hub's network the login comes from the host's own secrets, so deploy it first. For a host on another network the deploy stops, naming the keys to copy into this hub's secrets (`CONN_<NETWORK>_<HOST>_USER`, `_PASSWORD`) and where they are; the connection itself also needs a route (`reach:`, a transit gateway). Every user of the hub shares these logins.

## A Spark kernel

A kernel with `spark: {connect: <host>}` is a Spark Connect client of a [spark_driver](../spark_driver/README.md) with `connect:` (any host that offers `spark-connect`), on this network or another (`<network>.<host>`):

```yaml
      kernels:
        - name: spark
          display_name: PySpark
          packages: [pandas, matplotlib]
          spark: {connect: spark-connect}
```

In a notebook, `SparkSession.builder.getOrCreate()` connects without arguments: the kernel has PySpark's Connect client at the cluster's Spark version ([modules/pyspark-client.nix](../../modules/pyspark-client.nix)) and `SPARK_REMOTE` in its environment, from the driver's contract. With the driver's `connect.auth: token`, the token is the driver's `SPARK_CONNECT_TOKEN`: read from its secrets on this network, or a `hand:` key in the hub's own for one on another (`CONN_<NETWORK>_<HOST>_PASSWORD`, the deploy says where to copy it from). It reaches each user's server through `LoadCredential`, and the kernel's launcher (`nixlab_kernel`) hands it to PySpark; it's never in the Nix store or the kernel's environment file. The connection is over TLS to the driver's name, trusting the system's roots, which hold the network's.

The hub must be on its cluster's template release, since PySpark and its Python must match the cluster's; validation refuses another, refuses a host that doesn't offer `spark-connect` (a driver without `connect:` doesn't), and warns about `pyspark` in `packages`. Another network needs a `reach:` to the driver's Connect port, as validation's hint says. The deploy runs `spark.range(1000).count()` in each Spark kernel as a notebook would; when the cluster doesn't answer it says so, and the hub's deploy goes on.

When the Connect server is down, a cell keeps retrying for about 10 minutes, PySpark's own default (so a redeploy that restarts the server doesn't break open notebooks), then fails with `RETRIES_EXCEEDED`; the hub isn't affected. To fail sooner in a notebook:

```python
from pyspark.sql.connect.client.retries import DefaultPolicy
spark.client.set_retry_policies([DefaultPolicy(max_retries=5)])   # about 5 seconds
```

## Limits

Per user, optionally:

```yaml
    settings:
      limits:
        memory: 4G        # a user's server and kernels together
        cpus: 2           # or 0.5
        idle: 1h          # stop an idle kernel, then an idle server, after this long
```

systemd holds each user's server to the memory and CPU limits; a kernel that goes over the memory limit is killed, not the hub. `idle` is the server's own: its idle kernels are stopped, then the server, which the user starts again from the hub. The deploy checks a started server has the limits.

## Kernels

Each kernel is a Python environment with `ipykernel` and its `packages`, attribute names of the pin's `python3Packages` (search them at [search.nixos.org](https://search.nixos.org/packages?channel=unstable&query=python3Packages), as `python3Packages.<name>`). Every user gets the same kernels, and only those; the first is the default. `python` and `python3` can't be names: Jupyter keeps them for the Python it runs on itself.

Every user gets the same kernels:

```yaml
    settings:
      kernels:
        - {name: data, display_name: Python 3, packages: [numpy, pandas, matplotlib, requests]}
        - {name: ml, display_name: Machine learning, packages: [scikit-learn, xgboost]}
```

To add a package, add it here and redeploy: users get it after restarting their kernel. A name that isn't in `python3Packages` stops the deploy's build with `kernel <name> lists <package>, which isn't in python3Packages`, and nothing on the VM changes.

`pip install --user` in a notebook works, into the user's home, but isn't supported: it isn't rebuilt, isn't the same for other users, and can hide a kernel's own packages.

## What the deploy does

Besides the steps every host goes through, it:

1. Renders `jupyter.nix`: JupyterHub with PAM logins for the local user, JupyterLab, and each kernel as its own Python environment from the pin. A package name that isn't in python3Packages stops the build with the kernel's name, before anything on the VM changes.
2. Opens the hub's port to the network's proxy only (`source-firewall.nix`).
3. Switches, with the hub's `/hub/health` as the health check, and sets the local user's password (`chpasswd`, only when it changed). The user has no shell and can't log in over SSH.
4. Starts the local user's server through the hub's API, checks it's ready with its home on the data disk, runs each kernel's Python, and stops it again.

Each user's server is a systemd unit, `jupyter-<user>-singleuser`, with a dynamic user, and its home is `/var/lib/<user>` (kept in `/var/lib/private`, the data disk). Destroying the host, or its data disk, deletes every user's notebooks.

## Application settings

JupyterHub's traits go in `app-settings/<network>/<host>.yaml` ([networks/README.md](../../networks/README.md#application-settings)), a section per class and a key per trait:

```yaml
# app-settings/lab/jupyter.yaml
Spawner:
  default_url: /lab
  http_timeout: 60
JupyterHub:
  shutdown_on_logout: true
```

They're written as JSON and set when the hub starts, so no value is ever Python source. [app-settings.yml](app-settings.yml) lists the traits the role sets, which are refused: the port (`settings.port`), the hub's addresses, the authenticator and spawner and their logins, the admins (`settings.admins`), the spawner's users, limits and command, and the proxy. Secret-looking traits (`cookie_secret`, `api_token`) are refused too. Traits that take a list or a mapping can't be set this way. After a deploy that changes them, `/hub/health` must answer within a minute, or the VM is rolled back.

## Secrets

The first deploy makes the local login, `JUPYTER_USER` (`hubadmin` by default, a hub admin) and `JUPYTER_PASSWORD`. See [env.example](env.example).

## Data disk

Its data disk is mounted at `/var/lib/private`, where it keeps its data. It can grow (raise `size_gb` and redeploy) but can't be removed: it goes only with the host. To mount it elsewhere, give it a `mount`; it is then bound onto `/var/lib/private` too, so the service doesn't change. A host can have more disks under `data_disks:`, each mounted where it says. See [Data disks](../../networks/README.md#data-disks).

## Files

| File | What it is |
|---|---|
| [defaults/main.yml](defaults/main.yml) | Settings and their defaults |
| [app-settings.yml](app-settings.yml) | How it takes application settings |
| [files/configuration.nix](files/configuration.nix) | The VM's NixOS configuration |
| [secrets.yaml](secrets.yaml), [env.example](env.example) | The local login |
| [templates/jupyter.nix.j2](templates/jupyter.nix.j2) | The hub, its users and kernels |
| [tasks/](tasks/) | prepare, configure (and server-check, the start of a user's server), verify and ports |
