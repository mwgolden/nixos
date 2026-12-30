# Plan: PostgreSQL extensions on postgres hosts

A postgres host can't declare extensions today. Installing one means editing [files/configuration.nix](../../../roles/postgres/files/configuration.nix) by hand, and every database then needs its own `CREATE EXTENSION`, run by hand. This plan adds three settings. `settings.extensions` names the nixpkgs packages to install. `settings.create_extensions` names the SQL extensions to create in each database. The role works out `shared_preload_libraries` for the extensions that need it. It also adds a catalogue of the extensions each NixOS release has, used for checks and for a pick list in the web UI.

## Progress

Done (2026-12-27): every story in [section 7](#7-stories) is built, and the live check passed.

- E1.1 to E1.4: install, create, preload, unfree.
- E2.1: catalogues for 26.05 and 26.11, with 73 and 77 packages for each major version.
- E2.2: checks against the catalogue.
- E2.3: the removal guard. It reads the removed packages' control files on the VM instead of the catalogue, so unfree packages are covered.
- E3.1: name suggestions in the web UI.
- E4.1, live on a throwaway `test` network (router and one postgres 17 VM, NixOS 26.05), destroyed afterwards:
  - `deploy-network` passed, with `extensions: [pgvector, postgis, timescaledb]` and `vector`, `postgis`, `timescaledb` and `pg_stat_statements` created in `postgres`. All four worked in queries: vector distance, `postgis_version()`, `pg_stat_statements`.
  - `shared_preload_libraries` was `timescaledb,pg_stat_statements,auto_explain`: the role's libraries, then the one from the host's application settings.
  - A second deploy changed only the build link and the switch, and created nothing.
  - With `pgvector` taken out while `vector` was still created, the guard stopped the deploy before the switch: "vector (package pgvector) is still created in postgres; DROP EXTENSION it there first, or keep pgvector in settings.extensions." After `DROP EXTENSION vector`, the deploy passed and the record listed only `postgis` and `timescaledb`.
  - Fixed there: the create step now keeps the order the file lists names in.

## 1. What exists

| Area | Today | Gap |
|---|---|---|
| NixOS module | `services.postgresql.extensions = ps: [ … ]` builds the server with the packages named. `ps` is `package.pkgs`, built for the server's major version. Contrib (`pg_stat_statements`, `pgcrypto`, `hstore`, `pg_trgm`, …) ships with the server. | The role never sets it. |
| [postgres.nix.j2](../../../roles/postgres/templates/postgres.nix.j2) | Version, port, `pg_hba` lines, firewall. | No extensions. |
| [Application settings](../../../roles/postgres/README.md#application-settings) | Any `postgresql.conf` parameter, `shared_preload_libraries` included. They are set at `mkOverride 50`, above the role's own definitions. | A preload list typed by hand isn't kept in step with the extensions. |
| [users-apply.yml](../../../roles/postgres/tasks/users-apply.yml) | Schemas, users and grants in `users_database`. | Nothing creates extensions. |
| Checks ([network_config.py](../../../plugins/filter/network_config.py)) | Schema warnings, `check_allowed_networks`. App-settings keys are checked against catalogues for each release (`app_settings_catalogue`, `host_release`). | No check of extension names. |
| Web UI ([forms.tsx](../../../ui/web/src/forms.tsx)) | A list of strings is a chip input. | No suggestions. |

## 2. Settings

```yaml
settings:
  version: 17
  users_database: app
  # nixpkgs packages, from postgresql_<version>.pkgs, built into the server.
  extensions: [postgis, pgvector, pg_cron]
  # CREATE EXTENSION IF NOT EXISTS, per database, after the users step.
  create_extensions:
    - extensions: [vector, postgis, pg_stat_statements]   # database: users_database
    - database: other
      extensions: [pg_cron]
      schema: cron            # optional: CREATE EXTENSION … SCHEMA cron
```

- **Package names aren't SQL names.** `pgvector` installs `vector`, `pgsql-http` installs `http`, and `postgis` installs `postgis`, `postgis_raster`, `postgis_topology` and more. So the two lists are separate. A contrib extension needs only a `create_extensions` entry.
- **`database`** defaults to `users_database`. Without either one, the entry is an error.
- **The database must exist.** It is created by AdventureWorks, by hand or by an app. The deploy stops with a clear message if it doesn't exist, the same way the users step does.

## 3. Design

### 3.1 Install (Nix)

`postgres.nix.j2` renders `extensions = ps: [ ps."postgis" ps."pgvector" ];`. Names are quoted, so `pgsql-http` works. A name that isn't in `ps` fails `nixos-rebuild build`, so the deploy stops before the switch. Changing `settings.version` builds the same names for the new version.

### 3.2 Create (SQL)

Add `tasks/extensions-apply.yml`, run from `configure.yml` after the users step, so a `schema:` it names may already be managed there. For each database:

1. Check the database exists.
2. Check every name is in `pg_available_extensions`. The message names the ones that are missing and lists what the installed packages offer.
3. Run `CREATE EXTENSION IF NOT EXISTS "<name>" [SCHEMA "<schema>"] CASCADE` in one transaction. `CASCADE` adds what it requires (`postgis_topology` needs `postgis`). The task reports changed only when something was created.

Extensions are never dropped or upgraded by the role (decision 3). A name taken out of the list stays in the database.

### 3.3 Preloading

[roles/postgres/extensions.yml](../../../roles/postgres/extensions.yml), a short hand-kept map, says which library each package or contrib extension needs in `shared_preload_libraries`. Examples: `timescaledb`, `pg_cron`, `pgaudit`, `citus`, `pg_squeeze`, `pg_net`, `pg_tle`, and contrib `pg_stat_statements` and `auto_explain`. An extension counts when its package is in `extensions` or its name is in `create_extensions`.

The template sets `shared_preload_libraries` to the union of those libraries and any the host's application settings list, in that order. The setting is written at `mkOverride 40`, above application settings, so a hand-typed value can't drop a library the extensions need. The libraries typed by hand are kept, after the role's. `citus` must come first, and the map says so (`first: true`).

### 3.4 Unfree packages

`timescaledb` (TSL licence) and a few others are unfree in nixpkgs. `postgres.nix.j2` sets `nixpkgs.config.allowUnfreePredicate` to allow exactly the unfree packages listed in `extensions`, by `lib.getName`, and nothing else. Listing the package is the consent (decision 2). A check warns about the licence (3.6).

### 3.5 Removing a package that's still in use

`postgres.nix.j2` writes `/etc/nixlab/postgres-extensions.json`, `{package: store path}`, from Nix (`builtins.toJSON`), so the running system says what it has installed. Before the switch, `configure.yml` reads that file and compares it with the new list. For each package taken out, its SQL names come from its store path's `share/postgresql/extension/*.control`. That path is still on the VM, so no catalogue is needed and unfree packages are covered. The task then looks for those names in `pg_extension` of every database. If one is still created there, the deploy stops before the switch with:

> `vector` (package pgvector) is still created in app; DROP EXTENSION it there first, or keep pgvector in settings.extensions.

Otherwise PostgreSQL would start, and every use of the extension would fail.

### 3.6 Catalogue and checks

`scripts/postgres-extensions [--template <name>]` writes `roles/postgres/extensions.<release>.json`:

```json
{"release": "26.05", "nixpkgs": "cf9d2fb", "versions": {
  "17": {"contrib": ["pg_stat_statements", "pgcrypto", "…"],
         "packages": {"pgvector": {"sql": ["vector"], "version": "0.8.1"},
                      "timescaledb": {"sql": ["timescaledb"], "unfree": true},
                      "…": {}}}}}
```

The script runs in the Nix container, the same way `scripts/app-settings-keys` does. It evaluates `attrNames postgresql_<v>.pkgs` for 16, 17 and 18, with `tryEval` to skip broken and unavailable packages, and reads `meta.license.free`. It gets each package's `outPath` without building it. It lists `share/postgresql/extension/*.control` with `nix store ls --store https://cache.nixos.org`, so nothing is downloaded. The server's own output gives the contrib names. Unfree packages aren't in the cache; their `sql` is left out ("unknown").

Checks, all warnings except where noted:

- **Errors:** `extensions` isn't a list of unique names matching `^[A-Za-z0-9_][A-Za-z0-9_.+-]*$`; a `create_extensions` entry has no `database` and there's no `users_database`; an entry isn't `{database?, extensions, schema?}`; a SQL name is malformed.
- A package isn't in the catalogue for the host's release and `settings.version`. The Nix build would fail. If another version has it, the warning says so.
- A `create_extensions` name is neither contrib nor provided by a listed package. When the catalogue knows a package that provides it, the warning names that package.
- An unfree package: "timescaledb is under a licence nixpkgs marks unfree (TSL); listing it allows it".
- A release with no catalogue is checked against the newest one, with the note app settings use.

### 3.7 Web UI

The settings form gets the catalogue through `/api/schema` (`postgres_extensions: {release: {version: {packages, contrib}}}`). A new form hint, `x-suggest: postgres-packages | postgres-sql`, gives a chip input a `<datalist>` of names for the host's release and `settings.version`. `create_extensions` is a list of mappings, so it gets sub-forms. Its `extensions` chips suggest contrib names plus the SQL names of the packages listed. `tests/test_schema.py` checks that the hint's values are known.

## 4. Docs

The postgres [README](../../../roles/postgres/README.md) gets an "Extensions" section: the two lists, preloading, unfree packages, never dropped, the removal guard and the catalogue script. [networks/README.md](../../../networks/README.md) gets the new form hint. Each story updates the docs for what it adds.

## 5. Decisions

1. **Two lists, not one mapping.** Package names and SQL names differ, and contrib needs no package. Taken.
2. **Listing an unfree package is the consent**, with a warning, rather than a separate `allow_unfree` flag. Taken. A flag would only be typed once next to the same name.
3. **Never `DROP EXTENSION` or `ALTER EXTENSION … UPDATE`.** Dropping takes dependent columns and tables with it. Upgrades after a package bump are left to the admin, and the README shows the query that lists them. Taken.
4. **The role's preload list wins over application settings (`mkOverride 40`), merged with them.** Taken.
5. **No extension step in `postgres-users.yaml`.** A new package needs the Nix switch, which only a deploy does. Taken.

## 6. Tests

Unit tests in `tests/test_pg_extensions.py`: template rendering (install, preload union and order, unfree predicate), the SQL the create step runs, the checks against a fixture catalogue, the removal guard's comparison (a filter), the schema and form hint, and the `/api/schema` field. A `nix eval` of the rendered `postgres.nix` with `pgvector` and `timescaledb` goes in the catalogue story's manual check. The live story deploys to a throwaway test network.

## 7. Stories

| ID | Story | Done when |
|---|---|---|
| E1.1 | **Install.** `settings.extensions` in the schema, defaults and `postgres.nix.j2`; shape errors in `check_postgres_extensions`; README section. | Template renders quoted `ps."…"`; errors tested. |
| E1.2 | **Create.** `settings.create_extensions`; `tasks/extensions-apply.yml` and its SQL template; shape errors and the `database` default. | SQL rendering and checks tested; task wired after users. |
| E1.3 | **Preload.** `roles/postgres/extensions.yml`; the union with the app setting at `mkOverride 40`, `citus` first. | Rendering tested for package, contrib and app-setting cases. |
| E1.4 | **Unfree.** `allowUnfreePredicate` for the listed unfree packages (by `lib.getName`, so it needs no catalogue). | Rendered; `nix eval` of a configuration with `timescaledb` passes. |
| E2.1 | **Catalogue.** `scripts/postgres-extensions` and `extensions.26.05.json` (and 26.11 if a template has it). | Script runs in the container; file committed. |
| E2.2 | **Checks against the catalogue.** Unknown package, unprovided SQL name, unfree licence, version hint, release fallback. | Tested with a fixture catalogue. |
| E2.3 | **Removal guard.** `/etc/nixlab/postgres-extensions.json` from Nix; fail before the switch when a removed package's extensions are still created. | Template and task tested; task wired before the switch. |
| E3.1 | **Web UI suggestions.** `/api/schema` field, `x-suggest` hint, datalist on chips, schema test. | UI builds (Docker), server test passes. |
| E4.1 | **Live check** on a throwaway test network: postgres 17 with `pgvector`, `postgis`, `timescaledb`, `pg_stat_statements`; then remove `pgvector` while `vector` is created (guard stops the deploy); then destroy the network. Needs the user's OK first. | Deploy passes; extensions present; guard fires; cleanup done. |
