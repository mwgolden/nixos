# Plan: secrets used by more than one host

The [Spark](../SPARK.md), [k3s](K3S.md), [RabbitMQ](RABBITMQ.md), [Kafka](KAFKA.md) and [Jupyter](JUPYTER.md) plans all have hosts that need another host's secret, or a secret per declared user. This plan settles how, once, so each of them can point here instead of solving it again.

Mostly it describes what `host_secrets` already does. Three small stories add what's missing.

## The rule

**Connections may cross networks. Secrets are never copied across networks by the project.**

- **Traffic** between networks uses what exists: transit `reach:`, upstream `reach:`, `expose:` with `from:`, DMZ hosts, and the proxy's routes. Submitting Spark jobs to a Connect server on another network, opening a Jupyter hub from home or across a transit gateway, and producing to Kafka from a DMZ host are all allowed, wherever a route and a rule open them.
- **Secrets** stay in their own network's store, and the project only ever moves a value within one network. The validation rule that already exists says the same: "A network keeps its secrets in its own OpenBao, never another network's" ([network_config.py](../../../plugins/filter/network_config.py)). When a host on network B needs a credential for something on A, that credential is put into **B's** store by hand. A person copying it is a decision someone made. A deploy copying it would quietly join the two networks' trust.
- **What people type** (a Jupyter user's LDAP password, a Spark Connect token pasted into a laptop's notebook) involves no store at all.
- **Certificates aren't secrets.** A host may trust another network's CA certificate: one root for every network with `pki.provider: openbao`, or a copy of the other network's `<proxy>-ca.crt` with the proxy's internal CA. The deploy may copy those.

## How it works today

`host_secrets` ([roles/host_secrets/tasks/main.yml](../../../roles/host_secrets/tasks/main.yml)) runs on the machine doing the deploy, not on the VM. It reads `<network>/<name>` from the network's OpenBao, or `secrets/<network>/<name>.env` without one. The role then writes what it needs to the VM as root-only files.

| What | Today |
|---|---|
| The name read | `host_secrets_name`, the host's own name by default. Any host on the same network can be named. `gitea_runner` reads its gitea's admin login this way ([prepare.yml](../../../roles/gitea_runner/tasks/prepare.yml)). |
| The deploy token | `create/read/update` on `<network>/data/*` (`openbao_deploy_token`): every host of its network, no other network. |
| Secrets made | Only when a host reads its own name: `host_secrets_spec` comes from `roles/<type>/secrets.yaml`, and is empty for another host's name. Keys need `default:` or `generate:`. |
| A second set | postgres keeps user passwords at `<host>-users`, filled by hand today ([users-prepare.yml](../../../roles/postgres/tasks/users-prepare.yml)). |
| VMs reading at runtime | Each VM's read token covers exactly its own paths (`<host>`, and `<host>-users` for postgres). A VM can't read another host's secrets, and none of the plans need it to. |

## The three cases

| Case | Example | How |
|---|---|---|
| **A cluster's shared secret, same network** | RabbitMQ's Erlang cookie; the k3s join tokens; Spark's auth secret; Kafka's admin password | The first node's `secrets.yaml` makes it. The others read it with `host_secrets_name: <first node>`, as `gitea_runner` does. Every one of these clusters is refused across networks by its own validation, so this is always one network. [Story 1](#1-reading-another-hosts-secrets) |
| **A secret per declared entry** | RabbitMQ and Kafka users, Jupyter's local users | At `<host>-users`, with a spec built from the settings and generated on first deploy. [Story 2](#2-secrets-per-declared-entry) |
| **A credential for a host on another network** | a Jupyter `connections:` entry naming `shared.kafka`; a Spark Connect token for a driver on another network | A key in the consumer's own `secrets.yaml` marked `hand:`. It's never generated; the deploy stops until someone puts it there, and says where the value lives. [Story 3](#3-credentials-from-another-network) |

The roles decide by the target's network: the same network reads the target's secret (case 1), another network asks for a `hand:` key (case 3). The network file says nothing extra. Validation names which one applies.

## Stories

Each story is committed and pushed when done, with tests. The `openbao-ops` skill's rules apply to all three. Story 1 needs no OpenBao change, and stories 2 and 3 only change what a deploy writes inside paths it already may.

### 1. Reading another host's secrets

- Document in [secrets/README.md](../../../secrets/README.md) and [roles/README.md](../../../roles/README.md) that a role reads another host's secrets on its network with `host_secrets_name`, as `gitea_runner` does. The target must have been deployed first, so its secrets exist. The reader's `host_relations` edge to it gives that order, and the reader's hint says to deploy it.
- **Rotation:** a value changed on the first node only reaches the others on their next deploy, and a cluster with two cookies or two tokens breaks. Add `host_secrets_readers` in `network_config.py`: the hosts whose relation edges say they read a host's secrets. The first node's deploy then says "redeploy these hosts too" when its secrets changed since the last deploy, as it already does for routers after `expose:` changes.
- Tests: the readers filter, and a test of the `gitea_runner` read that guards the pattern.
- This is the first story of whichever of the five plans needs it first: Spark 1.3, k3s 1.3, RabbitMQ 2.1 or Kafka 2.1.

### 2. Secrets per declared entry

- A role passes its own `host_secrets_spec` with `host_secrets_name: <host>-users`. The spec is built from its settings, such as `{RABBITMQ_USER_ALICE_PASSWORD: {generate: password, length: 32}}`. `host_secrets_spec` is a role default, so this should need no change to `host_secrets`: check that, and that the value is made into OpenBao or a new `secrets/<network>/<host>-users.env`.
- Key names come from entry names by a filter, `host_secrets_key(prefix, name)`: uppercase, with anything but letters and digits as `_`. Validation refuses two entries that give the same key.
- A removed entry's key stays in the store, since secrets are never deleted. The role ignores keys it doesn't declare, and the README says how to delete one by hand (`bao kv patch`, or editing the file).
- The per-host read token stays as it is: VMs don't read these at runtime.
- Tests, with the `openbao-ops` review. This is the first story of whichever needs it first: RabbitMQ 3.1, Kafka 3.1 or Jupyter 3.3.

### 3. Credentials from another network

- A new rule in `secrets.yaml` and in role-built specs: `{hand: "<where the value comes from>"}`. `host_secrets_generate` doesn't make it. Today a key with neither `default:` nor `generate:` raises an error, so this is a change to the filter.
- **When it's missing,** the deploy stops before anything changes and names the key, the host on the other network, and the command that shows the value there (`bao kv get <network>/<host>` with that OpenBao's `BAO_ADDR`). It doesn't run that command itself.
- **When it's there,** it is used like any other secret. Its value is never compared with the original, since the deploy may not read the other network's store.
- Roles add `hand:` keys for each connection to another network: Jupyter's `connections:` and `spark.connect`, and Spark's `s3:` when its garage is elsewhere (that one is entered by hand already, Spark plan decision 9). The keys are named after the target, such as `CONN_SHARED_KAFKA_USER` and `CONN_SHARED_KAFKA_PASSWORD`.
- Validation of the connection itself is unchanged: it needs a route and a rule (`reach:`, transit tables), as any `uses:` does.
- Tests: the filter's new rule, the stop message, and a role spec with one same-network and one other-network connection. This is the first story of whichever needs it first: Jupyter 2.2 or 3.1.

## What the five plans change

| Plan | Same network (story 1) | Per entry (story 2) | Other networks (story 3) |
|---|---|---|---|
| Spark | workers and drivers read the master's auth secret and S3 key | | the S3 key when the garage is on another network (by hand already) |
| k3s | joining servers read the server token, agents the agent token | | |
| RabbitMQ | joining nodes read the cookie and logins | declared users | |
| Kafka | joining nodes read the admin and app logins | declared users | |
| Jupyter | `connections:` and `spark.connect` on the same network read the target's login or token | local users | `connections:` and `spark.connect` on another network |

## Out of scope

- Copying secrets between networks automatically, in either direction.
- VMs reading other hosts' secrets at runtime. The read tokens stay per host.
- Per-person credentials on targets: a Jupyter user getting their own Kafka login. That would need the target's deploy to make users for another host, which is a separate design.
