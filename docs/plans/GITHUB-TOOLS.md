# Plan: installing workstation tools from GitHub

A workstation's `settings.tools` installs from npm, PyPI (with uv), or an install script fetched with curl ([WORKSTATION-TOOLS.md](completed/WORKSTATION-TOOLS.md)). A tool that's only on GitHub can be installed only if its repo has an install script. The curl kind can already run one, pinned by putting a tag in the URL (`https://raw.githubusercontent.com/<owner>/<repo>/<tag>/install.sh`). The name checks reject `github:owner/repo` and `git+https://…`, so the deploy stops before anything changes.

This plan adds three ways to install from GitHub:

- **A `github:` tool kind** that downloads a prebuilt binary from a repo's **releases**, unpacks it in the user's home and puts its commands on `PATH`. This covers most Go and Rust CLIs, and anything else that ships Linux binaries.
- **A source checkout on the `github:` kind** (`source: true`), which clones the repo at a ref, optionally runs a build or install command from the repo, and links commands from the checkout into `PATH`. This is for repos that ship neither releases nor a package, such as collections of shell scripts, or tools built with `make`.
- **A `repo:` setting on `uv` and `npm` tools**, which installs a Python or Node package from the repo's **source**, at a tag, branch or commit. This is for packages that aren't on PyPI or npm, or a fork, or an unreleased fix.

All three install as the user, need no `sudo`, and go through the same install record, upgrade and removal logic as the existing kinds.

The same three work against a **Gitea** host in the network files, through a `gitea:` kind and a `server:` key (section 2, "Gitea servers"). That can be a gitea on the workstation's own network, or, from an isolated network, one on its upstream through a `reach:` entry, such as home's (`home.gitea`, 192.168.1.4).

The web UI's host panel gets a form for a workstation's `tools`, covering the existing kinds and the new ones. Today the panel only says to set `tools` in the YAML tab, and mistakes in it show up only when a deploy stops.

## Progress

Decisions 1–16 approved (2026-12-31).

- [x] Phase 1: source installs. `repo:` and `ref:` on npm and uv tools: the checks, `uv tool install --from '<name> @ git+https://github.com/<repo>[@<ref>]' <name>` and `npm install --global github:<repo>[#<ref>]`, a reinstall when `repo` or `ref` changes (or the package was installed by hand), upgrades only for refs that move, and `workstation_source_errors` after installing. Unit tests in `tests/test_workstation.py` (`SourceInstalls`). Checked by hand with uv 0.11 and npm (node:22): uv refuses a package whose name differs from `uv:` (`Package name ... does not match`), so the after-install check matters for npm. `uv tool upgrade` and `uv tool install --reinstall` both fetch a branch's current commit, and npm fetches it on every install. uv asks GitHub's API for a branch's commit (`/repos/<owner>/<repo>/commits/<ref>`), which counts against the 60-an-hour limit. Not checked live on a VM yet: phase 5 does that.
- [x] Phase 2: release binaries, planning. The `github` kind in the checks (repo, `version` as a tag, `asset` glob, `bin` commands, no command on `PATH` twice, the same repo not twice, compared without case), in the install record and in `workstation_tool_actions` (the versions table, a reinstall on a changed `asset` or `bin` or with no record, and removal). Its actions have no `argv`; each carries `github: {repo, dir, releases, bin}` for phase 3, where `releases` lists the API paths to try (`releases/latest`, or the tag as written and then with or without a `v`). New filters `workstation_github_asset` and `workstation_github_version_matches`. Tests use GitHub's answers for ripgrep 14.1.1, fzf 0.57.0, gh 2.63.0, uv 0.11.16 and jq 1.7.1, saved in `tests/fixtures/github-releases/`. Only uv's release has digests. jq's assets are bare binaries, and ripgrep has musl only for x86_64. Brought forward from phase 4: the diagram's `_tool` labels github tools and `repo:`, since it raised a `KeyError` on a kind it didn't know. Until phase 3, `prepare.yml` stops on any github tool, so none is skipped without a word. `workstation_github_installed` moves to phase 3, as its input is the files that phase's tasks read.
- [x] Phase 3: release binaries, installing. `roles/workstation/tasks/github.yml`, included from `tools.yml` for each github tool with something to do. It reads the release (the tag as written, then with or without a `v`), chooses the asset for `uname -m`, and downloads it with GitHub's digest when there is one. It unpacks into `.unpacking` beside the installed release, finds each command, and checks `~/.local/bin` (decision 7). Only then does it move the release into place, link the commands, drop links the old release had, write `installed` and remove the release it replaces. A `rescue` removes a half-done install and its download, so the previous release stays as it was. Removal deletes the tool's own links, its folder, and the owner's folder when it's empty. `tools-installed.yml` reads the `installed` files (`workstation_github_installed`, `workstation_github_installed_data`). New filters: `workstation_github_release`, `workstation_github_links`, `workstation_github_clashes`, `workstation_github_own_links`. Tools with nothing to do make no calls to GitHub, which settles the "API needed at every deploy" risk below. Checked first on this machine in a scratch home, then live (2026-12-31) on a throwaway `test` network (router 901, `test-ws` 902 on nixos-2611):
  1. ripgrep 15.2.0 (one behind 16.0.0), fzf pinned at 0.56.3, `cli/cli` with `bin: [gh]` unpinned, jq jq-1.7.1 (a bare binary), `uv: sampleproject` from `pypa/sampleproject` at a full commit hash, and `npm: n` from `tj/n` at v10.1.0. Each command ran from a fresh login shell at its version. gh 2.108.0's binary sits under `bin/` in its archive and was found there.
  2. A redeploy with no changes made no GitHub calls and changed no tool.
  3. ripgrep pinned to 16.0.0: the 15.2.0 folder was gone and `rg` pointed at 16.0.0. fzf, with its pin taken out, stayed at 0.56.3.
  4. `-e workstation_upgrade=true`: fzf moved to v0.77.0, and its old folder was removed. gh was reported as already the latest release. ripgrep, jq and the two source installs (fixed refs) didn't move.
  5. A real file at `~/.local/bin/fzf`, with fzf pinned back to 0.56.3: the deploy stopped, naming the file, and fzf's v0.77.0 install was left as it was. With the file removed, the next deploy installed 0.56.3.
  6. fzf and then gh taken off the list: their links and folders were gone. The empty owner folder was left behind at first; that's fixed now.

  Found on the way: the first test tool, `tox-dev/pipdeptree` at 4.2.24, now builds with meson and needs `cargo`, so `uv tool install` failed with the build's error (the "source installs build on the VM" risk). The deploy stopped there, before the github tools. Because the install record wasn't written, the next deploy reinstalled `n` once ("installing from github:tj/n#v10.1.0"), as designed. Also: while the test ran, VMs 400 (`router`) and 401 (`spark-master`) appeared on `vmbr2`, the bridge the test network had made. They're declared in no network file in this checkout, probably the UI machine's copy. `destroy-network` refused to remove the bridge while they use it, so `vmbr2` is still there and they were left alone. Phase 5's live checks should pick a bridge that's free in every copy of the network files.
- [x] Phase 3b: source checkouts. `source: true` with `ref`, `run` and `bin` paths in the checks (`run` an argv list whose command is a command name or `./path`, `bin` plain relative paths whose base names follow the command rules, release keys refused with `source` and `ref`/`run` refused without it), the install record and the actions (a reinstall on a changed `ref`, `run`, `bin` or `source`, or when the commit isn't a full-hash `ref`; upgrades only for branches and no `ref`). `roles/workstation/tasks/github-source.yml` fetches into `.unpacking` (`git init`, `fetch --depth 1 --no-tags`, `checkout --detach FETCH_HEAD`, with `GIT_TERMINAL_PROMPT=0`) and names the folder after the commit, plus a hash of `run:` when there is one (`workstation_github_checkout`). A changed build then gets its own folder, and the installed one stays until it's replaced. When that folder exists already, the clone is dropped and nothing runs again. `run:` runs with the env file loaded, as for npm and uv tools. `workstation_github_source_links` checks each `bin` is an executable file. The `~/.local/bin` check, linking, recording and clean-up are shared with releases in `github-clashes.yml` and `github-link.yml`. A failure removes the new checkout only. Checked locally on `tj/git-extras` (scripts, nothing run on this machine), then live (2026-12-31) on a throwaway `test-gh` network (router 941, `gh-ws` 942, bridge `vmbr42`):
  1. `tj/git-extras` at tag 7.5.0 with two scripts, and `antirez/kilo` at `master` with `run: [make]` and `gnumake` and `gcc` in `packages`, next to jq from a release. All three commands were on `PATH`, and kilo was built on the VM.
  2. A redeploy changed nothing but the NixOS switch.
  3. `-e workstation_upgrade=true` fetched only kilo's branch, which reported "still at 323d93b29bd8, as installed". git-extras, at a tag, wasn't fetched.
  4. `run: [make, nosuchtarget]`: the deploy stopped with "run: make nosuchtarget failed in the checkout (exit 2): make: *** No rule to make target 'nosuchtarget'". The new folder was removed, and the previous build and its link still worked. This message is new; before, it showed the env-loading wrapper's command line.

  The network, its bridge and its file were removed afterwards.
- [x] Phase 3c: Gitea servers (2026-12-31), apart from one check left for the home redeploy (below):
  - Gitea's `offers.yml` has `git` (with `plain_when: {setting: https, is: false}`), beside `oci-registry`, now marked `default: true`.
  - `_workstation_uses` is in `SERVICE_USES`. A use may leave `ref` out (`default: true`): it then means the network's only host offering the service, resolved by `check_services` and `host_relations` (`_default_provider`, `service_default`).
  - Service edges carry the login kind, so `host_secrets_readers` counts one only for a `secrets` login.
  - `check_workstation_gitea` checks that the gitea is on the workstation's own network or its upstream, and that it serves HTTPS. It warns about a certificate the workstation won't trust and about a missing `reach:` entry.
  - In `workstation.py`: the `gitea` kind and `server:` (keys and folders by the server's host ID), `workstation_gitea_servers`, `workstation_gitea_tokens` and `workstation_git_auth_env`. The token goes to git through `GIT_CONFIG_*` variables as an `Authorization` header for that server's URLs only.
  - In the deploy: `prepare.yml` resolves the servers and tokens and stops on their problems. `configure.yml` and the NixOS template trust a proxy's own CA. uv, npm and git get `UV_NATIVE_TLS`, `NODE_EXTRA_CA_CERTS` and `GIT_SSL_CAINFO`. `get_url` gets `SSL_CERT_FILE`, since it has no `ca_path`.
  - Tests in `tests/test_workstation_gitea.py`.

  Checked live (2026-12-31) on a throwaway `test-gh` network with its own gitea (Gitea 1.27.3, VM 943) behind a proxy (944), no PKI, and the workstation 942:
  1. Repos on that gitea: a release with a bare Linux binary, a scripts repo, and a Python and an npm package. Installed with `gitea:` (release), `gitea:` with `source: true` at a full commit hash, and `uv:`/`npm:` with `repo:` and `server:`. All four commands ran. The address was `https://git.test-gh.home.arpa/`, through the proxy, whose CA was added to `security.pki.certificateFiles`, with no certificate setting by hand.
  2. Gitea's release assets have no digest, as expected (decision 5's "not checked" path).
  3. Both repos made private and moved to v0.3.0 and `main`. Without a token, uv and npm stopped with git's authentication error (no prompt or hang), and the 0.2.0 installs kept working. Gitea answers 404, not 401, for a private release, so that message now says to set the token. With `WORKSTATION_GITEA_TOKEN` in `secrets/test-gh/gh-ws.env`, all four installed from the private repos, including the release download. The token wasn't in the deploy's output or in any file under the user's home or `/etc/nixos`.
  4. Fixed there: `get_url` has no `ca_path`, and the `~/.local/bin` check took the deploy's own links into the gitea folder for someone else's.
  5. Both gitea tools taken off the list: their links, folders, and the empty owner and host folders were gone.

  The network, its bridge, its file and its secrets were removed afterwards.

  **Left for the home redeploy:** using `server: home.gitea` from an isolated network. A test network has to use home's OpenBao PKI (`home.openbao`) to trust home's Gitea, and that needs home's OpenBao redeployed to give it an intermediate. The live home network is run from the UI machine's copy of the network files, not this checkout's (home's OpenBao is on NixOS 26.11 there). So this check happens there, once the UI has this branch: you'll update the UI and redeploy the home network, OpenBao included, yourself (2026-12-31). After that, on an isolated network with `security.pki: {provider: openbao, instance: home.openbao}` and upstream `home`:
  1. A `gitea:` tool and a uv tool with `server: home.gitea`, and no `reach:`. Validation warns "Add {host: home.gitea, port: 3000} to its reach:", and the workstation's deploy stops in `prepare.yml` with the same entry.
  2. With `reach: [{host: home.gitea, port: 3000}]`, then the router and the workstation redeployed: both install from `https://gitea.home.arpa:3000/`, with no certificate setting by hand.
  3. With the entry removed and the router redeployed, the next workstation deploy stops in `prepare.yml` again.

  Phase 5's step 8 (`ws` on home against home's Gitea) fits in the same redeploy.
- [x] Phase 4: token, diagram and docs (2026-12-31).
  - `WORKSTATION_GITHUB_TOKEN`, from the host's secrets in `prepare.yml` (`no_log`, never in the env file), goes to:
    - the API, as `Authorization: Bearer`;
    - downloads, through the asset's API URL with `Accept: application/octet-stream`, and `unredirected_headers` so GitHub's storage never gets it;
    - git, for checkouts and `repo:` installs, as basic auth for `x-access-token` in `GIT_CONFIG_*`, as `actions/checkout` does.
  - The diagram labels `owner/repo@version (gitea <server>)`, `(gitea <server> source)` and `(uv, <server>:<repo>@<ref>)`.
  - Docs: `workstation.json`'s `tools` description, the workstation README ("From GitHub", "From a Gitea", "Python and Node packages from a repo", the kinds, versions and files tables, removal), `env.example`'s tokens, and a note in gitea's README.
  - The GitHub token is covered by unit tests only, since this checkout has no GitHub token to try. Phase 5's step 10 checks it live.
- [x] Phase 4b: the web UI's tools form (2026-12-31).
  - Messages: `workstation_tools_errors` now starts a message about one key with its path, such as `settings.tools[2].ref must be …` (`_place`), and one about the whole entry with `settings.tools[2] (uv: x): …`. `prepare.yml` puts the file and host in front.
  - Checker: it runs `workstation_tools_errors` for every workstation as warnings (`check_workstation_tools`), with `tools` in `SETTINGS_CHECKED_ELSEWHERE`.
  - Schema: `x-kinds` on `tools.items` in `workstation.json`, with each kind's keys and their form descriptions. `x-visible-if` on `source` in the GitHub and Gitea kinds. `x-host-ref: gitea` with `x-upstream: true` on `server`, and `default: GitHub` on uv's and npm's `server`, which the picker shows as "default (GitHub)". `tests/test_schema.py` ties `x-kinds` to `KINDS` and `TOOL_KEYS`, and its walk goes into each kind. The "Form hints" table in `networks/README.md` has `x-kinds` and `x-upstream`.
  - Form: `KindList` in `forms.tsx`.
    - An add row: kind, then name, with **Add** disabled until the name is typed.
    - A card per tool, with a badge for its kind, a summary line, ↑/↓ and Remove, and its kind's fields. `x-visible-if` reads the tool's own keys, and `ref`/`server` show on npm and uv tools only with `repo`.
    - The "runs code" note on curl, GitHub and Gitea cards, and `run` shown as one command line.
    - The entry's own problem on its card. An entry the form can't edit is shown read-only, for the YAML tab.
    - The server picker lists the upstream network's gitea hosts. `HostPanel` passes the upstream, and the form fetches the overview only for a schema with `x-upstream`.
    - **Add reach** takes the entry the checker's warning asks for.
  - Helpers tested with Vitest in `forms.test.ts`, against the real schema. Typecheck, Vitest, and the build with its contrast check pass in the node image. `ui/README.md` describes the form.
  - Checked in a headless harness (removed afterwards), with the checker's real messages for a lab workstation:
    - the five starting tools, with the two-kind entry read-only and the bad `ref` flagged at its field;
    - the checkout's fields and its `make build` line, and `home.gitea (upstream)` among the server's options;
    - one tool of each kind added, a version edited, a tool moved and one removed, and **Add reach** adding `{host: home.gitea, port: 3000}` and then going;
    - screenshots at 560px and 400px wide.

    Fixed there: uv's and npm's server picker said "default (gitea)" where no server means GitHub. Not checked in the real UI with a server, or saved through the Review drawer: phase 5, step 9.

Revised 2026-12-31 against `main`: Gitea servers now go through the service contracts (`offers.yml`, `service_endpoint`, `SERVICE_USES`) instead of a filter taken from the gitea role. Home's Gitea address is corrected, and the upstream network's Gitea is in scope now that [UPSTREAM-REACH.md](completed/UPSTREAM-REACH.md) is done (decisions 15 and 16).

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

    # Source checkouts
    - github: owner/shell-tools
      source: true
      ref: v2.0.0                       # a tag, branch or commit; default: the default branch
      bin: [shell-tool, bin/other]      # files in the checkout; each is linked by its base name
    - github: owner/built-tool
      source: true
      ref: v1.4.0
      run: [make, build]                # optional: an argv list, run in the checkout
      bin: [out/built-tool]

    # From a Gitea host on the same network
    - gitea: me/mytool                  # the same keys as github:, release or source
      server: gitea                     # a gitea host on this network; default: the only one
      version: "0.2.0"
    - uv: mypkg
      repo: me/mypkg
      server: gitea                     # repo: on uv and npm takes server: too; default: github.com

    # From the upstream network's Gitea (an isolated network's workstation)
    - gitea: me/othertool
      server: home.gitea                # <upstream>.<host>; needs the reach: entry below

    # Python and Node packages from source
    - uv: mytool                        # the package's own name, as uv tool list shows it
      repo: owner/mytool
      ref: v0.3.0                       # a tag, branch or commit; default: the default branch
    - npm: "@scope/thing"
      repo: owner/thing
      ref: 9f1c2e7
reach:
  - {host: home.gitea, port: 3000}      # only for a server: on the upstream network
```

After a deploy, `rg`, `fzf`, `tool`, `shell-tool`, `other`, `built-tool`, `mytool`, `othertool` and `thing` are on the user's `PATH`, as with the existing kinds.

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

### Source checkouts (`github:` with `source: true`)

For repos with no release assets and no package. Instead of reading a release, the deploy clones the repo, and the rest works like release binaries: one folder per install, symlinks in `~/.local/bin`, an `installed` file, the same clash check (decision 7), and the same removal.

**Cloning.** As the user, in a fresh folder, with every command as `argv:`:

1. `git init`, then `git fetch --depth 1 https://github.com/<owner>/<repo> <ref>` (or `HEAD` with no `ref`). GitHub allows fetching a tag, a branch or a full commit hash this way, so all three take the same path.
2. `git checkout --detach FETCH_HEAD`, then `git rev-parse HEAD` for the commit.
3. The folder is renamed to `~/.local/share/nixlab/github/<owner>/<repo>/<commit>/`. If that commit is already installed, the new clone is dropped and nothing else runs.

Submodules aren't fetched. A repo that needs them must do it in `run:`.

**`run:` (optional).** An argv list run once in the new checkout, as the user, after cloning and before linking: `[make, build]`, `[./build.sh, --prefix, .]`. It's never passed to a shell. The first element is a command name (`make`, `bash`) or a path inside the checkout starting with `./`. The command must be on the user's `PATH`, so a build that needs `go`, `cargo` or a C compiler needs it in `packages`. A non-zero exit fails the deploy, leaves the previous install as it was, and removes the new folder.

**`bin:` (required).** Paths of files in the checkout, relative to its top, such as `shell-tool` or `out/built-tool`. After `run:`, each must exist and be executable, and `~/.local/bin/<base name>` becomes a symlink to it. Two entries with the same base name are an error.

**What's installed.** The `installed` file holds the ref as written and the commit. Changes to `ref`, `run` or `bin` reinstall, found through the install record. Upgrades follow decision 6: with a branch or no `ref`, a plain redeploy leaves it alone, and `-e workstation_upgrade=true` fetches the branch again and reinstalls if the commit moved. A tag or full hash is fixed, so upgrades skip it. Each reinstall removes the folder it replaces.

**Removing.** The folder and its symlinks, as for release binaries. That's complete only when `run:` writes inside the checkout. A `run:` that installs elsewhere, such as `make install PREFIX=~/.local`, leaves those files behind, like a curl script. The README says to build in the checkout and list the result in `bin:`.

**Why not a script written in the network file.** A `script: |` key run with `bash` would also cover these repos, and its text would be visible and versioned in git, which a curl URL isn't. It's left out (decision 9) because:
- Every other check runs before the switch on `argv:` commands that are never passed to a shell. A free-form script can't be checked there.
- The deploy couldn't know what the script wrote, so removal would fall back to reporting only, as for curl.
- Repos that need a script usually need a compiler too, and that has to be in `packages` whichever way the build is started.
- A script that the repo ships can already run with `run: [./install.sh]`, or with the curl kind.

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

When it's set, the deploy sends it as `Authorization: Bearer` on the API calls and asset downloads (`no_log`), and gives it to git through a credential helper for source installs. That also allows private repos (decision 2). It isn't written to the user's env file. `WORKSTATION_GITEA_TOKEN` works the same way for a Gitea server. When the workstation's tools use more than one server (its own network's and the upstream's), each server's token is `WORKSTATION_GITEA_TOKEN_<host id>`, with the host ID in capitals and `.` and `-` as `_`, for example `WORKSTATION_GITEA_TOKEN_HOME_GITEA`. A plain `WORKSTATION_GITEA_TOKEN` is then an error, since it's unclear which server gets it.

### Checks before anything changes

`workstation_tools_errors` gets the new kind and keys. Like today, these are checked in `prepare.yml` before the switch, and every command runs as `argv:`, never through a shell:

- `github` and `repo`: `owner/repo`, matching `^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$`, not `.` or `..`.
- `version` on a github tool, and `ref`: `^[A-Za-z0-9][A-Za-z0-9._+-]*$`, so no `/`, spaces or leading `-` (decision 6).
- `asset`: a glob of `[A-Za-z0-9._*?+-]`.
- `bin`: a list of command names, `^[A-Za-z0-9][A-Za-z0-9._+-]*$`. Two tools can't put the same command on `PATH`.
- A github tool takes `github`, `version`, `asset`, `bin`. With `source: true` it takes `github`, `source`, `ref`, `run`, `bin` instead, and `bin` is required. `repo` goes only on uv and npm, `ref` only on uv and npm with `repo` and on source checkouts, and neither goes with `version`.
- `bin` on a source checkout: relative paths, each segment `^[A-Za-z0-9._+-]+$`, no `.` or `..` segment, no leading `/`. The base names follow the command-name rule above.
- `run`: a non-empty list of strings, never a single string. The first is a command name (`^[A-Za-z0-9][A-Za-z0-9._+-]*$`) or `./` followed by a path that follows the `bin` rule. The other arguments can't contain NUL or newlines.
- The same repo can't be listed twice as a github tool, or twice on the same Gitea server.
- `gitea` follows the `github` rules. `server` is a host name on the same network, or `<upstream>.<host>` on an isolated network's upstream, or left out when the network has exactly one gitea. It goes only on gitea tools and on uv and npm tools with `repo`. `workstation_tools_errors` only checks the name's form. Whether the host exists, offers `git`, serves HTTPS and can be reached needs the network files, so the network checker does that (next section).

### Gitea servers (`gitea:` and `server:`)

Gitea's API has GitHub's release endpoints under `/api/v1` (`/repos/<owner>/<repo>/releases/latest` and `/releases/tags/<tag>`), with assets that have a `name` and a `browser_download_url`. Its repos clone over HTTPS like GitHub's. So everything above works against a Gitea host once the address isn't fixed to `github.com`.

**Naming the server (decision 13).** A `gitea:` tool takes the same keys as a `github:` tool (release or `source: true`), plus `server:`. `repo:` on uv and npm tools also takes `server:`, and without it means GitHub. `server` names a gitea host in one of two ways:
- a bare name, a host **on the workstation's own network**, as a `gitea_runner`'s `settings.gitea` does. Left out, it's the network's only gitea host, never the upstream's. With none or several, that's an error;
- `<upstream>.<host>`, such as `home.gitea`, a host on an isolated network's **upstream**, reached through a `reach:` entry (decision 15, "The upstream network's Gitea" below).

Naming the host instead of a URL lets the checker say it exists, and the deploy works out its address from the network files.

**A service contract, not the gitea role's settings (decision 16).** Roles learn about other hosts only through the network files, `offers.yml` and `service_endpoint` (docs/plans/NEW-ROLES-DEVELOPMENT.md, F8, enforced by `tests/test_role_coupling.py`). So the workstation doesn't reuse the gitea role's `gitea_url`:
- [roles/gitea/offers.yml](../../roles/gitea/offers.yml) gains a second service, `git`, beside `oci-registry`: `port: http_port`, `tls: pki_on_home`, `login: hand`. Repos, releases and the API all come from Gitea's web server, so this is the same port and TLS as the registry. With two services, a consumer has to name the one it wants. The k3s registry already names `oci-registry`.
- The workstation adds itself to `SERVICE_USES` in [network_config.py](../../plugins/filter/network_config.py): one use per distinct server in its tools, `{ref, service: git, setting: tools[i].server, why: "installs tools from it"}`. Tools with no `server` use the network's only gitea, as above. Then `check_services` checks that the host exists and offers `git`, and `host_relations` gives a `service` edge. The gitea (and the proxy, when Gitea is reached through a route under the proxy's own CA) is deployed before the workstation and is shown on the diagram, and the deploy order follows it.
- `service` edges count as "reads its secrets" (`SECRET_READING_SOURCES`), which would list the workstation among the gitea's secret readers. A `git` login is `hand`, so `host_secrets_readers` counts a `service` edge only when its service's login is `secrets`. The k3s registry's edge (also `hand`) drops out with it, which is right. `tests/test_host_secrets_sharing.py` is updated to match.

**The address.** A new filter, `workstation_gitea_servers(nixlab, host_id)`, gives each server the workstation's tools use, from `service_endpoint(inventory, gitea, "git", workstation)`: its host ID, base URL, whether its certificate is from the OpenBao PKI or the proxy's own CA, and the problem when it can't be used. The base URL is:
- with a proxy route on the gitea's own network, when the workstation is on that network: `https://<route fqdn>/`. That's agent-developer's and workstation-lab's `git` route;
- when the gitea serves HTTPS itself (`tls: pki`, a home network with OpenBao certificates): `https://<its DNS name>:<http_port>/`. For home's, that's `https://gitea.home.arpa:3000/`. Gitea serves HTTPS on `http_port` as well as 443, and its certificate covers `gitea.home.arpa`, the `git` alias and its address. This doesn't follow `public_host`, which is for people and may be a name only the home router knows. It's also worked out from the network files only. The gitea role's own `gitea_https` also waits for the certificate's fact, which only the gitea's deploy has;
- otherwise Gitea is plain HTTP to this workstation, and its tools are an error (decision 14). That includes an upstream gitea that's reached only through its network's proxy. `reach:` opens one port on one host, and a route is on the proxy, not the gitea.

**Trusting its certificate.** A certificate from an OpenBao PKI is trusted when the workstation's network uses the same PKI instance (`security.pki.instance`). On home, agent-developer and workstation-lab that's `home.openbao`, and `pki-trust.nix` puts its root in the system bundle, so git accepts it. Gitea through a route under the proxy's own CA (a network without a PKI) is trusted the way gitea_runner does it: the workstation's NixOS configuration adds `secrets/<network>/<proxy>-ca.crt` to `security.pki.certificateFiles`, and the `service` edge to the proxy makes sure the file is there first. The deploy's own calls (`uri`, `get_url`) are given `ca_path: /etc/ssl/certs/ca-certificates.crt`, the system's bundle. uv and npm don't read the system's certificates by default. For installs from a Gitea, the deploy sets `UV_NATIVE_TLS=1` and `NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt` on those commands only. A server whose certificate the workstation won't trust is a checker warning and a stop in `prepare.yml`, before anything changes.

**What's different from GitHub:**
- **No digest.** Gitea's release API doesn't give a sha256 for each asset, so Gitea downloads always take decision 5's "not checked" path. Phase 2 confirms this against the Gitea version in use.
- **The commands.** uv: `git+https://<base>/<owner>/<repo>[@<ref>]`. npm: `git+https://<base>/<owner>/<repo>.git[#<ref>]`, since the `github:` shorthand is GitHub only. Source checkouts fetch from `https://<base>/<owner>/<repo>`. `<base>` is the base URL above, port included.
- **Fetching by commit hash** depends on the server's git settings. Phase 5 checks it on home's Gitea. If it's refused, the deploy fetches the whole default branch and checks out the commit.
- **Token:** `WORKSTATION_GITEA_TOKEN` (or `WORKSTATION_GITEA_TOKEN_<host id>`, see "Private repositories and rate limits") in the host's secrets file, sent as `Authorization: token …` to that server only, and given to git for it through the same credential helper. No rate limit applies.
- **The install record and folders** use the server's host ID, so `~/.local/share/nixlab/gitea/<host id>/<owner>/<repo>/…`. The same repo name on GitHub, on the network's own Gitea and on the upstream's doesn't clash.

**The upstream network's Gitea (decision 15).** An isolated network's router drops connections to private networks, home's LAN included. A `reach:` entry naming `<upstream>.<host>` opens one port on one upstream host for one host here ([UPSTREAM-REACH.md](completed/UPSTREAM-REACH.md), done). For `server: home.gitea`:
- The workstation needs `reach: [{host: home.gitea, port: 3000}]`, the `git` service's port from `service_endpoint`. Without it, the checker warns with the entry to add, as `warn_spark_s3_reach` does for `s3.host`, and the workstation's `prepare.yml` stops on it. Reach already knows 3000, 443 and 80 as ports a gitea listens on, so it doesn't warn about the port.
- The router publishes a DNS record for each reached upstream host (`gitea.home.arpa`), so the base URL is the same as from home: `https://gitea.home.arpa:3000/`.
- The certificate is from home's OpenBao. It's trusted when the workstation's network uses `home.openbao` for its PKI, as agent-developer and workstation-lab do. Otherwise the checker warns, as above.
- Only the upstream. A gitea on another network attached to the same transit gateway isn't allowed yet. The form would need a second list of hosts, and nothing needs it so far. Validation names the rule.

### Web UI: the tools form in the host panel

A workstation's settings in the host panel ([HostPanel.tsx](../../ui/web/src/diagram/HostPanel.tsx), built by `HostFields` in [forms.tsx](../../ui/web/src/forms.tsx)) come from [workstation.json](../../networks/schema/workstation.json). `tools` is a list of mappings with no `properties`, so `supported()` is false and the panel says "Set in the YAML tab". Each tool takes different keys by kind, which the form can't build from the schema today.

**The schema describes each kind (decision 10).** A new form hint, `x-kinds`, on `tools.items` gives each kind's keys as ordinary schema properties. The key that names the kind (`npm`, `uv`, `curl`, `github`) comes first:

```json
"tools": {
  "type": "array",
  "description": "Tools installed in the user's home with npm, uv, curl or from GitHub. See roles/workstation/README.md.",
  "items": {
    "type": "object",
    "x-kinds": {
      "npm":    {"label": "npm",    "properties": {"npm": {...}, "version": {...}, "repo": {...}, "ref": {...}}},
      "uv":     {"label": "uv",     "properties": {"uv": {...}, "version": {...}, "with": {...}, "python": {...}, "repo": {...}, "ref": {...}}},
      "curl":   {"label": "curl",   "properties": {"curl": {...}, "creates": {...}}},
      "github": {"label": "GitHub", "properties": {"github": {...}, "source": {...}, "version": {...}, "asset": {...},
                                                   "ref": {...}, "run": {...}, "bin": {...}}},
      "gitea":  {"label": "Gitea",  "properties": {"gitea": {...}, "server": {"x-host-ref": "gitea", "x-upstream": true, ...}, "source": {...}, ...}}
    }
  }
}
```

- Each key has a `description` written for the form (what it means, an example, and the default), shown in its tip as for other settings.
- Inside a GitHub tool, `x-visible-if` shows `version` and `asset` when `source` is off, and `ref` and `run` when it's on. Today `x-visible-if` only reads a host's top-level settings, so it learns to read the item it's in.
- `schema_problems` ignores `x-` keys, so the checker doesn't change. `tests/test_schema.py` checks that `x-kinds` keys are the kinds in `plugins/filter/workstation.py` (`KINDS` and `TOOL_KEYS`), so the form and the deploy can't drift apart. Its `walk` also goes into each kind's `properties`, so the `x-host-ref` and `x-visible-if` checks cover them. The "Form hints" table in [networks/README.md](../../networks/README.md) gets the new row.

**The list.** A new `KindList` in `forms.tsx`, used when `items` has `x-kinds`, works like `ObjectList`, with reordering and Remove:

- **Adding a tool:** a row at the bottom with a kind select (npm · uv · curl · GitHub release · GitHub source · Gitea release · Gitea source) and the name field for that kind (package, URL or `owner/repo`). **Add** appends `{<kind>: <name>}`, plus `source: true` for a GitHub source checkout. Nothing is appended until the name is filled in, like the environment's add row. An empty entry would only add a problem to the draft.
- **Each tool** is a card headed by its kind (a `badge`) and name, for example `GitHub · BurntSushi/ripgrep @14.1.1 → rg`. The card body has the fields for its kind, built by `Setting` as usual. A tool's kind can't be changed in place: remove it and add it again, since the keys differ.
- **`server`** uses the existing host picker (`x-host-ref: gitea`), listing the network's gitea hosts, with "default (<name>)" when there's one. A new hint, `x-upstream: true`, adds the upstream network's gitea hosts on an isolated network, as `home.gitea`. They come from the same overview list the palette's "Upstream access" item uses (`upstreamTargets` in [diagram/drop.ts](../../ui/web/src/diagram/drop.ts)). When an upstream server has no `reach:` entry for it, the card shows the checker's warning and an **Add reach** button that appends `{host: home.gitea, port: 3000}` to the host's `reach:` in the same draft. On uv and npm tools, `server` is shown only once `repo` is set.
- **Lists of strings** (`bin`, `with`, `run`) use the existing chips. `run` is an argv list, so its card also shows it as one line of code, such as `make build`, with any argument that has a space in it quoted. That way the order and the separate arguments are visible. The form never splits a typed command line into arguments, so it can't guess wrong about quoting.
- **Running code:** curl, GitHub and Gitea cards carry a one-line note: "Runs code from this source as `<user>` on every deploy that installs it." No confirmation dialog: adding a tool isn't destructive, and the draft is reviewed before it's saved.
- **Tools that don't fit** (an entry with two kinds, or a key its kind doesn't take) are shown read-only with their problem and a pointer to the YAML tab, like the "Other values" block, and kept as they are.

**Problems at the fields (decision 11).** `workstation_tools_errors` runs only in the deploy's `prepare.yml` today, so a wrong tool shows up only when a deploy stops. The network checker in [network_config.py](../../plugins/filter/network_config.py) will also run it for every workstation host, as **warnings**, with `tools` added to `SETTINGS_CHECKED_ELSEWHERE`. The draft, the Review drawer and the form then show them, and the workstation's own deploy still stops on them in `prepare.yml`. Warnings rather than errors, so a mistake in one workstation's tools doesn't block saving the file or deploying the network's other hosts.

For the form to put a message on a field, `problemAt` needs the path as its own word, as in `settings.tools[2].ref is not …`. The messages in `workstation_tools_errors` are reworded to start with the key's full path. The problem with a whole entry, such as "must have exactly one of", goes on its card.

**What the form doesn't do (decision 12).** It doesn't ask GitHub for releases or asset names. Saving a draft makes no outside calls, and the deploy's error already lists the asset names when `asset:` is needed. It doesn't show what's installed on the VM either: only the deploy knows that, and the run's output says it.

## 3. Decisions needing approval

| # | Decision | Recommended | Alternative |
|---|---|---|---|
| 1 | Scope | All three: release binaries (`github:`), source checkouts (`source: true`) and source installs (`repo:` on uv/npm), in separate phases | Release binaries only. Source installs are the smaller change, though, and cover Python/Node repos that publish nothing. |
| 2 | Private repos and tokens | Optional `WORKSTATION_GITHUB_TOKEN` in the host's secrets file, used for the API, downloads and git | Public repos only. Simpler, but the rate limit can't be raised. |
| 3 | Several Linux assets for the arch | Prefer `musl`, otherwise stop and ask for `asset:` | Always require `asset:`. More typing, but nothing is guessed. |
| 4 | `version` on github tools | The release tag. `14.1.1` also matches tag `v14.1.1`, so it reads like npm and uv. Stored as the real tag. | The tag exactly as written. Simpler, but `version: "1.2.3"` fails on repos that tag `v1.2.3`. |
| 5 | Assets without a GitHub digest | Install, and say in the output that it wasn't checked | Refuse them unless the tool sets `sha256:`. Safer, but older releases then need a hash by hand. |
| 6 | `ref` | Tags, branches and full commit hashes, no `/` (so no `feature/x` branches). A full hash or version-like ref counts as fixed. | Allow `/` in refs too. It's safe with `argv:`, but `refs/…` names get confusing. |
| 7 | Command name already in `~/.local/bin` | Stop, unless the deploy's own record made it | Overwrite. Then a github tool can silently replace a uv tool's command. |
| 8 | Building from source with Nix (`fetchFromGitHub` in the workstation's NixOS configuration) | Not in this plan. It needs a Nix expression per tool, and `packages` already covers what's in nixpkgs. | Add `settings.nix_github` with a `src` hash and a build recipe. Reproducible, but heavy for a tools list. |
| 9 | Install scripts for repos without releases or a package | A source checkout (`source: true`) with an optional `run:` argv list from the repo and `bin:` paths in the checkout | A `script:` written in the network file and run with `bash`. Visible and versioned, but can't be checked before the switch, breaks the no-shell rule, and can't be cleanly removed. |
| 10 | How the form learns each tool kind's keys | A form hint, `x-kinds`, in `workstation.json`, read by a generic `KindList`, and tested against `TOOL_KEYS` | A tools form written by hand for workstations. Quicker, but a second copy of the keys that the tests can't tie to the deploy. |
| 11 | Tool problems before a deploy | The network checker runs `workstation_tools_errors` as warnings, so the form, the draft and Review show them | As errors. Then saving is refused, and one workstation's bad tool blocks deploying the whole network. |
| 12 | Looking up GitHub releases from the form | Not in this plan. The deploy's error lists the assets. | A **Find assets** button, with the UI server calling GitHub's API. Handy for `asset:`, but it adds outside calls and the rate limit to the UI server. |
| 13 | Gitea servers | A `gitea:` kind with `server:` naming a gitea host on the same network (default: the only one) or the upstream's (decision 15), and `server:` on uv/npm `repo:` | `server: https://…`, any URL. Works for Gitea outside the network files, but nothing can check it, and the address can't follow the host's settings. |
| 14 | A Gitea that serves plain HTTP | Not allowed: an error naming the host's `https` setting | Allowed. Downloads and the token would then cross the network in clear. |
| 15 | The upstream network's Gitea | In scope: `server: <upstream>.<host>` on an isolated network's workstation, with a `reach:` entry for the `git` port (warned about without one), trusted when both networks use the same OpenBao PKI. Not other networks across a transit gateway. | Own network only. Then an isolated network's workstation needs its own gitea, or the repo copied there, to install from home's. |
| 16 | How the workstation finds a Gitea's address | A `git` service in the gitea's `offers.yml`, a workstation entry in `SERVICE_USES`, and `service_endpoint`. Validation, the deploy order and the diagram come with it. Service edges count as reading secrets only for a `secrets` login. | A `gitea_base_url` filter moved out of the gitea role's `gitea_url`. It leans on the role's internals, which `test_role_coupling.py` is there to stop, and adds no dependency edge. |

## 4. Changes

| Where | Change |
|---|---|
| [plugins/filter/workstation.py](../../plugins/filter/workstation.py) | `KINDS` gets `github`, and `TOOL_KEYS` gets `github: {github, version, asset, bin}`, plus `repo` and `ref` on npm and uv. New patterns and checks (section 2). `_normalize`, `_key`, `_argv` and `workstation_tool_actions` handle the github kind and `repo`/`ref`. New filters: `workstation_github_asset(release, tool, arch)`, `workstation_github_installed(results)` (the `installed` files) and `workstation_github_version_matches(tag, version)`. `workstation_pin_errors` and `workstation_tool_versions` cover github tools. |
| [roles/gitea/offers.yml](../../roles/gitea/offers.yml), [roles/gitea/README.md](../../roles/gitea/README.md) | The `git` service (port `http_port`, `tls: pki_on_home`, `login: hand`), and what it offers. The gitea role itself doesn't change. |
| [plugins/filter/network_config.py](../../plugins/filter/network_config.py) (services) | A workstation entry in `SERVICE_USES`, one use per server in its tools. `host_secrets_readers` counts a `service` edge only when the service's login is `secrets`. |
| [plugins/filter/workstation.py](../../plugins/filter/workstation.py) (servers) | `workstation_gitea_servers(nixlab, host_id)`: each server's host ID, base URL, CA and problem, from `service_endpoint`. |
| [roles/workstation/files/configuration.nix](../../roles/workstation/files/configuration.nix) or a template | When a server is reached through a route under the proxy's own CA, `secrets/<network>/<proxy>-ca.crt` in `security.pki.certificateFiles`, as gitea_runner does. |
| New `roles/workstation/tasks/github.yml`, included from [tools.yml](../../roles/workstation/tasks/tools.yml) for actions on github tools | Per tool, as the user: read the release, choose the asset, download with its digest, unpack to a fresh folder, find each `bin`, check `~/.local/bin`, make the symlinks, write `installed`, and remove the folder it replaces. Uninstall removes the folder and its symlinks. |
| New `roles/workstation/tasks/github-source.yml`, included from `github.yml` for source checkouts | Clone at the ref into a fresh folder, skip if the commit is installed, run `run:`, check each `bin`, then the same linking, `installed` file and cleanup as release binaries. |
| [tools.yml](../../roles/workstation/tasks/tools.yml) | The existing install loop skips github actions, which go to `github.yml`. `~/.local/share/nixlab/github` is created with the other folders. For source installs with a token: a git credential helper for `github.com` that reads the token from the task's environment, never from a file. |
| [tools-installed.yml](../../roles/workstation/tasks/tools-installed.yml) | Reads every `~/.local/share/nixlab/github/*/*/installed` into `workstation_installed.github`. |
| [prepare.yml](../../roles/workstation/tasks/prepare.yml) | Reads `WORKSTATION_GITHUB_TOKEN` and the `WORKSTATION_GITEA_TOKEN*` tokens from the secrets file (`no_log`), and keeps them out of `workstation_secret_env`, so they aren't written to the env file. Stops on a server's problem from `workstation_gitea_servers` (no reach, plain HTTP, an untrusted certificate) before the switch. |
| [defaults/main.yml](../../roles/workstation/defaults/main.yml) | `workstation_github_dir`, and `workstation_github_api: https://api.github.com`. |
| [plugins/filter/network_diagram.py](../../plugins/filter/network_diagram.py) | `_tool` shows `owner/repo@version (github)`, and `name (uv, owner/repo@ref)`. Today it treats any tool that isn't curl or npm as uv. |
| [networks/schema/workstation.json](../../networks/schema/workstation.json) | The `tools` description mentions `github` and `repo`. `x-kinds` on `tools.items`, with each kind's keys and their descriptions for the form. |
| [plugins/filter/network_config.py](../../plugins/filter/network_config.py) | Runs `workstation_tools_errors` for workstation hosts as warnings. `tools` goes in `SETTINGS_CHECKED_ELSEWHERE`. Beyond what `check_services` does for the `git` use: the default server, that the server serves HTTPS to this workstation, that the workstation trusts its certificate, a `reach:` entry for an upstream server (a warning, with the entry), no server on another network but the upstream, and the token names. |
| [ui/web/src/forms.tsx](../../ui/web/src/forms.tsx), [ui/web/src/api.ts](../../ui/web/src/api.ts) | `x-kinds` in `SchemaProp`. `supported()` accepts it. New `KindList`, with its add row, cards, the `run` line and the "runs code" note. `x-visible-if` reads the enclosing item inside a list. `x-upstream` on the host picker, and the **Add reach** button. Styles in [styles.css](../../ui/web/src/styles.css) reuse `subcard`, the chips and `badge`. |
| [networks/README.md](../../networks/README.md), [ui/README.md](../../ui/README.md) | The `x-kinds` and `x-upstream` rows in "Form hints" (and `x-host-ref`'s row, which can now be a list of types), and the tools form. |
| [tests/test_schema.py](../../tests/test_schema.py), [tests/test_network_config.py](../../tests/test_network_config.py) | `x-kinds` matches `KINDS` and `TOOL_KEYS`, and `walk` goes into it. A workstation with a bad tool gets a warning at `settings.tools[i].<key>`, not an error. |
| [tests/test_services.py](../../tests/test_services.py), [tests/test_host_secrets_sharing.py](../../tests/test_host_secrets_sharing.py) | The `git` endpoint for home's gitea (`https://gitea.home.arpa:3000/`, `pki`), for a gitea behind a route, and from an isolated network to `home.gitea`. A workstation's `service` edges, and that it isn't one of the gitea's secret readers. The k3s registry's edge no longer counts as one either. |
| [README.md](../../roles/workstation/README.md), [env.example](../../roles/workstation/env.example) | A "From GitHub" section under Tools, the new rows in the kinds tables, and the token. |
| [tests/test_workstation.py](../../tests/test_workstation.py), [tests/test_diagram.py](../../tests/test_diagram.py) | Unit tests (section 5). |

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

### Phase 3b: Source checkouts

- `source`, `ref`, `run` and path `bin` in the checks and the install record, `github-source.yml`, and upgrades for unfixed refs.
- Tests: `run` as a string, `run: [../x]`, `run: [/bin/sh]`, `bin: [../x]`, `bin: [/etc/passwd]`, two `bin` paths with the same base name, `ref` without `source`, `version` or `asset` with `source`, and actions for a tag, a branch, and a changed `run`.

### Phase 3c: Gitea servers

- The `git` service in gitea's `offers.yml`, the workstation in `SERVICE_USES`, and the change to `host_secrets_readers`. `workstation_gitea_servers`. The `gitea` kind and `server` in the checks, the record and the folders. `ca_path`, `UV_NATIVE_TLS` and `NODE_EXTRA_CA_CERTS` for Gitea installs, and the proxy's own CA in the NixOS configuration. `WORKSTATION_GITEA_TOKEN` and `WORKSTATION_GITEA_TOKEN_<host id>`.
- Upstream servers: `<upstream>.<host>` refs, the `reach:` warning, and the PKI check.
- Tests: `server` naming no host, a non-gitea host, or a host on a network that isn't this one or its upstream; `home.gitea` from a home network; no `server` with two gitea hosts, or with none (and only the upstream's); a plain-HTTP Gitea; an upstream gitea without a `reach:` entry, with one on the wrong port, and on a network with another PKI; the base URLs for home's gitea, for agent-developer's through its route, and for `home.gitea` from an isolated network; the commands for uv and npm with `server`; two servers and a plain `WORKSTATION_GITEA_TOKEN`; asset choice from saved Gitea release JSON. The existing gitea and gitea_runner tests don't change.

### Phase 4: Token, diagram and docs

- `WORKSTATION_GITHUB_TOKEN`, the diagram (`owner/repo@ref (github source)` for checkouts, `owner/repo@version (gitea <server>)` for Gitea), the schema description, README and `env.example`.

### Phase 4b: Web UI tools form

- `x-kinds` in the schema and its test, the checker's warnings, and the reworded messages.
- `KindList` and the in-item `x-visible-if`, following the `ui-frontend` skill. Built and checked in Docker as for other UI changes. With the headless harness: add one tool of each kind, edit, reorder, remove, see a bad `ref` flagged at its field, see a hand-written entry with two kinds shown read-only, and on an isolated network pick `home.gitea` as a server and add its `reach:` entry with **Add reach**.

### Phase 5: Live check

On a throwaway workstation on an isolated network:

1. Deploy with `BurntSushi/ripgrep` pinned one release behind the latest, `junegunn/fzf` unpinned, `cli/cli` with `bin: [gh]` (its binary sits under `bin/` in the archive), and a uv tool from a repo at a tag. Check each command runs, `rg --version` shows the pin, and `gh` runs through nix-ld if it's dynamic.
2. Redeploy with no changes: no API calls change anything, and the run reports no changes.
3. Bump ripgrep's pin and redeploy: the old release folder is gone, and `rg` points at the new one.
4. Run with `-e workstation_upgrade=true`: fzf moves to the latest, ripgrep doesn't.
5. Put a real file at `~/.local/bin/fzf` before a deploy: the deploy stops and names it.
6. Remove fzf from the list: its folder and symlink are gone.
7. Add a source checkout of a scripts-only repo at a tag, and one at a branch with `run: [make]` (with `gnumake` in `packages`). Check both commands run. Redeploy: nothing changes. Upgrade: only the branch one is fetched again. Make `run:` fail: the deploy stops and the previous install still works.
8. On `ws` on home, against home's Gitea (`https://gitea.home.arpa:3000/`): a repo there with a release that has a Linux binary asset, installed with `gitea:`; the same repo as a source checkout at a full commit hash; and a uv tool with `repo:` and `server:`. Check each command runs, and that no certificate setting was needed by hand. Then make the repo private, add `WORKSTATION_GITEA_TOKEN`, and redeploy.
9. From the throwaway workstation on the isolated network (upstream `home`, PKI `home.openbao`): a `gitea:` tool and a uv tool with `server: home.gitea`. Validation first warns about the missing `reach:`. Add `{host: home.gitea, port: 3000}`, redeploy the router and the workstation, and check both commands run. Then remove the entry, redeploy the router, and check the next workstation deploy stops in `prepare.yml` and names the entry.
10. In the web UI, add a GitHub release tool and a uv tool with `repo:` to the workstation's draft. Review it, save it, deploy the workstation from the UI, and check both commands run. Add a tool with a bad `ref`: the form flags it, and the save goes through with a warning. On the isolated network's workstation, pick `home.gitea` as a server, see the reach warning, and use **Add reach**.
11. Add a private repo with a token, and check the token isn't in the env file or the deploy output.

Never use agent-developer for these. Copies of the test network in `networks/` break an example test, so run the suite and commit only after it's cleaned up.

## 6. Risks

- **Release assets are code from the repo's owner,** run as the user, like curl scripts. The digest check catches a broken download, not a bad release. List only repos you trust, and pin versions where it matters.
- **Asset names aren't standard.** The automatic choice will miss some repos. Then `asset:` is needed, and the error lists the names to choose from.
- **GitHub's API is needed when a github tool changes** (installed, re-pinned, upgraded or reinstalled), to read the release. If GitHub is down then, the deploy fails after the switch, as with npm or PyPI. Tools with nothing to do make no calls (phase 3).
- **Rate limits:** 60 calls an hour, shared by every VM behind the same router. Deploying many workstations at once can hit it. The token raises it to 5,000.
- **Source installs build on the VM.** A Python package with C extensions, or an npm package with native modules, needs compilers that workstations don't have. Those fail with the build tool's error. Install such tools from a release instead, or add the compiler to `packages`.
- **`run:` runs the repo's own code,** like a curl script, and can write anywhere in the user's home. Removal only covers the checkout and the symlinks.
- **Gitea releases are never checked against a digest,** since its API has none. A Gitea on the network is under your control, which makes up for some of that.
- **Home's Gitea is a core host** (`home.gitea`, VM 102). Phase 5's Gitea steps only read from it and add repos there, and never redeploy it.
- **An upstream `reach:` opens a port on home's Gitea** for that one workstation, whatever it then does on that port. Git over HTTPS is the whole web interface, and pushing with a token works too. That's the same as from a home host, and the token decides what it can do.
- **Branches move.** An unpinned `ref` installs whatever the branch has at the time, so two workstations can differ.
- **The GitHub API's `digest` field is fairly new.** Releases from before it have no digest (decision 5).
