# Secrets

Credentials for each host, one folder per network. On the [home core](../README.md#the-home-core) this folder is on the UI machine, at `/var/lib/nixlab/nixos/secrets/`, as part of its bootstrap set, and a workstation has none ([below](#on-the-home-core)).

```text
secrets/<network>/<host>.env           # read by the host's deploy, or imported into the network's OpenBao (below)
secrets/<network>/<host>-users.env     # postgres only: database user passwords
secrets/<network>/<openbao>-init.json  # written by deploys: OpenBao's unseal keys and root token
secrets/<network>/<openbao>-tls.crt    # written by deploys: what clients trust to reach OpenBao (tls: self-signed or pki)
secrets/<network>/<openbao>-pki-root.crt       # written by deploys: its TLS root (settings.pki), the one file your machines trust
secrets/<network>/<openbao>-pki-<net>.crt      # written by deploys: its intermediate for network <net>
secrets/<network>/<openbao>-ssh-user-ca.pub  # written by deploys: its SSH user CA's public key
secrets/<network>/<openbao>-ssh-host-ca.pub  # written by deploys: its SSH host CA's public key
secrets/<network>/<openbao>-deploy-token     # written by deploys: the token other deploys read secrets with
secrets/<network>/<openbao>-admin-token      # written by deploys: the nixlab-admin token deploys use in place of the root token
secrets/<network>/<openbao>-nixlab-ui-pki-token  # written by deploys: the UI machine's token for its own HTTPS certificate
secrets/<network>/<openbao>-identity.json    # written by deploys: the OpenBao deploys expect (cluster ID, CA fingerprints)
secrets/<network>/<host>-read-token          # written by deploys: a host's read-only token, also on the VM
secrets/<network>/backups/                   # written by backups: OpenBao snapshots
secrets/<network>/<proxy>-ca.crt       # written by deploys: the proxy's own root certificate (pki: proxy-internal)
secrets/<network>/vpn/                 # written by deploys: WireGuard keys and client files
```

Everything here except this README is gitignored. Each file holds `KEY=value` lines. `export ` and quotes around values are optional.

**You don't have to write them.** For host types with a `roles/<type>/secrets.yaml` (all in the table but workstation), a deploy makes each secret the host is missing: a default such as the admin's user name, or a random password or key. It puts them where the host's secrets live: this folder, with `<host>.env` created readable only by you, or OpenBao when the network keeps its secrets there, without a file. It never replaces a value that exists, and a key a type gains later is added alone. The deploy names the keys it made, never their values. To choose your own, write the file, or change the value in OpenBao, before the first deploy or afterwards, then deploy the host again. The `env.example` files show the same keys, for writing them by hand. Postgres' `<host>-users.env` and the workstation's file are never made: they hold your own choices.

| Host type | File | Example |
|---|---|---|
| gitea | `<host>.env`: the admin login | [roles/gitea/env.example](../roles/gitea/env.example) |
| gitea_runner | none: it reads its gitea host's admin login to get a registration token | |
| postgres | `<host>.env`: the admin login | [roles/postgres/env.example](../roles/postgres/env.example) |
| postgres | `<host>-users.env`: one `<USER>_PASSWORD` per user | [roles/postgres/users-env.example](../roles/postgres/users-env.example) |
| garage | `<host>.env`: the S3 access key | [roles/garage/env.example](../roles/garage/env.example) |
| ldap | `<host>.env`: the admin password and JWT secret | [roles/ldap/env.example](../roles/ldap/env.example) |
| nats | `<host>.env`: the client login | [roles/nats/env.example](../roles/nats/env.example) |
| jupyter | `<host>.env`: the hub's local login; `<host>-users.env`: `local_users`' passwords. Both made by the deploy | [roles/jupyter/env.example](../roles/jupyter/env.example) |
| k3s_server | `<host>.env`: the cluster's join tokens, on its first server; made by the first deploy | [roles/k3s_server/env.example](../roles/k3s_server/env.example) |
| spark_master | `<host>.env`: the cluster's shared authentication secret; made by the first deploy | [roles/spark_master/env.example](../roles/spark_master/env.example) |
| spark_driver | `<host>.env`: its Spark Connect token; made by the first deploy | [roles/spark_driver/env.example](../roles/spark_driver/env.example) |
| rabbitmq | `<host>.env`: the Erlang cookie, the management login and an application user; `<host>-users.env`: a password per user of `settings.users`; both made by the first deploy, and read by the nodes that join it | [roles/rabbitmq/env.example](../roles/rabbitmq/env.example) |
| kafka | `<host>.env`: the `admin` super user's password and an application user; `<host>-users.env`: a password per user of `settings.users`; both made by the first deploy | [roles/kafka/env.example](../roles/kafka/env.example) |
| monitoring | `<host>.env`: Grafana's admin password and secret key | [roles/monitoring/env.example](../roles/monitoring/env.example) |
| workstation | `<host>.env`, optional: the user's password hash, and secret environment variables (`WORKSTATION_ENV_<NAME>`) | [roles/workstation/env.example](../roles/workstation/env.example) |

These files are written by deploys, not by you:

- `<proxy>-ca.crt`: the root certificate of a [proxy](../roles/proxy/README.md#https) on a network without `security.pki` from an OpenBao, for your machines to trust. Not secret. No longer written, nor needed, once the network uses an OpenBao root.
- `<openbao>-init.json`: an [OpenBao](../roles/openbao/README.md#unseal-keys-and-root-token) host's unseal keys and root token, made on its first deploy. Without it a sealed OpenBao can't be opened, so back it up elsewhere. Never overwritten.
- `<openbao>-tls.crt`: what clients trust to reach an [OpenBao](../roles/openbao/README.md#https) host over HTTPS (`BAO_CACERT`): its certificate with `tls: self-signed`, replaced when it makes a new one; a copy of its network's TLS root with `tls: pki`. Not secret.
- `<openbao>-pki-root.crt`: the [TLS root](../roles/openbao/README.md#tls-certificates) of an OpenBao host with `settings.pki`. Trust it once on your machines; it covers every network that uses it. Not secret, but guarded like the SSH CA keys: a deploy stops if OpenBao's root no longer matches it.
- `<openbao>-pki-<net>.crt`: that root's intermediate for network `<net>`. Hosts' deploys check their certificates against it. Rewritten when the intermediate is signed again.
- `<openbao>-ssh-user-ca.pub`: the public key of an OpenBao host's [SSH user CA](../roles/openbao/README.md#ssh-certificates). Not secret, but the deploys of every network that trusts the CA write it onto their hosts, so it is never overwritten: a deploy stops if the CA's key no longer matches it.
- `<openbao>-ssh-host-ca.pub`: the public key of an OpenBao host's [SSH host CA](../roles/openbao/README.md#ssh-host-certificates), which your SSH client trusts through `scripts/ssh-cert --trust-hosts`. Guarded the same way.
- `<openbao>-deploy-token` and `<host>-read-token`: an OpenBao host's [tokens](../roles/openbao/README.md#the-networks-tokens) for its network's deploys, and for each host to read its own secrets. Secret. Made again when missing or revoked.
- `<openbao>-admin-token`: the [`nixlab-admin` token](../roles/openbao/README.md#the-admin-token). Deploys use it for everything they used the root token for, except the few requests kept for root. Secret. Made again when missing or refused.
- `<openbao>-nixlab-ui-pki-token`: the UI machine's token, which may only ask `pki-nixlab/issue/ui` for the UI's HTTPS certificate. Secret. Renewed by the UI machine's daily `nixlab-ui-cert` timer.
- `<openbao>-identity.json`: the [identity](../roles/openbao/README.md#its-identity) of the OpenBao that deploys expect, its `cluster_id` and its CAs' fingerprints. A different OpenBao at the address stops every deploy that would use it. Not secret. Move it away only to accept a new OpenBao on purpose.
- `backups/<openbao>-<time>.snap`: [snapshots](../roles/openbao/README.md#backups) of an OpenBao. Encrypted, but restoring one needs `<openbao>-init.json`; keep both, off this machine.
- `vpn/`: the router's [VPN](../roles/router/README.md#vpn) keys, made on the first deploy and kept after that. `<name>.key` files are private keys. `<peer>.conf` files are ready-to-use client configurations, and contain the peer's private key. Deleting `<router>.key` makes a new router key on the next deploy, and every client file has to be handed out again. A peer taken out of `settings.vpn` loses its `.key`, `.pub` and `.conf` on the router's next deploy, and so does the key the deploy made for a peer that now brings its own `public_key`: a peer added later with the same name gets a new key. Removing `settings.vpn` altogether keeps the folder, router key included.

Proxmox and SSH key settings are still in `proxmox/.env`.

The files that aren't secret (`-pki-` certificates, `-tls.crt`, the SSH CA keys and `-identity.json`) are also committed by each OpenBao deploy to `public/<network>/` in the network repository, for workstations that have no `secrets/`.

## Networks with an OpenBao host

A network with a host of type [openbao](../roles/openbao/README.md) keeps its hosts' secrets there, and the `.env` files become a way to put secrets in rather than where they live. Each host's secrets are at `<network>/<host>` in a KV version 2 mount named after the network (postgres users at `<network>/<host>-users`), with the same keys as the file, so the `env.example` files still describe them. `deploy-network` deploys the router first, then the openbao host, then the rest. Networks without an openbao host read only the files.

On every deploy of a host, [roles/host_secrets](../roles/host_secrets/tasks/main.yml) does this:

| File | OpenBao | What happens |
|---|---|---|
| exists | nothing yet | **Imported:** the file's values are written to OpenBao, and the deploy says you can delete the file. |
| any | has the secret, same as the file or no file | **Read from OpenBao.** |
| differs | has the secret | **Stops**, naming the keys that differ (never the values). `-e secrets_push=true` makes the file win: it is written as a new version, and `bao kv rollback` brings the old one back. |
| missing | nothing | **Made in OpenBao** from the type's `secrets.yaml`, without a file. For a type without one, it stops, with the usual hint to copy `env.example`. |
| exists, or OpenBao has some | with keys missing | The missing ones are made and added to both, so they still agree. |

To change a secret afterwards, either `bao kv patch <network>/<host> KEY=value` and redeploy the host, or edit the file and redeploy with `-e secrets_push=true`. To read one: `bao kv get <network>/<host>` (see [Using OpenBao](../roles/openbao/README.md#using-openbao) for `BAO_ADDR` and `BAO_TOKEN`).

The deploy reaches OpenBao with the network's deploy token (`<openbao>-deploy-token`), or the root token from `<openbao>-init.json` until that exists, through the network's router on an isolated network. When it can't:

| State | What the deploy does |
|---|---|
| No openbao host in the network file | Files only, as above |
| An openbao host listed, but no `-init.json` yet (never deployed) | Files only, with a warning that OpenBao isn't deployed yet. This lets one host be deployed before OpenBao. |
| `-init.json` exists, but OpenBao is unreachable or sealed (it comes up sealed after a reboot) | Stops: deploy the openbao host first, which unseals it. There is no fallback to the file, which might be stale. |
| The root token was revoked | Stops, with the hint to make a new one (`bao operator generate-root`) |

What stays a file, on purpose: `<openbao>-init.json` (it unlocks OpenBao, so it can't live in it), `<proxy>-ca.crt`, the `-pki-` certificates and `vpn/` (written by deploys, handed to your own machines), and `proxmox/.env`.

Destroying the openbao host deletes every secret in it: any host whose `.env` file you deleted after the import then has no secrets anywhere. Destroying a host leaves its `<network>/<host>` secret, as it leaves the file. Moving a host to another network, or renaming a network, means its secrets are looked up in the new network's store, as with files; see [MOVING-HOSTS.md](../docs/MOVING-HOSTS.md#secrets-are-found-by-name).

## Secrets per declared entry

Hosts that declare users in their settings keep one password per user in a second set, `<host>-users` (`secrets/<network>/<host>-users.env`, or `<network>/<host>-users` in OpenBao), made random by the first deploy that declares the user and kept after: postgres's users (filled by hand), and those of later types ([docs/plans/completed/HOST-SECRETS-SHARING.md](../docs/plans/completed/HOST-SECRETS-SHARING.md), story 2). A removed user's password stays there until you delete it.

## Secrets another host reads

Some hosts' deploys read another host's secrets, on the same network, because their network file ties them together ([docs/plans/completed/HOST-SECRETS-SHARING.md](../docs/plans/completed/HOST-SECRETS-SHARING.md)):

| Host | Reads | Why |
|---|---|---|
| gitea_runner | its gitea's `GITEA_ADMIN_USER` and `GITEA_ADMIN_PASSWORD` | to get a registration token |
| k3s_agent | its cluster's first server's `K3S_AGENT_TOKEN` | to join the cluster |
| spark_worker, spark_driver | its master's `SPARK_AUTH_SECRET` | every JVM of a cluster authenticates with it |

A Spark driver whose executors run on a k3s cluster (`manager: kubernetes`) reads no store: its deploy reads its service account's token from the cluster's first server, where the cluster made it ([roles/spark_driver](../roles/spark_driver/README.md#executors-on-kubernetes)).

Nothing is made for the reader, so the host it reads must be deployed first; deploys put it first anyway. A secret changed on the host that's read only reaches the readers on their next deploy, and the host's deploy names them when it sees the change.

Secrets are never read across networks. A host that uses a service on another network gets its own copy of the credential, in its own network's store: its deploy stops before anything changes, naming the key to add (such as `CONN_SHARED_KAFKA_PASSWORD`) and where its value is on the other network (`bao kv get shared/kafka`), and goes on once it's there. Copy it again by hand when the other network's changes.

## On the home core

The UI machine holds this folder and runs every deploy, so the files above are made there. Home's hosts keep their secrets in `home.openbao` (`home/<host>`), and their `.env` files are only a way to put values in.

- **Seeing and changing secrets:** on the UI's **Secrets** page (admins only). It lists where each host's secrets are and which keys are set, never the values. Showing or changing a host's values asks for a fresh code from your authenticator app, and is logged to `ui-state/secrets.log` with the account and the keys, never the values. After a change, deploy the host to use it.
- **Backup:** **Download backup…** on the same page gives one `.tar.gz` holding all of the following:
  - this folder, including OpenBao's unseal keys and root token;
  - `proxmox/.env` and its key files;
  - the UI's accounts;
  - each host's secrets as OpenBao holds them.

  It isn't encrypted. Keep it somewhere that is neither the UI machine nor OpenBao, and take a new one after changes. It includes the OpenBao snapshots in `secrets/<network>/backups/`, so run `openbao-backup.yaml` first for a current one.
- **A workstation** keeps no `secrets/` once it has moved to the core ([MIGRATING-TO-HOME-CORE.md](../docs/MIGRATING-TO-HOME-CORE.md), step 8). It trusts home's TLS root and SSH host CA from `public/home/` in a clone of the network repository.
