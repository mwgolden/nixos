---
name: openbao-ops
description: Rules for changing or operating anything that talks to OpenBao in this repository - roles/openbao (tokens, admin token, PKI, SSH CAs, admins, MFA, backups, restore), host_secrets, nixos_base's certificate tasks, the openbao-* playbooks, and plugins/filter/openbao_admin.py and openbao_identity.py. Use before adding, moving or removing any OpenBao API request or bao command, changing a policy or token, touching init.json, unseal keys, snapshots or the PKI root, or running a deploy against an OpenBao host.
---

# OpenBao in this repository

OpenBao holds every network's secrets, the TLS root and intermediates, and the SSH CAs. A mistake here can lock out every host or replace a root that every device trusts. **Read [roles/openbao/README.md](../../../roles/openbao/README.md) before changing anything.** In particular, read "Unseal keys and root token", "The network's tokens" and "The admin token". The design is in `docs/plans/HOME-CORE.md` (section 4.3) and the progress is in `docs/plans/HOME-CORE-ROADMAP.md` (E10, E11).

## The tokens

| Token | File in `secrets/<network>/` | Used for |
|---|---|---|
| root | `<host>-init.json` (with the unseal keys) | Only what `CALLS` keeps for it: making the PKI root, the SSH CA keys and their mounts, enabling userpass, pruning intermediates, restoring a snapshot, checking itself, and updating an admin token policy that can't update itself |
| `nixlab-admin` | `<host>-admin-token` | Everything else this host's deploy does, plus signing other hosts' TLS and SSH host certificates, and backups |
| `deploy-<network>` | `<host>-deploy-token` | Other hosts' deploys reading and writing `<network>/*` (`host_secrets`) |
| `<network>-<host>-read` | `<host>-read-token` | One host reading its own secret, by exact path |

[token.yml](../../../roles/openbao/tasks/token.yml) chooses the token at the start of a deploy. It uses the admin token if the file exists and `lookup-self` accepts it, and the root token otherwise. Tasks send the chosen one as `X-Vault-Token: "{{ openbao_token }}"`. `-e openbao_use_root=true` forces root. `-e openbao_rotate_tokens=true` replaces every token.

## The rule that breaks most often: `CALLS`

`plugins/filter/openbao_admin.py` lists every request the tasks make with the root token or the admin token, as `(file, method, url, "admin" | "root")`. `tests/test_openbao_admin.py` reads the task files and requires an exact match in both directions. The test decides "admin" or "root" from the header text: `openbao_token`, `openbao_tokens_with`, `admin_file` or `admin_token` mean admin, and `root_token` or `openbao_init` mean root.

So when you add, remove, duplicate, rename or move a request:
1. Edit the `CALLS` entry to match: the file name, the method (default `GET`), and the URL exactly as written after `{{ openbao_local_url }}`, with whitespace collapsed.
2. Default to **"admin"**. Mark a request "root" only if it makes an authority's own keys or mounts, destroys something, restores, or checks the root token. Say why in the comment above it.
3. If the admin token makes it, make sure `openbao_admin_policy` grants that path **by exact mount, role or policy name** from the deploy's facts. Never use a wildcard that would reach another network's mount or intermediate.
4. Run the tests (below). `TestAgainstOpenBao` checks that each "admin" request works with the real policy and each "root" request is refused.

## Things that must never happen

- **Never overwrite, move or delete `secrets/<network>/<host>-init.json`**, and never print its contents. Without it, a sealed OpenBao can't be opened. The deploy refuses to re-initialize when the file exists. Don't add a way around that.
- **Never put a token, unseal key or secret in a task message, `debug` output, a commit, or `public/`.** Every task that reads or sends one has `no_log: true`. `scripts/publish-public` copies only certificates, public keys and `<host>-identity.json`, and must stay that way.
- **Never regenerate a PKI root or SSH CA key that exists.** The deploy stops when the live key differs from the file in `secrets/`. Keep that check.
- **Don't widen the admin token to read secrets.** It must not read KV data. `test_what_it_cant_reach` checks this.
- **Restores are guarded.** `playbooks/openbao-restore.yaml` needs `-e confirm_restore=<network>.<host>` and always saves a snapshot of what's there first. Keep both.
- Destroying an openbao host takes a snapshot first (`openbao_skip_backup` skips it). Don't weaken that.

## What the admin token can do

Creating tokens needs `sudo`, so `nixlab-admin` can give the tokens it makes any policy it writes. The policy is narrow by name, but it isn't a hard boundary. What it does achieve: the root token stays out of daily use, the audit log names `nixlab-admin`, and the token can be revoked and remade without a new root. Don't describe it as stronger than that in docs or commit messages.

## Checking your work

1. **Unit tests**, including the real-OpenBao tests, which run because `bao` is installed here:
   ```bash
   .venv/bin/python -m unittest tests.test_openbao_admin tests.test_openbao_identity tests.test_host_secrets tests.test_pki -v
   .venv/bin/python -m unittest discover -s tests
   ```
   `TestAgainstOpenBao` starts `bao server -dev` itself and sets it up the way a first deploy leaves it. Several `test_ui_*` files use a fake OpenBao. Extend whichever one is closer.
2. **Live checks happen only when the user asks.** Live checks deploy `home.openbao` or run `openbao-backup`, `openbao-check` or `openbao-restore`. The roadmap records each live check the same way. Follow that pattern and suggest it:
   - Before and after: a snapshot of every PKI mount's CA, issuers, roles and serials, both SSH mounts' CA keys and roles, and every policy. Then report the differences.
   - From OpenBao's audit log: which requests used the root token (aim for none on a second deploy) and which used `token-nixlab-admin`.
   - Agent-developer's intermediate (`pki-agent-developer/`), roles and certificates must be unchanged.
   - Record the result, with the date, in `docs/plans/HOME-CORE-ROADMAP.md` under the story.
3. Update `roles/openbao/README.md` in the same change when you change what a token may do, which token a step uses, or what a file holds.
