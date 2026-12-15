# Plan: installing workstation tools from GitHub

A workstation's `settings.tools` installs from npm, PyPI (with uv), or an install script fetched with curl ([WORKSTATION-TOOLS.md](completed/WORKSTATION-TOOLS.md)). A tool that's only on GitHub can be installed only if its repo has an install script. The name checks reject `github:owner/repo` and `git+https://…`, so the deploy stops before anything changes.

This plan adds two ways to install from GitHub:

- **A `github:` tool kind** that downloads a prebuilt binary from a repo's **releases**, unpacks it in the user's home and puts its commands on `PATH`. This covers most Go and Rust CLIs, and anything else that ships Linux binaries.
- **A `repo:` setting on `uv` and `npm` tools**, which installs a Python or Node package from the repo's **source**, at a tag, branch or commit. This is for packages that aren't on PyPI or npm, or a fork, or an unreleased fix.

Both install as the user, need no `sudo`, and go through the same install record, upgrade and removal logic as the existing kinds.

## Progress

Not started. Waiting on the decisions in section 3.

## 1. Target

```yaml
settings:
  packages: [uv, nodejs_22]
  tools:
    # Release binaries
    - github: BurntSushi/ripgrep
      version: "14.1.1"                 # a release tag; leading v optional (decision 4)
      bin: [rg]                         # commands to put on PATH; default: the repo name
    - github: junegunn/fzf              # no version: the latest release when installed
    - github: owner/tool
      asset: "*linux_amd64.tar.gz"      # only when the deploy can't choose one itself

    # Python and Node packages from source
    - uv: mytool                        # the package's own name, as uv tool list shows it
      repo: owner/mytool
      ref: v0.3.0                       # a tag, branch or commit; default: the default branch
    - npm: "@scope/thing"
      repo: owner/thing
      ref: 9f1c2e7
```

After a deploy, `rg`, `fzf`, `tool`, `mytool` and `thing` are on the user's `PATH`, as with the existing kinds.

## 2. How it works

### Release binaries (`github:`)

**Finding the release.** As the user on the VM, the deploy reads `https://api.github.com/repos/<owner>/<repo>/releases/latest`, or `/releases/tags/<tag>` when `version` is set, with Ansible's `uri` module. This runs on the VM, not on the machine running Ansible, like the curl scripts, so isolated networks go out through their router as usual. Drafts and pre-releases are skipped for "latest". That's how GitHub's `/latest` already works.

**Choosing the asset.** A new filter, `workstation_github_asset(release, tool, arch)`, picks one asset from the release:

1. When `asset:` is set, the one asset whose name matches that glob. None or several is an error that lists the asset names.
2. Otherwise, assets whose names say Linux (`linux`) and the VM's architecture (`x86_64`, `amd64`, `x64`; `aarch64`, `arm64` on ARM), with a supported type: `.tar.gz`, `.tgz`, `.tar.xz`, `.tar.bz2`, `.zip`, or no extension at all (a bare binary). Checksums, signatures, SBOMs, `.deb`, `.rpm`, `.AppImage` and `.apk` are dropped. If more than one is left, `musl` builds are preferred over `gnu` ones (decision 3). If it still isn't exactly one, the deploy stops before installing anything, lists what it found, and asks for `asset:`.

The architecture comes from `ansible_architecture` on the VM. Today every VM is x86-64, but the choice doesn't assume it.

**Downloading and checking.** `get_url` downloads the asset to `~/.cache/nixlab/`. GitHub's API gives a `sha256:` digest for each asset. When it does, `get_url` checks the download against it, and a mismatch fails the deploy. Older releases may have no digest. Those are downloaded without a check, and the deploy says so (decision 5).

**Unpacking.** Each release goes in its own folder, `~/.local/share/nixlab/github/<owner>/<repo>/<tag>/`, unpacked with `unarchive` (`remote_src: true`). `tar`, `xz` and `unzip` are already on workstations. A bare binary is copied in as `bin[0]`, mode `0755`.

**Commands on `PATH`.** For each name in `bin` (default: the repo name), the deploy looks for an executable file of that name anywhere in the unpacked folder, since archives put it at the top level, under `bin/`, or in a folder named after the release. It must find exactly one. Then it makes `~/.local/bin/<name>` a symlink to it. A symlink there that the deploy didn't make, or a real file, stops the deploy rather than being overwritten (decision 7).

**What's installed.** After a successful install, the deploy writes the tag to `~/.local/share/nixlab/github/<owner>/<repo>/installed`. `tools-installed.yml` reads these files, so the github kind fits the same `{name: version}` shape as npm and uv, and `workstation_tool_actions` treats it the same way:

| `version` | First deploy | Later deploys | `-e workstation_upgrade=true` |
|---|---|---|---|
| Not set | The latest release | Left as it is | Moved to the latest release |
| Set | That release | Put back on that release if `installed` differs | Not changed: edit `version` |

A change to `asset` or `bin` reinstalls the tool, like a changed `with:` on a uv tool, found by comparing with the install record.

**Removing.** Unlike curl tools, the deploy knows everything a github tool wrote. Taking one off the list removes its folder and the symlinks it made, if the install record says the deploy installed it. Each upgrade also removes the release folder it replaces, so only one release is kept.

**Dynamic binaries.** Static binaries (Go, Rust `musl`) run as they are. Ones linked against glibc run through nix-ld, which workstations already have, with `stdenv.cc.cc.lib`, `zlib` and `openssl`. A binary that needs another library fails with a missing `.so`. The fix is to add the library to nix-ld's list, as for uv's wheels.

### Source installs (`repo:` on `uv` and `npm`)

The tool keeps its kind and its **package name**. The name is what `uv tool list` and `npm ls` report, so the "is it installed" check and the removal logic don't change. `repo:` and `ref:` only change where it's installed from:

| Kind | Command, as the user |
|---|---|
| `uv` | `uv tool install --from git+https://github.com/<owner>/<repo>[@<ref>] <name>` (plus `--with`, `--python` as today) |
| `npm` | `npm install --global github:<owner>/<repo>[#<ref>]` |

- `git` is already on every VM ([modules/common.nix](../../modules/common.nix)), so uv and npm can clone.
- `version` doesn't go with `repo`: the version is what `ref` points at. Setting both is an error.
- **`ref` changes are found through the install record.** Any change to `repo` or `ref` reinstalls the tool (`uv tool install --reinstall`, or `npm install --global` again).
- **A branch or no `ref` is unpinned**, so a plain redeploy leaves it alone, and `-e workstation_upgrade=true` reinstalls it from the branch's current commit. A tag or a full commit hash doesn't move, so upgrades skip it. The deploy can't tell a tag from a branch without asking GitHub. It treats a full 40-character hash, or anything that matches the exact-version patterns (`v1.2.3`, `0.3.0`), as fixed, and everything else as a branch (decision 6).
- After installing, the deploy checks the package name is now in `uv tool list` or `npm ls`. If the repo's package has another name, the deploy stops with "installed as `<other>`, set `uv:`/`npm:` to that". Otherwise the deploy would reinstall it every time.

### Private repositories and rate limits

GitHub allows 60 unauthenticated API calls an hour per IP address, and every VM on an isolated network shares its router's WAN address. A workstation with a few github tools uses one call per tool per deploy, so this is enough for normal use. A token can be added as an optional secret:

```sh
# secrets/<network>/<host>.env
WORKSTATION_GITHUB_TOKEN='github_pat_...'
```

When it's set, the deploy sends it as `Authorization: Bearer` on the API calls and asset downloads (`no_log`), and gives it to git through a credential helper for source installs. That also allows private repos (decision 2). It isn't written to the user's env file.

### Checks before anything changes

`workstation_tools_errors` gets the new kind and keys. Like today, these are checked in `prepare.yml` before the switch, and every command runs as `argv:`, never through a shell:

- `github` and `repo`: `owner/repo`, matching `^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$`, not `.` or `..`.
- `version` on a github tool, and `ref`: `^[A-Za-z0-9][A-Za-z0-9._+-]*$`, so no `/`, spaces or leading `-` (decision 6).
- `asset`: a glob of `[A-Za-z0-9._*?+-]`.
- `bin`: a list of command names, `^[A-Za-z0-9][A-Za-z0-9._+-]*$`. Two tools can't put the same command on `PATH`.
- A github tool takes `github`, `version`, `asset`, `bin`. `repo` and `ref` go only on uv and npm, and not with `version`.
- The same repo can't be listed twice as a github tool.

## 3. Decisions needing approval

| # | Decision | Recommended | Alternative |
|---|---|---|---|
| 1 | Scope | Both: release binaries (`github:`) and source installs (`repo:` on uv/npm), in separate phases | Release binaries only. Source installs are the smaller change, though, and cover Python/Node repos that publish nothing. |
| 2 | Private repos and tokens | Optional `WORKSTATION_GITHUB_TOKEN` in the host's secrets file, used for the API, downloads and git | Public repos only. Simpler, but the rate limit can't be raised. |
| 3 | Several Linux assets for the arch | Prefer `musl`, otherwise stop and ask for `asset:` | Always require `asset:`. More typing, but nothing is guessed. |
| 4 | `version` on github tools | The release tag. `14.1.1` also matches tag `v14.1.1`, so it reads like npm and uv. Stored as the real tag. | The tag exactly as written. Simpler, but `version: "1.2.3"` fails on repos that tag `v1.2.3`. |
| 5 | Assets without a GitHub digest | Install, and say in the output that it wasn't checked | Refuse them unless the tool sets `sha256:`. Safer, but older releases then need a hash by hand. |
| 6 | `ref` | Tags, branches and full commit hashes, no `/` (so no `feature/x` branches). A full hash or version-like ref counts as fixed. | Allow `/` in refs too. It's safe with `argv:`, but `refs/…` names get confusing. |
| 7 | Command name already in `~/.local/bin` | Stop, unless the deploy's own record made it | Overwrite. Then a github tool can silently replace a uv tool's command. |
| 8 | Building from source with Nix (`fetchFromGitHub` in the workstation's NixOS configuration) | Not in this plan. It needs a Nix expression per tool, and `packages` already covers what's in nixpkgs. | Add `settings.nix_github` with a `src` hash and a build recipe. Reproducible, but heavy for a tools list. |

## 4. Changes

| Where | Change |
|---|---|
| [plugins/filter/workstation.py](../../plugins/filter/workstation.py) | `KINDS` gets `github`, and `TOOL_KEYS` gets `github: {github, version, asset, bin}`, plus `repo` and `ref` on npm and uv. New patterns and checks (section 2). `_normalize`, `_key`, `_argv` and `workstation_tool_actions` handle the github kind and `repo`/`ref`. New filters: `workstation_github_asset(release, tool, arch)`, `workstation_github_installed(results)` (the `installed` files) and `workstation_github_version_matches(tag, version)`. `workstation_pin_errors` and `workstation_tool_versions` cover github tools. |
| New `roles/workstation/tasks/github.yml`, included from [tools.yml](../../roles/workstation/tasks/tools.yml) for actions on github tools | Per tool, as the user: read the release, choose the asset, download with its digest, unpack to a fresh folder, find each `bin`, check `~/.local/bin`, make the symlinks, write `installed`, and remove the folder it replaces. Uninstall removes the folder and its symlinks. |
| [tools.yml](../../roles/workstation/tasks/tools.yml) | The existing install loop skips github actions, which go to `github.yml`. `~/.local/share/nixlab/github` is created with the other folders. For source installs with a token: a git credential helper for `github.com` that reads the token from the task's environment, never from a file. |
| [tools-installed.yml](../../roles/workstation/tasks/tools-installed.yml) | Reads every `~/.local/share/nixlab/github/*/*/installed` into `workstation_installed.github`. |
| [prepare.yml](../../roles/workstation/tasks/prepare.yml) | Reads `WORKSTATION_GITHUB_TOKEN` from the secrets file (`no_log`), and keeps it out of `workstation_secret_env`, so it isn't written to the env file. |
| [defaults/main.yml](../../roles/workstation/defaults/main.yml) | `workstation_github_dir`, and `workstation_github_api: https://api.github.com`. |
| [networks/schema/workstation.json](../../networks/schema/workstation.json) | The `tools` description mentions `github` and `repo`. |
| [plugins/filter/network_diagram.py](../../plugins/filter/network_diagram.py) | `_tool` shows `owner/repo@version (github)`, and `name (uv, owner/repo@ref)`. Today it treats any tool that isn't curl or npm as uv. |
| [README.md](../../roles/workstation/README.md), [env.example](../../roles/workstation/env.example) | A "From GitHub" section under Tools, the new rows in the kinds tables, and the token. |
| [tests/test_workstation.py](../../tests/test_workstation.py), [tests/test_network_diagram.py](../../tests/test_network_diagram.py) | Unit tests (section 5). |

## 5. Phases

Each phase leaves the repo working, and the unit tests pass after each one.

### Phase 1: Source installs (`repo:` and `ref:`)

- Checks, `_argv` for `--from git+https://…` and `github:owner/repo#ref`, reinstall on a changed `repo`/`ref`, upgrade only for unfixed refs, and the check that the package name matches after installing.
- Tests: `repo` with `version` is an error. Refs that must fail: `--upload-pack=x`, `a b`, `feature/x`, `..`. Actions for each row of the versions table, using the record. A hand-installed package of the same name isn't uninstalled.

### Phase 2: Release binaries, planning

- The `github` kind in checks, the install record and `workstation_tool_actions`. Also `workstation_github_asset` and the version matching. Nothing runs on a VM yet.
- Tests: asset choice from saved release JSON for real repos (ripgrep, fzf, gh, uv, jq, a release with only a `.deb`, one with `gnu` and `musl`), an `asset:` that matches none or two, `v` prefixes, digests present and missing, and two tools with the same `bin`.

### Phase 3: Release binaries, installing

- `github.yml`, `tools-installed.yml`, removal, and the `~/.local/bin` clash check.
- Checked against a throwaway workstation, as in phase 5.

### Phase 4: Token, diagram and docs

- `WORKSTATION_GITHUB_TOKEN`, the diagram, the schema description, README and `env.example`.

### Phase 5: Live check

On a throwaway workstation on an isolated network:

1. Deploy with `BurntSushi/ripgrep` pinned one release behind the latest, `junegunn/fzf` unpinned, `cli/cli` with `bin: [gh]` (its binary sits under `bin/` in the archive), and a uv tool from a repo at a tag. Check each command runs, `rg --version` shows the pin, and `gh` runs through nix-ld if it's dynamic.
2. Redeploy with no changes: no API calls change anything, and the run reports no changes.
3. Bump ripgrep's pin and redeploy: the old release folder is gone, and `rg` points at the new one.
4. Run with `-e workstation_upgrade=true`: fzf moves to the latest, ripgrep doesn't.
5. Put a real file at `~/.local/bin/fzf` before a deploy: the deploy stops and names it.
6. Remove fzf from the list: its folder and symlink are gone.
7. Add a private repo with a token, and check the token isn't in the env file or the deploy output.

## 6. Risks

- **Release assets are code from the repo's owner,** run as the user, like curl scripts. The digest check catches a broken download, not a bad release. List only repos you trust, and pin versions where it matters.
- **Asset names aren't standard.** The automatic choice will miss some repos. Then `asset:` is needed, and the error lists the names to choose from.
- **GitHub's API is needed at every deploy** for each github tool, even with nothing to change, to read the release. If GitHub is down, the deploy fails after the switch, as with npm or PyPI. Could be skipped for pinned tools that are already installed. That's a cheap improvement to add in phase 3 if it fits.
- **Rate limits:** 60 calls an hour, shared by every VM behind the same router. Deploying many workstations at once can hit it. The token raises it to 5,000.
- **Source installs build on the VM.** A Python package with C extensions, or an npm package with native modules, needs compilers that workstations don't have. Those fail with the build tool's error. Install such tools from a release instead, or add the compiler to `packages`.
- **Branches move.** An unpinned `ref` installs whatever the branch has at the time, so two workstations can differ.
- **The GitHub API's `digest` field is fairly new.** Releases from before it have no digest (decision 5).
