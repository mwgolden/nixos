# RabbitMQ

A NixOS VM running [RabbitMQ](https://www.rabbitmq.com/) 4: an AMQP message broker, with its metadata, quorum queues and streams on a data disk, the management UI, and Prometheus metrics.

**Being built** ([docs/plans/RABBITMQ.md](../../docs/plans/RABBITMQ.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)). Network files can plan rabbitmq hosts, and validation checks them, but the deploy refuses until story 1.2 is done.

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

Validation refuses a node with no AMQP listener and two of its ports that are the same (Erlang's 4369 and 25672 included). It warns when plain AMQP is forwarded out of the network or reached from another one, and when the management UI is forwarded without `from:`.

## Secrets

Made by the first deploy ([env.example](env.example)): `RABBITMQ_ERLANG_COOKIE` (Erlang distribution's), the management login `RABBITMQ_ADMIN_USER` and `RABBITMQ_ADMIN_PASSWORD`, and an application user `RABBITMQ_USER` and `RABBITMQ_PASSWORD`.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration, with the data disk |
| `secrets.yaml`, `env.example` | Its secrets |
| `tasks/` | prepare, configure, verify, ports |
