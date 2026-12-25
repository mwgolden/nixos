# Spark common

The Nix the Spark roles share ([spark_master](../spark_master/README.md), [spark_worker](../spark_worker/README.md) and [spark_driver](../spark_driver/README.md)). It isn't a host type. Each of those roles renders [templates/spark.nix.j2](templates/spark.nix.j2) to `/etc/nixos/spark.nix` itself (docs/plans/NEW-ROLES-DEVELOPMENT.md, F3). `scripts/check-eval.sh` renders it for each type too.

The template takes `spark`, the host's configuration from the `spark_node` filter ([plugins/filter/spark.py](../../plugins/filter/spark.py)): its kind, its master's address and port, the cluster's Spark version, the `spark-defaults.conf` keys the role works out, the daemon's environment, the web UI ports, and the firewall rules that let only the cluster's hosts in.

It sets `services.spark`'s package from the cluster's version and its `confDir` to a `spark-defaults.conf` built from those keys and the host's application settings (`nixlab.spark.settings`), and turns on the master or worker service with its address and ports.

Its tasks are the roles' shared steps: [tasks/read-secret.yml](tasks/read-secret.yml), a worker's or driver's `prepare.yml` reading its master's secret; [tasks/install-secret.yml](tasks/install-secret.yml), every role's `configure.yml` writing it before the switch; and [tasks/client.yml](tasks/client.yml), a host that runs applications (a driver host, or a master with `driver:`) running a small job after it.

## The cluster's secret

Every JVM of a cluster authenticates with one shared secret (`spark.authenticate`), and their RPC is encrypted (`spark.network.crypto.enabled`). Spark takes the secret from `_SPARK_AUTH_SECRET` in its environment; `spark.authenticate.secret.file` is only honoured on Kubernetes, and `spark.authenticate.secret` in `spark-defaults.conf` would put it in the Nix store. So each role writes `/etc/nixlab/spark/auth.env`, root-only, from the master's `SPARK_AUTH_SECRET`, and the services read it with systemd's `EnvironmentFile`. A worker hands it on to the executors it starts. A driver is different: it insists on `spark.authenticate.secret` in its own configuration. So on a host that runs applications, `spark-client-conf.service` writes `/run/spark-client/spark-defaults.conf` at boot, the store's file with the secret added, readable by the `spark` group, and `pyspark` and `spark-submit` there read it.
