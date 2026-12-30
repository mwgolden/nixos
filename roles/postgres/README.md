# PostgreSQL server

A NixOS VM running PostgreSQL, with its database files on a separate data disk. It can optionally load the [AdventureWorks](https://github.com/mwgolden/adventure-works-postgres) sample database, and manage [database users](USERS.md).

```yaml
hosts:
  - name: postgres
    type: postgres
    vm_id: 112
    ip: 10.1.0.12
    data_disk:
      size_gb: 20          # mounted at /var/lib/postgresql
      storage: local-lvm
    settings:
      # All optional; these are the defaults.
      version: 17          # 16, 17 or 18
      port: 5432
      # allowed_networks: [home, lab]   # worked out when unset; see below
      extensions: []       # nixpkgs packages; see Extensions
      adventureworks:
        enabled: false
        database: Adventureworks
```

The defaults, including the AdventureWorks repo and commit, are in [defaults/main.yml](defaults/main.yml).

## Application settings

The rest of `postgresql.conf` is set per host in `app-settings/<network>/<host>.yaml`, beside the network files ([networks/README.md](../../networks/README.md#application-settings)), merged into `services.postgresql.settings`: one parameter per key. They apply on the host's next deploy, and the web UI's host panel edits them.

```yaml
# app-settings/lab/postgres.yaml
shared_buffers: 256MB
work_mem: 16MB
log_min_duration_statement: 500
```

[app-settings.yml](app-settings.yml) lists the keys the role or the NixOS module sets, which are refused: `port` (use `settings.port`), `listen_addresses`, `hba_file` (use `settings.allowed_networks`), `ident_file`, the data folder, sockets and PID file, `log_destination`, `password_encryption`, `ssl` and the `include` directives. Parameters PostgreSQL 17.11 doesn't have, and on/off parameters given something else, are warned about (one catalogue per NixOS release, such as [app-settings-keys.26.05.json](app-settings-keys.26.05.json); `scripts/app-settings-keys --template <name> postgres` after a template's pin changes). The NixOS module also checks `postgresql.conf` when the configuration is built (`checkConfig`), so a misspelled parameter or a bad value stops the deploy before anything changes on the VM. After a deploy that changes them, PostgreSQL must accept connections on its port within a minute, or the VM is rolled back to its previous generation and settings.

## Extensions

`settings.extensions` lists the extension packages to build into the server. Use their nixpkgs names in `postgresql_<version>.pkgs`:

```yaml
    settings:
      extensions: [postgis, pgvector]
```

The packages are built for the server's major version, so after a change to `settings.version` the same names are built for the new one. A name nixpkgs doesn't have stops the deploy at the Nix build, before anything changes on the VM. Contrib extensions (`pg_stat_statements`, `pgcrypto`, `hstore`, `pg_trgm`, …) ship with the server and need no entry.

Package names aren't always the SQL names: `pgvector` installs `vector`, and `pgsql-http` installs `http`. Installing a package only makes its extensions available. Each database still needs `CREATE EXTENSION`, which `settings.create_extensions` runs on every deploy:

```yaml
    settings:
      users_database: app
      extensions: [postgis, pgvector, pg_cron]
      create_extensions:
        - extensions: [vector, postgis, pg_stat_statements]   # in users_database
        - database: other
          extensions: [pg_cron]
          schema: cron      # optional; it must exist
```

| Key | Meaning |
|---|---|
| `database` | The database. Defaults to `settings.users_database`. It must already exist. |
| `extensions` | SQL extension names, from the packages in `settings.extensions` or contrib. |
| `schema` | Optional: `CREATE EXTENSION … SCHEMA <schema>`. Unset, the extension picks, usually `public`. |

The deploy runs this step after the [users](USERS.md) step, so a schema in `settings.schemas` exists by then. It runs `CREATE EXTENSION IF NOT EXISTS … CASCADE` only for the names a database doesn't have yet, and `CASCADE` adds what they require. Before anything is created, it stops if a database doesn't exist or an extension isn't available on the server.

Extensions are never dropped or upgraded. Taking a name out of `create_extensions` leaves the extension in its database: `DROP EXTENSION` it by hand. Taking a package out of `settings.extensions` while a database still has one of its extensions would leave it broken, so the deploy stops before the switch and names the extension and the database. The VM keeps a record of what is installed in `/etc/nixlab/postgres-extensions.json` for that check. After a change to `settings.version`, the check is skipped, because the new version starts with an empty data directory. After a package update, `SELECT name, installed_version, default_version FROM pg_available_extensions WHERE installed_version <> default_version;` lists the ones to `ALTER EXTENSION … UPDATE` in each database.

### The catalogue

`extensions.<release>.json`, one for each NixOS release a template uses, lists the extension packages that release's nixpkgs has for PostgreSQL 16, 17 and 18. It holds each package's version and the SQL extensions it installs, plus the contrib extensions the server ships with. Validation checks the names against the catalogue for the host's template's release and `settings.version`. It warns about a package nixpkgs doesn't have for that version (with the version that has it, the package a SQL name comes from, or the closest name), one that is broken there, an unfree licence, and a `create_extensions` name that neither contrib nor a listed package provides. The web UI suggests names from it. Deploys don't need it. `scripts/postgres-extensions --template <name>` makes it from the template's pin. Run it again after a pin changes. It builds and downloads nothing: it evaluates the packages and lists their control files from `cache.nixos.org`. Unfree packages aren't in that cache, so their SQL names are unknown.

### Unfree packages

A few extensions are under licences nixpkgs marks unfree, such as `timescaledb` (Timescale License). nixpkgs refuses to build an unfree package unless told to. Listing one in `settings.extensions` is that consent: `postgres.nix` allows exactly the packages listed, if they are unfree, and nothing else on the VM. `timescaledb-apache` is the Apache-licensed build without the TSL features.

### Preloaded libraries

Some extensions refuse to work unless their library is in `shared_preload_libraries`: `timescaledb`, `pg_cron`, `pgaudit`, `citus`, `pg_squeeze`, `pg_net`, `pg_tle`, `pg_duckdb`, `pg_auto_failover`, VectorChord and contrib's `pg_stat_statements`. The role adds them itself, for the packages in `settings.extensions` and the contrib names in `settings.create_extensions`. Their libraries are listed in [extensions.yml](extensions.yml).

Libraries that are only optional, such as `auto_explain` and `pg_hint_plan`, go in the host's [application settings](#application-settings) as `shared_preload_libraries`. When the role adds libraries too, the value is the role's list followed by the application settings' (each once, `citus` first). It is set above application settings, so a value typed there can't drop a library an extension needs. A change to the list restarts PostgreSQL on the deploy's switch.

## Admin login

Copy [env.example](env.example) to `secrets/<network>/<host>.env`, such as `secrets/lab/postgres.env`:

```bash
POSTGRES_ADMIN_USER=pgadmin
POSTGRES_ADMIN_PASSWORD=...
```

The user name may contain lowercase letters, digits and underscores. The deploy creates this user as a superuser and sets its password on every run, so to change it, edit the file and redeploy. The password is sent over SSH and kept out of Ansible's output and the NixOS configuration.

## Deploying

```bash
source proxmox/.env
ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=postgres
```

Besides the steps every host goes through, the deploy:

1. Adds the data disk (scsi1, serial `postgres-data`) and formats it as ext4 if it has no filesystem yet.
2. Checks the disk is mounted at `/var/lib/postgresql` and PostgreSQL is running.
3. Creates or updates the admin user.
4. Loads AdventureWorks, if enabled.
5. Creates the [database users](USERS.md) and schemas and grants their access, if `settings.users_database` is set. To apply a change to users without a full deploy, run `playbooks/postgres-users.yaml`.
6. Creates the [extensions](#extensions) in `settings.create_extensions`.
7. Checks the port accepts connections (from the router, on an isolated network) and prints how to connect.

## Connecting

On a home network:

```bash
psql -h 192.168.1.12 -U pgadmin -d postgres
```

On an isolated network, VMs on it and VPN clients connect to `postgres.lab.home.arpa`. From home, forward the port in the host's entry and redeploy postgres and the router:

```yaml
    expose:
      - port: 5432
```

```bash
psql -h 192.168.1.13 -U pgadmin -d postgres
```

On the VM itself, the `postgres` system user connects without a password: `sudo -u postgres psql`.

## Who may log in

`settings.allowed_networks` lists where password logins over TCP are allowed from, as network names (from `networks/`) or subnets. Left unset, it is:

- the host's own network,
- its router's VPN, if the network has one,
- the upstream network (home), once the host has `expose:` entries, since forwarded connections keep their home address,
- the WAN address of each isolated network's router whose hosts reach it with `reach:`, since the router masquerades them,
- each host on another home network whose `uses:` names it ([networks/README.md](../../networks/README.md#dependencies)), at its own address.

The firewall opens the port to everyone who can reach the VM; `pg_hba.conf` decides who may log in.

## Data disk

The database files are on their own disk, separate from the operating system.

- **Growing:** raise `data_disk.size_gb` and redeploy. The disk grows in Proxmox, then the filesystem grows while PostgreSQL keeps running.
- **Shrinking isn't possible.** Proxmox can't shrink disks, so the deploy stops if the size is smaller than the current disk.
- **Redeploys never wipe it.** It is only formatted if it has no filesystem yet.
- **Removing it isn't possible** either: it goes only with the host.
- **Somewhere else:** give it a `mount`. It is mounted there and bound onto `/var/lib/postgresql`, so nothing else changes. Moving a deployed disk's mount needs a restart ([Moving a mount](../../networks/README.md#moving-a-mount)).
- **More disks** go under `data_disks:`, each mounted where it says ([Data disks](../../networks/README.md#data-disks)).

If the disk is missing at boot, the VM still starts and you can SSH in, but PostgreSQL won't start. That stops it writing a new, empty database onto the system disk.

## Moving to another NixOS release

A template move (`playbooks/move-template.yaml`) stops PostgreSQL while it takes its snapshot (`postgres_move_quiesce`). A new release brings another glibc, whose collation can sort text differently, so after the move's reboot `tasks/after-reboot.yml` reindexes each database made with another collation version and records the system's (`REINDEX DATABASE`, then `ALTER DATABASE ... REFRESH COLLATION VERSION`). The major version doesn't change with a move: that is `settings.version`.

## AdventureWorks sample database

Set `settings.adventureworks.enabled: true` and redeploy. The deploy downloads the repo on the VM at the commit in `settings.adventureworks.version`, creates the database owned by the admin user, and runs `install.sql`. It takes a few minutes, and the download is deleted afterwards.

- It only loads if the database doesn't exist yet, so redeploys never overwrite it. To reload, drop the database and redeploy.
- If the import fails, the partly loaded database is removed, so the next run starts fresh.
- Some `\copy` lines in that repo's `install.sql` point to `X.csv` instead of `./data/X.csv`. The deploy links the CSV files next to `install.sql`, so both forms work.

## Making changes

Edit the host's entry or the files here and redeploy. An existing VM is updated in place.

- **Port or allowed networks:** change them under `settings:`. The firewall follows the port. If the host is exposed, change its `expose:` port to match.
- **Version:** changing `settings.version` on an existing server starts a new, empty data directory next to the old one (such as `/var/lib/postgresql/18`). It doesn't migrate data, so dump and restore first.
- **NixOS settings:** edit [files/configuration.nix](files/configuration.nix). Leave the hostname, addresses, version and port out; they come from the network file.
- **Address or network:** change `ip`, or move the entry to another network file, and redeploy. The data disk moves with the VM. See [Moving a VM between networks](../../README.md#moving-a-vm-between-networks).

## Files

| File | Purpose |
|---|---|
| `files/configuration.nix` | NixOS configuration: PostgreSQL and the data disk mount |
| `templates/postgres.nix.j2` | Generated settings: version, port, allowed networks, extensions, firewall |
| `templates/users.sql.j2` | SQL for [database users](USERS.md) |
| `templates/extensions.sql.j2` | SQL for [`create_extensions`](#extensions) |
| `env.example`, `users-env.example` | Templates for the admin and users' secrets files |
| `extensions.yml`, `extensions.<release>.json` | The libraries extensions [preload](#preloaded-libraries); the [catalogue](#the-catalogue) of extension packages, made by `scripts/postgres-extensions` |
| `app-settings.yml` | How [application settings](#application-settings) are merged, and the keys the role sets. `app-settings-keys.<release>.json` is the catalogue of known keys, one per NixOS release, |
| `tasks/` | `prepare.yml` (secrets), `configure.yml` (disk, switch, admin, AdventureWorks, users), `users-prepare.yml` and `users-apply.yml` (database users, also used by `playbooks/postgres-users.yaml`), `extensions-guard.yml` and `extensions-apply.yml` ([extensions](#extensions)), `verify.yml`, `ports.yml` |

## Removing it

```bash
ansible-playbook playbooks/destroy-host.yaml -e network=lab -e host=postgres
```

This permanently deletes the VM, its data disk and every database on it. It asks you to type the host name. Remove the entry from the network file too, or the next deploy creates it again.
