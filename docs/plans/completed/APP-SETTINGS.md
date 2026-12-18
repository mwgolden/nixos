# Plan: application settings outside the network file

A host's `settings:` in its network file only takes what its type's schema lists ([networks/schema/](../../../networks/schema/), `additionalProperties: false`). Each new application setting therefore needs a code change: the schema, the role's defaults, its NixOS template, a test, the README, a merge, an update of the UI machine, and only then the edit and a deploy. Gitea's import settings went that way (`migrations_allow_local_networks` and `migrations_allowed_domains`, commit `9ba910c`, now on `main`) for two lines of `app.ini`.

This plan adds **application settings**: per-host values for the application's own configuration (gitea's `app.ini`, grafana's `grafana.ini`, …), kept beside the network file in the network repository and edited from the web UI. NixOS picks them up at the next deploy of that host. Setting a new key needs no code change.

Nothing here replaces `settings:`. Those stay for what the project works things out from (ports, HTTPS, routes, firewall rules, URLs). Application settings are for everything the project doesn't need to understand.

## Progress

Done, phases 1–7 (2026-12-17), on `feature/app-settings`. Decided with the owner (2026-12-17): a file per deployed host (decision 1), what viewers see (decision 8), deploys show what changed (decision 9), `migrations_*` moves to application settings (decision 10), and three layers of checking the values: a catalogue of known keys (decision 11), the application's own check before the switch (decision 12), and a rollback when the service fails after the switch (decision 13). Phase 7, a Claude skill for adding hosts and host types, was added at the owner's request the same day. The plan was checked against the code on `feature/app-settings` the same day; the places that only read top-level `*.yaml` files, the single-file save path, and the health check's place in the deploy are covered in section 5.

- [x] Phase 1: storage, inventory and validation. Read by `roles/network_config`, `ui/server/networks.py`, the release checks (`committed_app_texts`) and the UI machine's first install; checked by `network_config_errors`/`_warnings`; on each host as `app_settings` and `app_settings_option`. Gitea's spec and catalogue (gitea 1.27.3, 758 keys in 101 sections). Tested in `tests/test_app_settings.py`, and through `validate-network.yaml` against a scratch folder: a reserved key fails it, a misspelled section warns with the right one.
  - Found in the pinned nixpkgs (nixos-26.05): the gitea module writes `APP_NAME`, `RUN_USER`, `RUN_MODE` and `WORK_PATH` itself, before `generators.toINI` of `settings`, so section-less keys can't be set at all; depth 2 refuses them. It fills `[database]`, `[repository] ROOT`, `[lfs] PATH`, `[packages] CHUNKED_UPLOAD_PATH`, `[log] ROOT_PATH` and the secrets, which are reserved. It writes secrets as `#name#` placeholders its start-up replaces, so a value holding one would show a secret: refused (`refuse_values` in `app-settings.yml`). Values go through `mkKeyValueDefault`: booleans as `true`/`false`, strings unquoted, so a line break is refused.
  - Gitea's `app.example.ini` writes some sections as `; [actions]` and leaves out some keys the module sets (`[packages] CHUNKED_UPLOAD_PATH`), so the catalogue warns, never refuses, as planned.
  - The findings are recorded in `roles/gitea/app-settings.yml`'s comments; the README's section comes with phase 5.
- [x] Phase 2: delivery to NixOS, gitea first. `roles/nixos_base/tasks/app-settings.yml` writes `app-settings.json` and `app-settings.nix` on every host, prints the difference, keeps `app-settings.json.prev`, and writes nothing in check mode; `common.nix` imports `app-settings.nix` (also written empty by `ui-host.yaml` and the template's installer). `tasks/app-settings-health.yml` checks gitea's `/api/healthz` after a switch that changed them and rolls back on failure. The run events carry the difference (`app_settings` on the result). `migrations_*` deprecated. Tested on localhost (install, unchanged, check mode, rollback with a stand-in `nixos-rebuild`, events) and with a Nix evaluation of the gitea module (`NIXLAB_TEST_NIX=1`).
  - **The Nix evaluation caught decision 5's risk:** `mkOverride 50` on the whole set is pushed down one level only, to each section, so the file's `[server]` replaced the role's whole `[server]` (`DOMAIN` became gitea's default, `localhost`). The module now gives each value its own `mkOverride 50`, the fallback decision 5 named, and the test uses a role port other than gitea's default so a lost role value can't pass by chance.
  - Not covered: a deploy whose build fails after the new `app-settings.json` is written leaves the file ahead of the running generation until the next deploy, so that deploy's difference is against the unswitched values.
- [x] Phase 3: web UI. Server: `GET /api/networks/{name}` and the preview list each host's application settings file; the preview takes drafts (`app_settings: {host: {text, changes, delete}}`, a section left empty is removed) and checks them; a save writes the network file and the changed files with a base hash each and commits them together; History lists their commits; **Delete…** removes `app-settings/<network>/`; the diagram says which hosts' saved settings aren't applied and what their last deploy changed, from the kept runs' events; `/api/schema` serves each type's spec and catalogue; a release preview names the hosts whose settings it changes. Web: the draft holds the network file and the files it touches in each undo step; an **Application settings** section (`diagram/AppSettings.tsx`) in the host panel and each editor host card, with the catalogue's suggestions and types, the reserved keys, a YAML view, and read-only for viewers; the review lists them, shows a diff per file and moves or deletes a removed host's file; a "not applied" mark and legend entry on the topology; the changes in the run console and run page; notes on the Releases preview and the destroy dialog. Typecheck and build pass; endpoint tests in `tests/test_app_settings.py` and `tests/test_ui_releases.py`; the section checked in headless Chrome on a throwaway page with gitea's real spec, as an operator and a viewer.
  - Not done: a click-through on the running server (it needs a login with a TOTP code), so the draft's undo across application settings edits and the review's move are covered by the server tests and the type checks, not seen working in a browser. "Not applied" only knows deploys started from this UI: a deploy from a terminal leaves no events, so a host deployed that way shows no mark.
- [x] Phase 4: more host types. `app-settings.yml` for `monitoring` (Grafana, depth 2), `postgres` (depth 1), `ldap` (lldap, depth `any`), `garage` (depth `any`) and `nats` (depth `any`); each role passes its health check to the switch. Catalogues for Grafana 13.0.7 (`conf/defaults.ini`, 839 keys) and PostgreSQL 17.11 (`postgres --describe-config`, 329 parameters, flat: unknown names and on/off are warned about, numbers aren't, since they take units); `scripts/app-settings-keys monitoring|postgres`. lldap, garage and nats have no usable reference, as decision 11 expected. Tested: each type's rules, a TCP health check failing and passing, and Nix evaluations of each type's merge in the pinned nixpkgs, including building nats's unit (good values build, an unknown key stops the build with nats-server's message).
  - **Health checks** take `tcp://<host>:<port>` too, for PostgreSQL and Garage, which have no HTTP health endpoint (`wait_for` on the VM). Grafana `/api/health`, lldap `/health`, NATS `/healthz` on its loopback monitor port.
  - **Decision 12's check is built in for two types:** the PostgreSQL module's `checkConfig` checks `postgresql.conf` when the configuration is built, and `roles/nats` already ran `nats-server -t` on its `nats.conf` when built, so its values are added to that file and checked with it. Neither needed a `check:` field; no type does yet.
  - **nats** doesn't use `services.nats.settings`: its role writes its own `nats.conf` (the password comes from the environment) and forces `ExecStart`. Its `nats.nix` declares `nixlab.nats.settings` (`pkgs.formats.json` type, so per-value priorities work), whose values become `"key": <JSON>` lines at the end of the file.
  - **Grafana** reads `$__file{…}`, `$__env{…}` and `$__vault{…}` into a setting, as gitea does `#name#`: such values are refused (`refuse_values`).
- [x] Phase 5: docs. [networks/README.md](../../../networks/README.md#application-settings) (a section, and the intro, `settings` row, derived and validation lists), each supporting role's README (a section with its option, reserved keys, catalogue and health check, and `app-settings.yml` in its Files table; gitea's import instructions now use application settings, the old settings marked deprecated), [roles/README.md](../../../roles/README.md) (how a type turns them on), [ui/README.md](../../../ui/README.md#topology), and [ARCHITECTURE.md](../../ARCHITECTURE.md) decision 21. Relative links checked.
- [x] Phase 6: live, on `home.gitea`, run by the owner from the web UI. A setting saved in the host panel (`api.DEFAULT_MAX: 10`) was deployed, and the run showed it as one change. A value that stops gitea starting (`cache.ADAPTER: memcache` with nothing listening at `cache.HOST`) failed the health check, and the deploy rolled back with gitea back up. `migrations_*` moved to `app-settings/home/gitea.yaml` (`ALLOW_LOCALNETWORKS`, `ALLOWED_DOMAINS`), then decision 10's step 2: the schema properties, defaults, template lines and README text are gone, and a network file that still has one fails validation, naming the application setting (`MOVED_SETTINGS`), without the schema's unknown-setting warning as well.
  - **A rollback restores the VM, not the repository:** the saved file still held the values that broke gitea, so the next deploy would fail the same way until they were deleted. As designed (a deploy never writes the network repository), but easy to miss. The host shows "not applied", since failed runs don't count as installing anything. A possible follow-up: a **Revert to deployed** action that loads the last good run's values into the draft, and a line in the failed run's message saying the saved file still holds the bad values.
  - Not reported checked live: overriding a role default, the reserved and secret-looking keys refused in the UI, the misspelled-key suggestion, and the viewer's read-only view. Each is covered by the tests and the headless check of phase 3.
- [x] Phase 7: a Claude skill for adding hosts and host types. `.claude/skills/host-types/SKILL.md` (a host of an existing type; a new type's questions and checklist), `ansible-role`'s stale settings note and type list replaced with a pointer to it, and `tests/test_host_types.py` (role files, schemas, `secrets.yaml` against `env.example`, data disk mounts, the hand-written lists of types with secrets, the docs naming every type, and each application settings spec: its `use:` settings exist, a catalogue or `no_catalogue:` with why, a health check on the switch).
  - The plan called `destroy-host.yaml`'s list a data-disk list; it's the **types with secrets** (the warning when an OpenBao is destroyed), and `Secrets.tsx` has the same list in its empty state. Both are tested.
  - **Trial:** a fresh session planned a `redis` type from the skill alone, without changing anything. Its plan named every file the test requires, asked the skill's questions, and wrote a sound `app-settings.yml` (a named server, depth 1, reserving what the role works out and what carries secrets, a TCP health check). It found six gaps, now in the skill: test files that list types on purpose, `ARCHITECTURE.md`'s tree, option paths that must be dotted names, a sharper rule for what to reserve (not the module's mere defaults), mount unit names escaping `-` as `\x2d`, and asking who should reach the ports. It also caught that the skill's test command contradicted itself.

## 1. Target

```yaml
# app-settings/home/gitea.yaml, in the network repository, beside home.yaml
# Merged into services.gitea.settings, so each top-level key is an app.ini section.
migrations:
  ALLOW_LOCALNETWORKS: true
  ALLOWED_DOMAINS: git.agent-developer.home.arpa
repository:
  DEFAULT_BRANCH: main
```

- An operator edits this in the host's panel, or in the file, and saves. Saving commits it like a network file save. It goes into releases with the network files.
- **Deploy host** on `home.gitea` writes it to the VM, and `nixos-rebuild switch` regenerates `app.ini` and restarts gitea.
- A key the role sets itself, such as `server.HTTP_PORT` or `server.PROTOCOL`, is refused with a message naming the network-file setting to use instead. So is a key that looks secret, such as `mailer.PASSWD`.

## 2. Why not the alternatives

| Option | Why not |
|---|---|
| Edit `app.ini` on the VM | The NixOS gitea module writes `app.ini` from `services.gitea.settings` each time gitea starts, so the edit is lost at the next restart or deploy. It isn't in git, a rebuilt VM loses it, and nobody can see it from the UI. |
| A schema setting per application key (today) | Correct and checked, but every key is a code change and a UI machine update. |
| A free-form `app_settings:` block inside the network file | No code change per key, but it mixes application settings into the file that describes the network, and the network file's checks and diffs get noisy. |
| Gitea's `GITEA__section__KEY` environment variables | Gitea-only, and it still needs a way to get them onto the host. |
| Raw Nix per host | Arbitrary code run as root, from a web form. Refused. |

## 3. Decisions

Decisions 1, 8, 9, 10, 11, 12 and 13 were made with the owner; the others are the plan's own and can still change.

**1. Where the values live. Decided: one file per deployed host.**
`app-settings/<network>/<host>.yaml` in the network repository, one per host ID. Hosts of the same type on different networks, such as `home.gitea` and `agent-developer.gitea`, have their own files and their own values. Nothing is shared between them or inherited from a type-wide default; copying a setting to another host is a save on that host.
- It's in git, so it's reviewed, committed and released with the network files, and kept wherever the network repository's remote is (gitea on home). The UI's **Download backup** doesn't hold the network repository today, and this doesn't change that.
- Its history and diffs are that host's alone, and the host's panel lists its commits.
- It's in a folder, so the `*.yaml` scan that finds network files ([ui/server/networks.py](../../../ui/server/networks.py)) doesn't pick it up.
- The file follows the host. The UI has no rename: a rename is a draft that removes one host and adds another. So when a save removes a host that has a file, the review lists the file and offers to move it to a host the same save adds, of the same type, or to delete it, both in the save's commit. A file whose host is gone is a validation error, so none is left behind by hand.

Rejected: one file per network (`<network>.app-settings.yaml`), where every host's change touches the same file, and a block inside the network file (section 2).

**2. Format.** YAML, mirroring the NixOS option it's merged into. For gitea that's `services.gitea.settings`: sections, then keys, then scalars. Values are strings, numbers or booleans. Lists are refused unless a role says otherwise, because most `.ini` formats have no lists.

**3. Which option each host type uses.** Each role that supports application settings declares it in a new file, `roles/<type>/app-settings.yml`:

```yaml
option: services.gitea.settings   # where the values are merged
depth: 2                           # section, then key
docs: https://docs.gitea.com/administration/config-cheat-sheet
reserved:                          # set by the role; `use` names what to set instead
  - {path: [server, HTTP_PORT], use: settings.http_port}
  - {path: [server, PROTOCOL], use: settings.https}
  - {path: [server, ROOT_URL], use: settings.public_host}
  - {path: [server, DOMAIN], use: settings.public_host}
  - {path: [server, SSH_DOMAIN], use: settings.public_host}
  - {path: [server, SSH_PORT], use: settings.public_ssh_port}
  - {path: [server, CERT_FILE], use: settings.https}
  - {path: [server, KEY_FILE], use: settings.https}
  - {path: [server, START_SSH_SERVER]}          # no `use`: not changeable
  - {path: [session, COOKIE_SECURE], use: settings.https}
  - {path: [service, DISABLE_REGISTRATION], use: settings.allow_registration}
  - {path: [database]}                          # a whole section
```

Each `path` is a list of names, one per level, never a dotted string, because section names can contain dots (gitea's `[repository.pull-request]` is one section, not two levels). A path shorter than `depth` reserves everything under it.

A type without this file has no application settings, and a file for one of its hosts is an error. The router and openbao don't get one (decision 6).

**4. Precedence.** The values are merged at a higher priority than the role's (`lib.mkOverride 50`, between normal definitions and `mkForce`). So a user value replaces a role default such as gitea's `actions.ENABLED = true` without a Nix "conflicting definitions" error. Reserved keys are refused at validation, so they can't override what the role works out.

**5. Getting them to NixOS.** The deploy writes the values as JSON to `/etc/nixos/app-settings.json`, plus a module, `/etc/nixos/app-settings.nix`, that gives **each value** its own priority:

```nix
{ lib, ... }:
let
  values = builtins.fromJSON (builtins.readFile ./app-settings.json);
  override = n: v: if n == 0 then lib.mkOverride 50 v else lib.mapAttrs (_: override (n - 1)) v;
  settings = override 2 values;   # the role's depth
in
{
  "services"."gitea"."settings" = settings;
}
```

Each value, not the whole set: `mkOverride` on the whole set is pushed down one level only, to each section, and a section with the higher priority replaces the role's whole section. Phase 2's Nix evaluation showed it: a file setting `[server] LANDING_PAGE` dropped the role's `DOMAIN`, leaving gitea's default `localhost`.

The option path comes from decision 3. Nix reads the values as JSON, so no value is ever spliced into Nix source: quotes, `${…}` and newlines can't escape it. `common.nix` imports `./app-settings.nix`, which the deploy writes on every host, `{ }` for types without application settings, so no role's `configuration.nix` needs to change. `ui-host.yaml` and the template's installer, which also install `common.nix`, write an empty one.

**6. What's excluded.**
- **Secrets:** a key whose **last word** (split on `_`, `.`, `:`, `-`) is `PASSWD`, `PASSWORD`, `PASS`, `SECRET`, `TOKEN`, `KEY` or `APIKEY`, in any case (grafana's are lowercase), is refused, other than reserved ones. The last word only: a plain substring match refuses dozens of harmless gitea keys (`KEYWORDS`, `MIN_PASSWORD_LENGTH`, `KEY_FILE`, `ACCESS_TOKEN_EXPIRATION_TIME`). A harmless key that still matches is listed in the role's `not_secret:` with why (gitea's `[repository.signing] SIGNING_KEY`, a key ID). They go through `roles/<type>/secrets.yaml` and OpenBao, as now. The application settings file is in git, readable by every UI viewer.
- **Router and openbao:** their configuration is the network's security boundary and its secret store. Changes go through code review.
- **Paths and users:** each role reserves keys like gitea's `RUN_USER`, `APP_DATA_PATH` and `[repository] ROOT` that would move data off the data disk or break its permissions.

**7. Unknown keys.** Warned about, not refused, where the role has a catalogue of known keys (decision 11). Without a catalogue, no warning: a typo then shows up as "no effect", not a failure. Either way the panel links to the application's configuration reference (`docs:` in the role's `app-settings.yml`).

**8. Who sees and changes them. Decided as follows.**

| Role | Application settings |
|---|---|
| viewer | Sees every host's values, the reserved keys with the setting that controls them, the file's history, and what the last deploy changed (decision 9). Can preview an edit to see the checks, as in the editor, but can't save it. |
| operator | Also adds, changes and deletes values, saves (one commit, authored by the account), and deploys the host to apply them. |
| admin | Same as operator. Nothing here needs admin: no value is secret, and the keys that could do damage are reserved (decision 6). |

Viewers see the values because they're no more sensitive than the network files viewers already read: addresses, names and ports, never a secret. That rests on decision 6: a secret-looking key is refused before it can be saved, so viewers can't be shown one. A real secret goes through `roles/<type>/secrets.yaml` and the admin-only Secrets page, as now.

The server enforces this on every request, as for network files: reading needs viewer, saving and deploying need operator.

**9. Deploys show what changed. Decided.**
Before writing the new values, the deploy reads the host's current `/etc/nixos/app-settings.json` and prints the difference, one line per key:

```
home.gitea application settings:
  + migrations.ALLOW_LOCALNETWORKS = true
  ~ repository.DEFAULT_BRANCH: master -> main
  - ui.SHOW_USER_EMAIL (was false)
```

- The task reports `changed` only when something differs, so an unchanged host stays `ok` in PLAY RECAP.
- In check mode (`ansible-playbook --check`) it prints the same difference and writes nothing. The UI has no check-mode deploy today.
- The run's events (`plugins/callback/nixlab_events.py`) carry the difference as data, so the run console and the host's history show it, and the panel can say "deployed with these changes" for the last run.
- A host deployed before this feature has no `app-settings.json`: everything shows as added.
- Values are printed in full, which is safe because none is secret (decision 6).

**10. `migrations_*` moves to application settings. Decided.**
`migrations_allow_local_networks` and `migrations_allowed_domains` (commit `9ba910c`) leave gitea's schema. Their values go to `app-settings/home/gitea.yaml` as `migrations.ALLOW_LOCALNETWORKS` and `migrations.ALLOWED_DOMAINS`. The move happens in two steps, so that no release has a `home.yaml` the code refuses:
1. Phase 2: the schema keeps both, marked deprecated. Validation warns, naming the application setting to use instead. The template still renders them, unless the host's application settings set the same key, which is an error (two places for one value).
2. Phase 6: `home.gitea`'s values move in one save that removes them from `home.yaml` and adds them to its application settings. Once no network file uses them, the schema properties, defaults, template lines and the README section go, with a validation error naming the replacement for any file that still has them.

**11. A catalogue of known keys, as warnings. Decided; gitea in phase 1, other types in phase 4.**
Most applications ignore a key they don't know, and the NixOS `settings` options take any key, so a misspelled `migration` or `ALLOW_LOCALNETWORK` would be saved, deployed and silently do nothing. Each role that can gets a generated list of its application's keys, `roles/<type>/app-settings-keys.json`:

```json
{"application": "gitea", "version": "1.24.x",
 "keys": {"migrations": {"ALLOW_LOCALNETWORKS": "bool", "ALLOWED_DOMAINS": "string", "MAX_ATTEMPTS": "int"},
          "repository.pull-request": {"DEFAULT_MERGE_STYLE": "string"}}}
```

- **Made from the application's own reference for the version the flake pins**, by `scripts/app-settings-keys <type>`: gitea's `custom/conf/app.example.ini` from the source of its nixpkgs package, grafana's `conf/defaults.ini`, postgres's `postgres --describe-config`. A key's type comes from its example default (`true`/`false` → bool, digits → int, anything else → string). Phase 1 checks the gitea package exposes that file (its `src`) and how its commented-out keys are written.
- **Validation warns, never refuses:** an unknown section or key, with the closest known one ("`migration.ALLOW_LOCALNETWORKS` isn't a gitea setting; did you mean `migrations.ALLOW_LOCALNETWORKS`?"), and a value whose type doesn't match ("`migrations.ALLOW_LOCALNETWORKS` is a boolean in gitea; `"yes"` is a string"). Warnings, because the catalogue can lag an upgrade or miss a key the reference leaves out. The same warnings show in `validate-network.yaml`, the panel as you type, and the review before saving.
- **Kept in step with the pinned version:** the file records the version it was made from. `scripts/check-flake.sh` (the Tests tab's flake check) compares it with the version in `flake.lock` and says to regenerate when they differ. A stale catalogue still works; it just warns about keys added since.
- A role with no usable reference (lldap, garage) has no catalogue, and decision 7's "no warning" applies.

**12. The application's own check, before the switch. Decided; per role in phase 4, where one exists.**
Some applications can check a configuration file without starting. Where one can, the role's `app-settings.yml` names the command, and the deploy runs it on the **built** configuration (after `nixos-rebuild build`, before `switch`) against the new file in the build's store path:

```yaml
check: "{nats}/bin/nats-server -t -c {config}"
```

- A failure stops the deploy before the switch, with the application's message, while the old configuration is still running.
- `switch.yml` removes the build's `/tmp/result` link straight after building, so the check runs between the two, or keeps the path first. Gitea's `app.ini` isn't in the store at all (its module writes it when gitea starts), which is one more reason gitea has no check here.
- Only when the host's application settings changed (decision 9), so other deploys aren't slowed.
- Candidates, each confirmed when its role's file is written: nats (`nats-server -t`), postgres (`postgres -C` on a copy of the configuration). Gitea and grafana have no check that rejects unknown keys or bad values, so for them decisions 11 and 13 do the work.
- Phase 4 found both candidates already checked at build time (the PostgreSQL module's `checkConfig`; the nats role's `nats-server -t`), so no type needs a `check:` field yet. It stays in the design for an application whose check isn't part of its build.

**13. Roll back when the service fails after the switch. Decided; gitea in phase 2.**
A value can pass every check and still stop the application starting, or leave it running but broken. When a deploy changed the host's application settings and the role's health check then fails:
1. The deploy runs `nixos-rebuild switch --rollback`, back to the previous generation.
2. It puts the previous `/etc/nixos/app-settings.json` back too. The deploy keeps a copy (`app-settings.json.prev`) before writing the new one, because `/etc/nixos` isn't part of a generation: without this, the next deploy's difference (decision 9) would compare against values that aren't running.
3. It runs the health check again, and fails the run either way, naming the keys that changed: "home.gitea didn't pass its health check with these application settings: `~ repository.DEFAULT_BRANCH`. Rolled back; gitea is running the previous settings." If the check still fails after the rollback, it says so: then the cause wasn't the settings.

- **Where the health check runs.** `host_deploy` runs a role's `verify.yml` on localhost after `configure.yml` has finished, too late to roll back from. So the role passes a URL **on the VM** to the switch, `nixos_base_app_settings_health`, checked right after it with Ansible's `uri` module (the VMs have no `curl`): `https://127.0.0.1:<http_port>/api/healthz` for gitea (plain `http://` when it doesn't serve HTTPS), retried for up to a minute while gitea starts. It's a variable of the role's `configure.yml`, not a field of `app-settings.yml`, because it's worked out from the role's own settings. `verify.yml` stays as it is.
- **What's rolled back.** The previous generation, as a whole: anything else the same deploy changed on that VM, such as a new role version or certificate, goes back too. The run's message says so. The next deploy puts those back, once the bad value is fixed.
- Only for deploys that changed application settings. A failed deploy for any other reason behaves as now, since rolling back a network or certificate change can do more harm than good.
- The file in the network repository keeps the bad value. The run says what to fix, and the next deploy tries again.

## 4. How the file maps to the configuration

The project only moves the file's values to the VM. It never renames or converts a key, and never needs to know what one means. The NixOS module of each application turns them into its own file format. For gitea, five steps, of which the project writes the first three:

**1. The file**, `app-settings/home/gitea.yaml`, with as many levels as the role's `depth` (2 for gitea):

```yaml
migrations:                      # level 1: the app.ini section
  ALLOW_LOCALNETWORKS: true      # level 2: the key, then its value
  ALLOWED_DOMAINS: git.agent-developer.home.arpa
"repository.pull-request":       # a section whose name has a dot: one name, not two levels
  DEFAULT_MERGE_STYLE: squash
```

**2. Inventory and validation.** The file is read with the network files (by `roles/network_config` for the playbooks, and `ui/server/networks.py` for the UI), passed to `network_config_inventory`, and put on the host as `app_settings`, a plain dictionary, and checked against the role's `app-settings.yml`: exactly `depth` levels, scalar values, no reserved path, no secret-looking key (decision 6). It passes through unchanged.

**3. Onto the VM** (`nixos_base`): the same dictionary as `/etc/nixos/app-settings.json`,

```json
{"migrations": {"ALLOW_LOCALNETWORKS": true, "ALLOWED_DOMAINS": "git.agent-developer.home.arpa"},
 "repository.pull-request": {"DEFAULT_MERGE_STYLE": "squash"}}
```

and `/etc/nixos/app-settings.nix`, fixed apart from the option path from the role's `option:` (decision 5).

**4. Nix merges** it with what the role sets in `configuration.nix` and `gitea.nix`, into one `services.gitea.settings`. Sections merge key by key, so `migrations` sits beside the role's `server`. Where both set a key, such as `actions.ENABLED`, the file's value wins (`mkOverride 50`, decision 4). Reserved paths never get this far.

**5. The NixOS gitea module writes `app.ini`** from the merged set, when gitea starts:

```ini
[migrations]
ALLOW_LOCALNETWORKS = true
ALLOWED_DOMAINS = git.agent-developer.home.arpa

[repository.pull-request]
DEFAULT_MERGE_STYLE = squash
```

**Values.**

| In YAML | In the application's file |
|---|---|
| `true`, `false` | `true`, `false` |
| a number | that number |
| a string | the string, as it is. A comma-separated value, such as `ALLOWED_DOMAINS`, is one string: `a.example,b.example`. |
| a list, or a dictionary below `depth` | refused, unless the role's `depth` allows nesting (nats) |
| `null`, or an empty value | refused. There's no "unset": delete the key, and the role's default, or the application's own, applies again. |

YAML reads some bare words as other types (`yes` and `on` as booleans in YAML 1.1, `010` as a number). The UI writes values with their type made explicit; a hand-edited file follows the usual YAML rules, and the panel shows each value's type.

**Other host types** use the same five steps with their own `option` and `depth`. Their NixOS modules write their own formats:

| Type | `option` | `depth` | File | Becomes |
|---|---|---|---|---|
| gitea | `services.gitea.settings` | 2 | `server: {LANDING_PAGE: explore}` | `app.ini` |
| monitoring (grafana) | `services.grafana.settings` | 2 | `users: {default_theme: dark}` | `grafana.ini` |
| ldap (lldap) | `services.lldap.settings` | 1 | `ldap_user_email: …` | `lldap_config.toml` |
| postgres | `services.postgresql.settings` | 1 | `work_mem: 64MB` | `postgresql.conf` |
| nats | `services.nats.settings` | any | nested like NATS's own config | its JSON config |

The postgres and nats lines are for phase 4. Each role's file is checked against its module in nixpkgs when it's written.

**To check in phase 1:**
- **Keys outside any section.** Gitea has some, such as `APP_NAME`, `RUN_USER`, `RUN_MODE` and `WORK_PATH`. The NixOS module sets several through its own options (`appName`, `user`, `stateDir`) rather than `settings`. Read the gitea module in the nixpkgs this flake pins to see how a section-less key is written into `settings` (an empty section name, or a top-level key), and whether the module defines them itself. Then reserve those it defines, and allow the others in a form the file can hold, documented with an example.
- **Values the module rewrites.** Some modules turn a value into another form (lists joined, booleans as `1`/`0`, quoting). Check gitea's (`pkgs.formats.ini` with its `mkKeyValue`) and grafana's, and note anything a user would not expect in the role's README.
- **Sections the module fills itself.** The gitea module sets `[database]`, `[repository] ROOT`, `[log]`, `[server] STATIC_ROOT_PATH` and others. Each of those is either reserved, or overriding it with the file's value is safe; decide key by key, and list them in `reserved:`.

## 5. What has to change

| Area | Change |
|---|---|
| Inventory ([network_config.py](../../../plugins/filter/network_config.py)) | `network_config_inventory` takes the files as a second argument, `{network: {host: values}}`, and puts each on its host as `app_settings`. |
| Reading the files | Every place that only reads top-level `*.yaml` must read `app-settings/` too: [roles/network_config/tasks/main.yml](../../../roles/network_config/tasks/main.yml) (`find` with `patterns: "*.yaml"`), `ui/server/networks.py` (`names()` and `inventory()`), `ui/server/releases.py` (`committed_texts`, which the release checks use), and the first install from a plain folder in [playbooks/tasks/ui-host-install.yml](../../../playbooks/tasks/ui-host-install.yml) (`find` and `git add -- *.yaml`). The folder they come from is the same: `releases/selected`, `$NIXLAB_NETWORKS_DIR` or `networks/`. |
| `.gitignore` | `networks/app-settings/`, beside `networks/*.yaml`: in a code checkout they're your own settings, not the project's. |
| Validation | For each file: the network and host exist; the host's type has `app-settings.yml`; shape matches `depth`; scalars only; no reserved or secret-looking key; a file for a host that's gone is an error. Same messages from `validate-network.yaml`, the UI's checks, and the release checks. |
| Delivery ([roles/nixos_base](../../../roles/nixos_base/tasks/main.yml)) | Write `app-settings.json` and `app-settings.nix` for every host, empty for types without support. Each supporting role's `configuration.nix` imports `./app-settings.nix`. |
| Gitea role | `roles/gitea/app-settings.yml`, with its `health` check; `migrations_*` deprecated, then removed (decision 10). |
| Web UI server | Read, preview and save the file through the network repository's save path: base hash, refusal while a run uses the network, one commit, push. Today a save is one file's text and hash; it becomes a set of files (the network file and any application settings files it touches, each with its hash) in one commit, so a host removal and its file's move or deletion land together. The host's History tab (`/api/networks/{name}/history`, which logs `<name>.yaml` only) adds the commits of `app-settings/<network>/<host>.yaml`. |
| Web UI | A section in the host panel, and changes to the draft and review, editor, topology, Networks, Releases, run console and Destroy pages (phase 3's table). |
| Releases | A release is a tag of the whole repository, so it holds the files. The release checks read them (`committed_texts`, above), and the preview's diff, `git diff -- *.yaml`, already includes files in subfolders. |
| Backup | Nothing new: the files live in the network repository and its remote, like the network files. |
| Known keys (decision 11) | `scripts/app-settings-keys <type>`, `roles/<type>/app-settings-keys.json`, the warnings in validation, and the version check in `scripts/check-flake.sh`. |
| Deploy ([roles/nixos_base](../../../roles/nixos_base/tasks/switch.yml)) | The application's check between build and switch where the role names one (decision 12); keeping `app-settings.json.prev`, and the rollback with the health check after the switch (decision 13). |
| Claude skills ([.claude/skills/](../../../.claude/skills/)) | A new `host-types` skill, and the stale parts of `ansible-role` fixed (phase 7). |
| Tests | Validation cases, including the catalogue's warnings; the rendered `app-settings.nix` and JSON; a Nix evaluation of gitea with values, with a user value replacing a role default, and with `{}`; the rollback tasks, with a health check made to fail. |

## 6. Phases

### Phase 1: storage, inventory and validation
- The folder and file format, read everywhere section 5's "Reading the files" lists, and `.gitignore`.
- `roles/gitea/app-settings.yml`, with `reserved` as `[section, key]` paths.
- The checks in section 4, "To check in phase 1": gitea's section-less keys, how its module writes values, and which of the sections it fills are reserved. The results go in `app-settings.yml` and roles/gitea/README.md.
- Validation as in section 5, with tests.
- Gitea's catalogue of known keys (decision 11): `scripts/app-settings-keys gitea`, `roles/gitea/app-settings-keys.json`, the warnings with "did you mean", and the version check in `scripts/check-flake.sh`.
- `validate-network.yaml` and the UI checks report the new errors and warnings.

### Phase 2: delivery to NixOS, gitea first
- `nixos_base` writes `app-settings.json` and `app-settings.nix`. Gitea's `configuration.nix` imports it.
- Tests: rendered files, and a Nix evaluation in the `nixos-lab:nix` container, with values, a replaced default, `{}`, and a section both the role and the file set (`server.LANDING_PAGE` beside the role's `server` keys), which must keep the role's keys (decision 5).
- The difference before writing (decision 9): printed, `changed` only when something differs, nothing written in check mode, and in the run's events.
- The rollback for gitea (decision 13): keep `app-settings.json.prev`, run the health check after the switch when application settings changed, and on failure roll back, restore the file, check again and fail the run naming the keys. Tested with a health check made to fail.
- Mark `migrations_*` deprecated (decision 10, step 1).

### Phase 3: web UI
- In the host panel, for types that support it: **Application settings**, a table of section, key and value, with add, edit and delete, and a raw YAML view. Reserved keys are shown read-only with "set by the role: use `settings.http_port`".
- Edits join the page's draft and go through **Review and save…**, so the diff and the commit message show them. The draft holds the network file's text today, with `Change` ops on it; it grows to hold each application settings file it touches, and the review shows one diff per file.
- Removing a host that has a file: the review offers to move the file to a host the same draft adds, or delete it (decision 1).
- After a save, the panel notes that the host needs a deploy to apply them, and offers **Deploy host**. Never deploys automatically.
- The last deploy's difference from its run events (decision 9), and the file's commits in the host's history.
- Roles as in decision 8: viewers see everything read-only, with no add, edit or save.
- The catalogue's warnings (decision 11) beside each key as you type, and its keys offered as suggestions when adding one.

Beyond the host panel, these pages and parts change too:

| Where | Change |
|---|---|
| `api.ts` | Types for a host's application settings, the role's `app-settings.yml` (option, depth, docs, reserved, not_secret) and catalogue, a multi-file preview and save, and the deploy's difference in run events. New calls: read a host's file, and the type's description (served with the schemas, as `settings` are today from `api.schema()`). |
| `draft.tsx`, `Review.tsx` | The draft and the review hold several files: the network file and the application settings files a draft touches, each with its base hash. The review lists hosts whose application settings change beside the hosts the network file changes, shows a diff per file, and makes one commit message covering both. |
| Editor page (`Editor.tsx`, `forms.tsx`) | Each host's form gets an **Application settings** section, the same component as the panel's, so the editor isn't the one place they can't be seen. The raw YAML view stays the network file only. |
| Topology (`NetworkGraph.tsx`, `state.ts`) | A host whose saved application settings differ from those its last successful deploy wrote (from that run's events, decision 9) gets a "not applied" mark, like the draft's "edited" one, and the legend explains it. A host with no deploy since the feature shows nothing, not a false mark. |
| Networks page (`Networks.tsx`) and its server code | **Delete…** removes `app-settings/<network>/` with the network file and its layout, in the same commit (`remove_network_file` lists only `<name>.yaml` and `<name>.layout.json` today). **New network…** needs nothing. |
| Releases page (`Releases.tsx`) | The preview names the hosts whose application settings a release changes, beside the hosts it adds, removes or changes, so selecting a release that changes them isn't a surprise. Its diff already shows the files. |
| Run console and run page (`RunConsole.tsx`, `Runs.tsx`) | The deploy's difference (decision 9) as a short block under the host's PLAY RECAP row, from the events, not only as output lines. A rollback (decision 13) shows as its own failed step with the keys named. |
| Destroy host (`Destroy.tsx`) | Says the host's application settings file stays, since the host stays in the network file, and is applied again when it's redeployed. |
| Admin, **Tests** tab | Nothing to build: the catalogue's version check is in `scripts/check-flake.sh`, which the tab runs. |
| Palette and drop dialog (`Palette.tsx`, `drop.ts`) | Nothing: a new host starts with no application settings, added afterwards in its panel. |

### Phase 4: more host types
In order of how often they're likely to need it, each with its own `app-settings.yml`, a catalogue of known keys where the application has a reference (decision 11), its own check before the switch where it has one (decision 12), its health check for the rollback (decision 13), and tests:
- `monitoring`: `services.grafana.settings`
- `ldap`: `services.lldap.settings`
- `postgres`: `services.postgresql.settings` (reserving `listen_addresses`, `port`, `ssl*`, `hba_file`)
- `nats`: `services.nats.settings` (reserving ports and TLS)
- `garage`: `services.garage.settings` (reserving `rpc_*`, paths and ports)

### Phase 5: docs
- [networks/README.md](../../../networks/README.md): a section on application settings, the file's place and format, and when to use `settings:` instead.
- Each supporting role's README: its option and reserved keys.
- [ui/README.md](../../../ui/README.md): the panel section.
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md): a decision, "Application settings beside the network file".

### Phase 6: live, on `home.gitea`
- Set a harmless key (`repository.DEFAULT_BRANCH`) from the UI, save, deploy `home.gitea`, and check `app.ini` on the VM.
- Set a key that overrides a role default (`actions.ENABLED: false`), deploy, check, and set it back.
- Try a reserved key and a secret-looking key, and check both are refused before saving.
- Type a misspelled key (`migration.ALLOW_LOCALNETWORKS`) and check the warning suggests `migrations`.
- Set a value that stops gitea starting (phase 2's rollback test finds one that isn't reserved), deploy, and check the deploy rolls back, gitea is up on the previous settings, `app-settings.json` matches what's running, and the run names the key. Then delete the value.
- Move `home.gitea`'s `migrations_*` values to its application settings in one save, deploy, and check that the deploy's difference shows them as added and that `app.ini` is unchanged. Then remove the deprecated properties (decision 10, step 2).
- As a viewer: the values and history show, and nothing can be saved.

### Phase 7: a Claude skill for adding hosts and host types
Adding a host type touches about twenty files outside its role, and this plan adds four more per type (`app-settings.yml`, the catalogue, a check, a health check). The knowledge is spread over [roles/README.md](../../../roles/README.md) (its file list), the `ansible-role`, `nixos-module`, `openbao-ops` and `ui-frontend` skills, and commit `d058e6f` (nats). This phase gathers it into one project skill, `.claude/skills/host-types/SKILL.md`, written once phases 1–6 are done so it describes what exists.

**What it covers, in two parts:**
1. **Adding a host of an existing type to a network**, the common case:
   - the network file entry: `name`, `type`, `vm_id` (free on Proxmox and in every network file), `ip` (in the subnet, not reserved or used), `zone`, `data_disk`, `settings:` from the type's schema, `proxy:`, `expose:` and `reach:`;
   - application settings (`app-settings/<network>/<host>.yaml`) for what `settings:` doesn't cover, and when to use which;
   - secrets: made by the first deploy from `roles/<type>/secrets.yaml`, never written into files by hand or by Claude;
   - checking with `validate-network.yaml`, then deploying only with the user's go-ahead, and what to redeploy after (the router for `expose:` and `reach:`, the host for application settings).
2. **Adding a new host type**, as a checklist with the reason for each item:
   - the role: `defaults/main.yml`, the four task files, `files/configuration.nix` and `templates/<type>.nix.j2`, `ports.yml`'s expected listeners, `env.example` and `secrets.yaml`, `README.md`;
   - registration: `HOST_TYPES` and the data-disk list in [network_config.py](../../../plugins/filter/network_config.py), the data-disk type list in [playbooks/destroy-host.yaml](../../../playbooks/destroy-host.yaml), [networks/schema/](../../../networks/schema/)`<type>.json` (with `additionalProperties: false`, descriptions the UI shows, and `x-advanced`), and `roles/README.md`'s type list;
   - application settings: `app-settings.yml` (`option`, `depth`, `docs`, `reserved` paths), the catalogue from `scripts/app-settings-keys`, a `check` command if the application has one, and the health check the rollback uses; or a note in its README that the type has none, and why;
   - security: HTTPS and certificates from the network's PKI where it serves a web interface, its firewall ports, which secrets go to OpenBao, and nothing secret in the Nix store;
   - the web UI: nothing by hand for the palette and forms, which come from the schema; the Secrets page and diagrams where the type has something special;
   - docs: README.md's type list and **Services**, networks/README.md, secrets/README.md, the role's README;
   - tests: validation cases in `tests/test_network_config.py`, a rendered template, a Nix evaluation where the configuration is more than a few lines, and the role's entry in the host type test below.
   - checking: the unit tests, `--syntax-check`, `validate-network.yaml`, then, only with the user's go-ahead, a deploy twice on a copy of `networks/examples/test.yaml` and `verify-network.yaml`.

**How it relates to the other skills.** It holds the workflow and the questions to ask (does the type need a data disk? secrets? a web interface? application settings?) and points to `ansible-role`, `nixos-module`, `openbao-ops` and `ui-frontend` for how to write each part, rather than repeating them. Its description triggers on adding, creating or planning a host, a VM, a service or a host type.

**`ansible-role` is corrected at the same time.** Its "A host type role" and "Outside the role" sections say the validator doesn't reject unknown settings, which stopped being true with the schemas, and miss the schema, `destroy-host.yaml` and application settings. They shrink to the role's own files and point to `host-types` for the rest.

**A test keeps the checklist honest.** `tests/test_host_types.py` checks, for every type in `HOST_TYPES` except `router`, that the role has its four task files, `README.md` and `defaults/main.yml`; that `networks/schema/<type>.json` exists and sets `additionalProperties: false`; that a type with `secrets.yaml` has `env.example` with the same keys; that the data-disk lists in `network_config.py` and `destroy-host.yaml` agree; and that a type with `app-settings.yml` either has a catalogue or says in the file why not. A new type that misses one fails the unit tests, whether or not the skill was used.

**Trying it.** Before it's committed, ask a fresh session to plan a small new host type (for example a `redis` host) with the skill loaded. Check the plan names every file the test requires and asks the questions above, then discard it. Add nothing to the repository from the trial.

## 7. Open questions

None. The owner's answers are decisions 1 and 8–13.
