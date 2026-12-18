# Plan: installing workstation tools from GitHub

A workstation's `settings.tools` installs from npm, PyPI (with uv), or an install script fetched with curl ([WORKSTATION-TOOLS.md](completed/WORKSTATION-TOOLS.md)). A tool that's only on GitHub can be installed only if its repo has an install script. The curl kind can already run one, pinned by putting a tag in the URL (`https://raw.githubusercontent.com/<owner>/<repo>/<tag>/install.sh`). The name checks reject `github:owner/repo` and `git+https://…`, so the deploy stops before anything changes.

This plan adds three ways to install from GitHub:

- **A `github:` tool kind** that downloads a prebuilt binary from a repo's **releases**, unpacks it in the user's home and puts its commands on `PATH`. This covers most Go and Rust CLIs, and anything else that ships Linux binaries.
- **A source checkout on the `github:` kind** (`source: true`), which clones the repo at a ref, optionally runs a build or install command from the repo, and links commands from the checkout into `PATH`. This is for repos that ship neither releases nor a package, such as collections of shell scripts, or tools built with `make`.
- **A `repo:` setting on `uv` and `npm` tools**, which installs a Python or Node package from the repo's **source**, at a tag, branch or commit. This is for packages that aren't on PyPI or npm, or a fork, or an unreleased fix.

All three install as the user, need no `sudo`, and go through the same install record, upgrade and removal logic as the existing kinds.

The same three work against a **Gitea** host in the network files, such as home's (`git.home.arpa`, 192.168.1.4), through a `gitea:` kind and a `server:` key (section 2, "Gitea servers").

The web UI's host panel gets a form for a workstation's `tools`, covering the existing kinds and the new ones. Today the panel only says to set `tools` in the YAML tab, and mistakes in it show up only when a deploy stops.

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

    # Python and Node packages from source
    - uv: mytool                        # the package's own name, as uv tool list shows it
      repo: owner/mytool
      ref: v0.3.0                       # a tag, branch or commit; default: the default branch
    - npm: "@scope/thing"
      repo: owner/thing
      ref: 9f1c2e7
```

After a deploy, `rg`, `fzf`, `tool`, `shell-tool`, `other`, `built-tool`, `mytool` and `thing` are on the user's `PATH`, as with the existing kinds.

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

When it's set, the deploy sends it as `Authorization: Bearer` on the API calls and asset downloads (`no_log`), and gives it to git through a credential helper for source installs. That also allows private repos (decision 2). It isn't written to the user's env file. `WORKSTATION_GITEA_TOKEN` works the same way for Gitea servers.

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
- `gitea` follows the `github` rules. `server` is a host name on the same network that is a `gitea` host, or left out when the network has exactly one. It goes only on gitea tools and on uv and npm tools with `repo`. These need the network files, so they're checked by the network checker; `workstation_tools_errors` only checks the name's form.

### Gitea servers (`gitea:` and `server:`)

Gitea's API has GitHub's release endpoints under `/api/v1` (`/repos/<owner>/<repo>/releases/latest` and `/releases/tags/<tag>`), with assets that have a `name` and a `browser_download_url`. Its repos clone over HTTPS like GitHub's. So everything above works against a Gitea host once the address isn't fixed to `github.com`.

**Naming the server (decision 13).** A `gitea:` tool takes the same keys as a `github:` tool (release or `source: true`), plus `server:`. `repo:` on uv and npm tools also takes `server:`, and without it means GitHub. `server` names a `gitea` host **on the workstation's own network**, the same way a `gitea_runner`'s `settings.gitea` does. Left out, it's the network's only gitea host, and with none or several that's an error. Naming the host instead of a URL lets the checker say it exists, and the deploy works out its address from the network files.

**The address.** The `gitea_url` logic in [roles/gitea/defaults/main.yml](../../roles/gitea/defaults/main.yml) moves into a filter, `gitea_base_url(nixlab, host_id)`, used by the gitea role and by the workstation:
- a proxy route: `https://<route fqdn>/`;
- serving HTTPS itself (`pki.gitea_serves_https`, a home network with OpenBao certificates, as home's Gitea is): `https://<public_host or its DNS name>/`, here `https://git.home.arpa/`;
- otherwise Gitea is plain HTTP, and its tools are an error (decision 14).

**Trusting its certificate.** Home's Gitea has a certificate from the home OpenBao root, and a workstation on home already trusts that root (`pki-trust.nix`), so git accepts it. The deploy's own calls (`uri`, `get_url`) are given `ca_path: /etc/ssl/certs/ca-certificates.crt`, the system's bundle with the root in it. uv and npm don't read the system's certificates by default. For installs from a Gitea, the deploy sets `UV_NATIVE_TLS=1` and `NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt` on those commands only. A workstation whose network doesn't trust the root fails with a certificate error. The checker warns about that ahead of time when the server serves HTTPS with the OpenBao root and the workstation's network doesn't use that PKI.

**What's different from GitHub:**
- **No digest.** Gitea's release API doesn't give a sha256 for each asset, so Gitea downloads always take decision 5's "not checked" path. Phase 2 confirms this against the Gitea version in use.
- **The commands.** uv: `git+https://<server>/<owner>/<repo>[@<ref>]`. npm: `git+https://<server>/<owner>/<repo>.git[#<ref>]`, since the `github:` shorthand is GitHub only. Source checkouts fetch from `https://<server>/<owner>/<repo>`.
- **Fetching by commit hash** depends on the server's git settings. Phase 5 checks it on home's Gitea. If it's refused, the deploy fetches the whole default branch and checks out the commit.
- **Token:** `WORKSTATION_GITEA_TOKEN` in the host's secrets file, sent as `Authorization: token …` to that server only, and given to git for it through the same credential helper. No rate limit applies.
- **The install record and folders** use the server's host ID, so `~/.local/share/nixlab/gitea/<host id>/<owner>/<repo>/…`, and the same repo name on GitHub and a Gitea doesn't clash.

**Another network's Gitea.** From an isolated network, home's Gitea is behind the router's block on private networks. Allowing `server: home.<name>` needs [UPSTREAM-REACH.md](completed/UPSTREAM-REACH.md) first: then `server` can name an upstream gitea host that the workstation has a `reach:` entry for. That isn't in this plan. Until then, workstations on `agent-developer` and `workstation-lab` use their own network's gitea.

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
      "gitea":  {"label": "Gitea",  "properties": {"gitea": {...}, "server": {"x-host-ref": "gitea", ...}, "source": {...}, ...}}
    }
  }
}
```

- Each key has a `description` written for the form (what it means, an example, and the default), shown in its tip as for other settings.
- Inside a GitHub tool, `x-visible-if` shows `version` and `asset` when `source` is off, and `ref` and `run` when it's on. Today `x-visible-if` only reads a host's top-level settings, so it learns to read the item it's in.
- `schema_problems` ignores `x-` keys, so the checker doesn't change. `tests/test_schema.py` checks that `x-kinds` keys are the kinds in `plugins/filter/workstation.py` (`KINDS` and `TOOL_KEYS`), so the form and the deploy can't drift apart. The "Form hints" table in [networks/README.md](../../networks/README.md) gets the new row.

**The list.** A new `KindList` in `forms.tsx`, used when `items` has `x-kinds`, works like `ObjectList`, with reordering and Remove:

- **Adding a tool:** a row at the bottom with a kind select (npm · uv · curl · GitHub release · GitHub source · Gitea release · Gitea source) and the name field for that kind (package, URL or `owner/repo`). **Add** appends `{<kind>: <name>}`, plus `source: true` for a GitHub source checkout. Nothing is appended until the name is filled in, like the environment's add row. An empty entry would only add a problem to the draft.
- **Each tool** is a card headed by its kind tag and name, for example `GitHub · BurntSushi/ripgrep @14.1.1 → rg`. The card body has the fields for its kind, built by `Setting` as usual. A tool's kind can't be changed in place: remove it and add it again, since the keys differ.
- **`server`** uses the existing host picker (`x-host-ref: gitea`), listing the network's gitea hosts, with "default (<name>)" when there's one. On uv and npm tools it's shown only once `repo` is set.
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
| 13 | Gitea servers | A `gitea:` kind with `server:` naming a gitea host on the same network (default: the only one), and `server:` on uv/npm `repo:` | `server: https://…`, any URL. Works for Gitea outside the network files, but nothing can check it, and the address can't follow the host's settings. |
| 14 | A Gitea that serves plain HTTP | Not allowed: an error naming the host's `https` setting | Allowed. Downloads and the token would then cross the network in clear. |

## 4. Changes

| Where | Change |
|---|---|
| [plugins/filter/workstation.py](../../plugins/filter/workstation.py) | `KINDS` gets `github`, and `TOOL_KEYS` gets `github: {github, version, asset, bin}`, plus `repo` and `ref` on npm and uv. New patterns and checks (section 2). `_normalize`, `_key`, `_argv` and `workstation_tool_actions` handle the github kind and `repo`/`ref`. New filters: `workstation_github_asset(release, tool, arch)`, `workstation_github_installed(results)` (the `installed` files) and `workstation_github_version_matches(tag, version)`. `workstation_pin_errors` and `workstation_tool_versions` cover github tools. |
| [plugins/filter/pki.py](../../plugins/filter/pki.py) or a new gitea filter, [roles/gitea/defaults/main.yml](../../roles/gitea/defaults/main.yml) | `gitea_base_url(nixlab, host_id)`, from the role's `gitea_url`, which then uses it. |
| New `roles/workstation/tasks/github.yml`, included from [tools.yml](../../roles/workstation/tasks/tools.yml) for actions on github tools | Per tool, as the user: read the release, choose the asset, download with its digest, unpack to a fresh folder, find each `bin`, check `~/.local/bin`, make the symlinks, write `installed`, and remove the folder it replaces. Uninstall removes the folder and its symlinks. |
| New `roles/workstation/tasks/github-source.yml`, included from `github.yml` for source checkouts | Clone at the ref into a fresh folder, skip if the commit is installed, run `run:`, check each `bin`, then the same linking, `installed` file and cleanup as release binaries. |
| [tools.yml](../../roles/workstation/tasks/tools.yml) | The existing install loop skips github actions, which go to `github.yml`. `~/.local/share/nixlab/github` is created with the other folders. For source installs with a token: a git credential helper for `github.com` that reads the token from the task's environment, never from a file. |
| [tools-installed.yml](../../roles/workstation/tasks/tools-installed.yml) | Reads every `~/.local/share/nixlab/github/*/*/installed` into `workstation_installed.github`. |
| [prepare.yml](../../roles/workstation/tasks/prepare.yml) | Reads `WORKSTATION_GITHUB_TOKEN` from the secrets file (`no_log`), and keeps it out of `workstation_secret_env`, so it isn't written to the env file. |
| [defaults/main.yml](../../roles/workstation/defaults/main.yml) | `workstation_github_dir`, and `workstation_github_api: https://api.github.com`. |
| [plugins/filter/network_diagram.py](../../plugins/filter/network_diagram.py) | `_tool` shows `owner/repo@version (github)`, and `name (uv, owner/repo@ref)`. Today it treats any tool that isn't curl or npm as uv. |
| [networks/schema/workstation.json](../../networks/schema/workstation.json) | The `tools` description mentions `github` and `repo`. `x-kinds` on `tools.items`, with each kind's keys and their descriptions for the form. |
| [plugins/filter/network_config.py](../../plugins/filter/network_config.py) | Runs `workstation_tools_errors` for workstation hosts as warnings. `tools` goes in `SETTINGS_CHECKED_ELSEWHERE`. Checks `server` against the network's gitea hosts, that the server serves HTTPS, and that the workstation trusts its certificate. |
| [ui/web/src/forms.tsx](../../ui/web/src/forms.tsx), [ui/web/src/api.ts](../../ui/web/src/api.ts) | `x-kinds` in `SchemaProp`. `supported()` accepts it. New `KindList`, with its add row, cards, the `run` line and the "runs code" note. `x-visible-if` reads the enclosing item inside a list. Styles in [styles.css](../../ui/web/src/styles.css) reuse `subcard`, the chips and the kind tag. |
| [networks/README.md](../../networks/README.md), [ui/README.md](../../ui/README.md) | The `x-kinds` row in "Form hints", and the tools form. |
| [tests/test_schema.py](../../tests/test_schema.py), [tests/test_network_config.py](../../tests/test_network_config.py) | `x-kinds` matches `KINDS` and `TOOL_KEYS`. A workstation with a bad tool gets a warning at `settings.tools[i].<key>`, not an error. |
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

### Phase 3b: Source checkouts

- `source`, `ref`, `run` and path `bin` in the checks and the install record, `github-source.yml`, and upgrades for unfixed refs.
- Tests: `run` as a string, `run: [../x]`, `run: [/bin/sh]`, `bin: [../x]`, `bin: [/etc/passwd]`, two `bin` paths with the same base name, `ref` without `source`, `version` or `asset` with `source`, and actions for a tag, a branch, and a changed `run`.

### Phase 3c: Gitea servers

- The `gitea` kind and `server` in the checks, the record and the folders. `gitea_base_url`, used by the gitea role too, with its own tests on the existing networks' URLs unchanged. `ca_path`, `UV_NATIVE_TLS` and `NODE_EXTRA_CA_CERTS` for Gitea installs. `WORKSTATION_GITEA_TOKEN`.
- Tests: `server` naming no host, a non-gitea host, or a host on another network; no `server` with two gitea hosts; a plain-HTTP Gitea; the commands for uv and npm with `server`; asset choice from saved Gitea release JSON.

### Phase 4: Token, diagram and docs

- `WORKSTATION_GITHUB_TOKEN`, the diagram (`owner/repo@ref (github source)` for checkouts, `owner/repo@version (gitea <server>)` for Gitea), the schema description, README and `env.example`.

### Phase 4b: Web UI tools form

- `x-kinds` in the schema and its test, the checker's warnings, and the reworded messages.
- `KindList` and the in-item `x-visible-if`, following the `ui-frontend` skill. Built and checked in Docker as for other UI changes. With the headless harness: add one tool of each kind, edit, reorder, remove, see a bad `ref` flagged at its field, and see a hand-written entry with two kinds shown read-only.

### Phase 5: Live check

On a throwaway workstation on an isolated network:

1. Deploy with `BurntSushi/ripgrep` pinned one release behind the latest, `junegunn/fzf` unpinned, `cli/cli` with `bin: [gh]` (its binary sits under `bin/` in the archive), and a uv tool from a repo at a tag. Check each command runs, `rg --version` shows the pin, and `gh` runs through nix-ld if it's dynamic.
2. Redeploy with no changes: no API calls change anything, and the run reports no changes.
3. Bump ripgrep's pin and redeploy: the old release folder is gone, and `rg` points at the new one.
4. Run with `-e workstation_upgrade=true`: fzf moves to the latest, ripgrep doesn't.
5. Put a real file at `~/.local/bin/fzf` before a deploy: the deploy stops and names it.
6. Remove fzf from the list: its folder and symlink are gone.
7. Add a source checkout of a scripts-only repo at a tag, and one at a branch with `run: [make]` (with `gnumake` in `packages`). Check both commands run. Redeploy: nothing changes. Upgrade: only the branch one is fetched again. Make `run:` fail: the deploy stops and the previous install still works.
8. On `ws` on home, against home's Gitea (`https://git.home.arpa/`): a repo there with a release that has a Linux binary asset, installed with `gitea:`; the same repo as a source checkout at a full commit hash; and a uv tool with `repo:` and `server:`. Check each command runs, and that no certificate setting was needed by hand. Then make the repo private, add `WORKSTATION_GITEA_TOKEN`, and redeploy.
9. In the web UI, add a GitHub release tool and a uv tool with `repo:` to the workstation's draft. Review it, save it, deploy the workstation from the UI, and check both commands run. Add a tool with a bad `ref`: the form flags it, and the save goes through with a warning.
10. Add a private repo with a token, and check the token isn't in the env file or the deploy output.

## 6. Risks

- **Release assets are code from the repo's owner,** run as the user, like curl scripts. The digest check catches a broken download, not a bad release. List only repos you trust, and pin versions where it matters.
- **Asset names aren't standard.** The automatic choice will miss some repos. Then `asset:` is needed, and the error lists the names to choose from.
- **GitHub's API is needed at every deploy** for each github tool, even with nothing to change, to read the release. If GitHub is down, the deploy fails after the switch, as with npm or PyPI. Could be skipped for pinned tools that are already installed. That's a cheap improvement to add in phase 3 if it fits.
- **Rate limits:** 60 calls an hour, shared by every VM behind the same router. Deploying many workstations at once can hit it. The token raises it to 5,000.
- **Source installs build on the VM.** A Python package with C extensions, or an npm package with native modules, needs compilers that workstations don't have. Those fail with the build tool's error. Install such tools from a release instead, or add the compiler to `packages`.
- **`run:` runs the repo's own code,** like a curl script, and can write anywhere in the user's home. Removal only covers the checkout and the symlinks.
- **Gitea releases are never checked against a digest,** since its API has none. A Gitea on the network is under your control, which makes up for some of that.
- **Home's Gitea is set up in the UI's copy of the network files.** The plan's examples assume it's `home`'s only gitea host. Check its name and `https` setting before phase 3c.
- **Branches move.** An unpinned `ref` installs whatever the branch has at the time, so two workstations can differ.
- **The GitHub API's `digest` field is fairly new.** Releases from before it have no digest (decision 5).
