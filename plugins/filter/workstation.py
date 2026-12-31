"""Checks and decisions for a workstation's user tools and environment
variables (settings.tools and settings.environment). See
roles/workstation/README.md and docs/plans/completed/WORKSTATION-TOOLS.md.

Used from roles/workstation:

    {{ workstation_tools | workstation_tools_errors }}
    {{ workstation_tools | workstation_tool_actions(record, installed, upgrade, home) }}

Tools are installed in the user's home, as the user, after the NixOS
switch: npm packages under ~/.npm-global, uv tools under ~/.local, and
install scripts fetched with curl wherever they put themselves. An npm or
uv tool with repo: is installed from a GitHub repository's source instead
of the registry, at ref: (docs/plans/GITHUB-TOOLS.md, "Source installs").
A github tool is a prebuilt binary from a repository's releases, unpacked
under ~/.local/share/nixlab/github and linked into ~/.local/bin
(docs/plans/GITHUB-TOOLS.md, "Release binaries").
"""

import base64
import fnmatch
import hashlib
import importlib.util
import json
import pathlib
import re
import shlex

KINDS = ("npm", "uv", "curl", "github", "gitea")
# Kinds installed from a repo's releases or a checkout of it: GitHub, or a
# gitea host in the network files (docs/plans/GITHUB-TOOLS.md, "Gitea servers").
REPO_KINDS = ("github", "gitea")
TOOL_KEYS = {
    "npm": {"npm", "version", "repo", "ref", "server"},
    "uv": {"uv", "version", "with", "python", "repo", "ref", "server"},
    "curl": {"curl", "creates"},
    "github": {"github", "version", "asset", "bin", "source", "ref", "run"},
    "gitea": {"gitea", "server", "version", "asset", "bin", "source", "ref", "run"},
}

NPM_NAME_RE = re.compile(r"^(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")
# A PyPI name with optional extras, such as llm or httpie[socks].
PYPI_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
PYPI_EXTRAS = r"(?:\[[A-Za-z0-9._-]+(?:,[A-Za-z0-9._-]+)*\])?"
UV_NAME_RE = re.compile(rf"^{PYPI_NAME}{PYPI_EXTRAS}$")
# A PEP 508 requirement without markers or URLs: name, extras, specifiers.
SPECIFIER = r"(?:==|!=|>=|<=|~=|>|<)[A-Za-z0-9.*+!_-]+"
UV_WITH_RE = re.compile(rf"^{PYPI_NAME}{PYPI_EXTRAS}(?:{SPECIFIER}(?:,{SPECIFIER})*)?$")
# One exact version: semver for npm, PEP 440 (without epochs or local
# versions) for PyPI.
NPM_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
UV_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?$")
PYTHON_RE = re.compile(r"^3\.\d+(?:\.\d+)?$")
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?(?:/[A-Za-z0-9._~%!$&()*+,;=:@/?-]*)?$")
CREATES_RE = re.compile(r"^~/[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*$")
# A GitHub repository, owner/repo: GitHub's own rules for the owner, and
# the name's characters.
REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
# A tag, branch or commit: no /, spaces, or leading - (so it can't read as
# an option to git). Commands are argv lists, never a shell.
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
# Refs that don't move: a full commit hash, or one that looks like a
# release (v1.2.3, 0.3.0, 2.0.0-rc1). Anything else is taken as a branch,
# which -e workstation_upgrade=true fetches again.
FULL_HASH_RE = re.compile(r"^[0-9a-f]{40}$")
FIXED_REF_RE = re.compile(r"^(?:[0-9a-f]{40}|v?\d+(?:\.\d+)+(?:[-+][0-9A-Za-z.-]+)?)$")
GITHUB = "https://github.com"
GITHUB_API = "https://api.github.com"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
# Gitea's names: owner and repo of letters, digits and . _ -.
GITEA_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}/[A-Za-z0-9._-]{1,100}$")
# A gitea host: its name on the workstation's network, or <network>.<name>.
SERVER_RE = re.compile(r"^(?:[a-z0-9][a-z0-9-]*\.)?[a-z0-9][a-z0-9-]*$")
# The system's bundle, with the OpenBao root and any proxy CA the
# workstation trusts: given to the deploy's calls, uv, npm and git for a Gitea.
SYSTEM_CA = "/etc/ssl/certs/ca-certificates.crt"
GITEA_TOKEN = "WORKSTATION_GITEA_TOKEN"
# A command put on PATH, and a glob for a release asset's name.
COMMAND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
ASSET_GLOB_RE = re.compile(r"^[A-Za-z0-9._*?+-]+$")
# A path inside a source checkout: relative, plain segments, no . or ..
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._+-]+$")
# A github tool's keys, by whether it's a release (default) or a source
# checkout (source: true).
GITHUB_RELEASE_KEYS = {"github", "version", "asset", "bin"}
GITHUB_SOURCE_KEYS = {"github", "source", "ref", "run", "bin"}
# Names a release asset can give each architecture (ansible_architecture).
ARCH_NAMES = {"x86_64": ("x86_64", "amd64", "x64"), "aarch64": ("aarch64", "arm64")}
ARCHIVES = (".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".zip")
# Endings of assets that aren't a program to run: checksums, signatures,
# SBOMs, packages for other installers, and compressed single files,
# which unarchive can't unpack.
NOT_PROGRAMS = {"deb", "rpm", "apk", "appimage", "snap", "flatpak", "msi", "exe", "dmg", "pkg", "jar", "whl",
                "sha256", "sha512", "sha1", "md5", "sum", "sha256sum", "sig", "asc", "pem", "crt", "cert",
                "sbom", "spdx", "json", "jsonl", "intoto", "txt", "yaml", "yml", "gz", "xz", "bz2", "zst", "7z"}

ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Names the deploy sets itself, or that would break logins or Nix.
RESERVED_ENV = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "NPM_CONFIG_PREFIX"}
RESERVED_ENV_PREFIXES = ("LD_", "NIX_")
SECRET_ENV_PREFIX = "WORKSTATION_ENV_"

# Where things go in the user's home.
NPM_PREFIX = ".npm-global"
ENV_FILE = ".config/nixlab/env"
SCRIPT_DIR = ".cache/nixlab"
GITHUB_DIR = ".local/share/nixlab/github"
GITEA_DIR = ".local/share/nixlab/gitea"
# Written first in the env file, as they are (values already in shell
# form). Later lines, from the host's settings, can override the ones that
# aren't reserved.
ENV_DEFAULTS = [
    ("PATH", '"$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"'),
    ("NPM_CONFIG_PREFIX", '"$HOME/.npm-global"'),
    # uv's own Pythons, not the system one: a tool's environment then keeps
    # working after a NixOS upgrade replaces the system Python's store path.
    # They run through nix-ld.
    ("UV_PYTHON_PREFERENCE", "only-managed"),
]


def pypi_normalize(name):
    """A PyPI name as uv and pip compare it (PEP 503), without extras."""
    return re.sub(r"[-_.]+", "-", name.split("[", 1)[0]).lower()


def _version_text(value):
    return value if isinstance(value, str) else None


# Checks

def _place(message, label, base, kind):
    """A tool's message about one of its keys, written from that key's
    path so the web UI can put it at the field: "settings.tools[2].ref
    must be ..." rather than "settings.tools[2] (uv: x): ref must be ...".
    Others stay about the whole entry."""
    if not message.startswith(label + ": "):
        return message
    text = message[len(label) + 2:]
    word, _, rest = text.partition(" ")
    if word in TOOL_KEYS[kind] and rest:
        return f"{base}.{word} {rest}"
    return message


def workstation_tools_errors(tools, where="settings.tools"):
    """Problems with settings.tools, as messages. Empty when valid. A
    problem with one key starts with its path (settings.tools[2].ref);
    one with the whole entry starts with settings.tools[2] (kind: name)."""
    if not isinstance(tools, list):
        return [f"{where} must be a list."]
    errors = []
    seen = {}
    commands = {}  # a command on PATH -> the tool that puts it there
    for index, tool in enumerate(tools):
        at = f"{where}[{index}]"
        if not isinstance(tool, dict):
            errors.append(f"{at} must be a mapping such as {{uv: ruff}}, not {tool!r}.")
            continue
        kinds = [k for k in KINDS if k in tool]
        if len(kinds) != 1:
            errors.append(f"{at} must have exactly one of npm:, uv:, curl:, github: or gitea:.")
            continue
        kind = kinds[0]
        name = tool[kind]
        base, at = at, f"{at} ({kind}: {name})"
        first = len(errors)
        for key in sorted(set(tool) - TOOL_KEYS[kind]):
            errors.append(f"{at}: unknown setting {key}. A {kind} tool takes "
                          f"{', '.join(sorted(TOOL_KEYS[kind] - {kind}))}.")
        if not isinstance(name, str):
            errors.append(_place(f"{at}: {kind} must be a string.", at, base, kind))
            continue

        if kind == "npm":
            if not NPM_NAME_RE.match(name):
                errors.append(f"{at}: npm must be an npm package name like typescript or @scope/name. "
                              "Put a version under version:, not in the name.")
            key = ("npm", name)
        elif kind == "uv":
            if not UV_NAME_RE.match(name):
                errors.append(f"{at}: uv must be a PyPI package name like ruff or httpie[socks]. "
                              "Put a version under version:, not in the name.")
            key = ("uv", pypi_normalize(name))
        elif kind == "github":
            if not REPO_RE.match(name) or name.split("/")[1] in (".", ".."):
                errors.append(f"{at}: github must be a repository as owner/repo, such as BurntSushi/ripgrep.")
            key = ("github", name.lower())
        elif kind == "gitea":
            if not GITEA_REPO_RE.match(name) or any(p in (".", "..") for p in name.split("/")):
                errors.append(f"{at}: gitea must be a repository as owner/repo, such as me/mytool.")
            key = ("gitea", str(tool.get("server", "")), name.lower())
        else:
            if not URL_RE.match(name):
                errors.append(f"{at}: curl must be an https:// URL of an install script.")
            creates = tool.get("creates")
            if not isinstance(creates, str) or not CREATES_RE.match(creates) or "/../" in creates + "/":
                errors.append(f"{at}: creates must be a path in the user's home starting with ~/, "
                              "such as ~/.local/bin/tool. The deploy runs the script only when it's missing.")
            key = ("curl", name)

        if kind in ("npm", "uv"):
            errors.extend(_source_errors(tool, at))

        if "server" in tool:
            server = tool["server"]
            if not isinstance(server, str) or not SERVER_RE.match(server):
                errors.append(f"{at}: server must name a gitea host, such as gitea, or one on the upstream "
                              f"network as <network>.<host>, such as home.gitea, not {server!r}.")
            if kind in ("npm", "uv") and "repo" not in tool:
                errors.append(f"{at}: server goes with repo:, the repository on that Gitea to install from.")
        if kind in REPO_KINDS:
            errors.extend(_github_errors(tool, at, commands))
        elif "version" in tool:
            version = _version_text(tool["version"])
            pattern = NPM_VERSION_RE if kind == "npm" else UV_VERSION_RE
            example = "5.6.3" if kind == "npm" else "0.8.4"
            if version is None:
                errors.append(f"{at}: version must be quoted text such as \"{example}\", "
                              f"not {tool['version']!r}. YAML reads 0.10 as the number 0.1.")
            elif not pattern.match(version):
                errors.append(f"{at}: version must be one exact version such as {example}, "
                              f"not '{version}'. Ranges aren't allowed, so the pin can be checked.")

        if kind == "uv":
            extra = tool.get("with", [])
            if not isinstance(extra, list) or not all(isinstance(w, str) for w in extra):
                errors.append(f"{at}: with must be a list of PyPI requirements.")
            else:
                for w in extra:
                    if not UV_WITH_RE.match(w):
                        errors.append(f"{at}: with entry '{w}' must be a PyPI requirement such as "
                                      "llm-anthropic or llm-anthropic==0.12, with no spaces.")
            if "python" in tool:
                python = tool["python"]
                if not isinstance(python, str) or not PYTHON_RE.match(python):
                    errors.append(f"{at}: python must be quoted text such as \"3.12\", not {python!r}.")

        if key in seen:
            errors.append(f"{at}: listed twice, also as {seen[key]}.")
        else:
            seen[key] = at
        errors[first:] = [_place(m, at, base, kind) for m in errors[first:]]
    return errors


def _source_errors(tool, at):
    """Problems with repo: and ref: on an npm or uv tool."""
    errors = []
    if "repo" not in tool:
        if "ref" in tool:
            errors.append(f"{at}: ref goes with repo:, the GitHub repository to install from. "
                          "Without repo:, set version: instead.")
        return errors
    repo = tool["repo"]
    pattern = GITEA_REPO_RE if "server" in tool else REPO_RE
    if not isinstance(repo, str) or not pattern.match(repo) or any(p in (".", "..") for p in repo.split("/")):
        errors.append(f"{at}: repo must be a {'Gitea' if 'server' in tool else 'GitHub'} repository as "
                      f"owner/repo, such as astral-sh/ruff, not {repo!r}.")
    elif repo.endswith(".git"):
        errors.append(f"{at}: repo is owner/repo, without .git: {repo[:-4]}.")
    if "version" in tool:
        errors.append(f"{at}: version doesn't go with repo:. The version is what ref: points at: "
                      "set ref: to a tag, such as v1.2.3.")
    if "ref" in tool:
        ref = tool["ref"]
        if not isinstance(ref, str):
            errors.append(f"{at}: ref must be quoted text, a tag, branch or commit, not {ref!r}.")
        elif not REF_RE.match(ref) or ".." in ref or ref.endswith((".", ".lock")):
            errors.append(f"{at}: ref must be a tag, branch or commit such as v1.2.3, main or 9f1c2e7, "
                          f"not '{ref}'. Letters, digits and . _ + -, not starting with - or ., "
                          "and no / (branches like feature/x can't be used).")
    return errors


def _github_bin(tool):
    """A github or gitea tool's bin: the commands of a release (default:
    the repo's name), or the paths in a source checkout (required)."""
    if tool.get("source") is True:
        return list(tool.get("bin") or [])
    name = tool.get("github", tool.get("gitea"))
    return list(tool.get("bin") or [str(name).rsplit("/", 1)[-1]])


def _commands(entry):
    """The commands a github tool puts on PATH: each bin's base name."""
    return [b.rsplit("/", 1)[-1] for b in entry["bin"]]


def _path_problem(path):
    """Why path isn't a relative path inside a checkout, or None."""
    if not isinstance(path, str) or not path or path.startswith("/"):
        return "must be a path inside the checkout, relative to its top, such as bin/tool"
    segments = path.split("/")
    if any(seg in ("", ".", "..") or not PATH_SEGMENT_RE.match(seg) for seg in segments):
        return "must be a plain path inside the checkout: letters, digits and . _ + - in each part, no . or .. parts"
    return None


def _github_source_errors(tool, at):
    """Problems with a source checkout's keys, ref and run."""
    errors = []
    for key in sorted(set(tool) & (GITHUB_RELEASE_KEYS - GITHUB_SOURCE_KEYS)):
        errors.append(f"{at}: {key} is for release binaries, not a source checkout (source: true). "
                      "Use ref: for the tag, branch or commit to check out.")
    if not tool.get("bin"):
        errors.append(f"{at}: bin is needed for a source checkout: the paths of its commands in the "
                      "checkout, such as [bin/tool].")
    if "ref" in tool:
        ref = tool["ref"]
        if not isinstance(ref, str):
            errors.append(f"{at}: ref must be quoted text, a tag, branch or full commit hash, not {ref!r}.")
        elif not REF_RE.match(ref) or ".." in ref or ref.endswith((".", ".lock")):
            errors.append(f"{at}: ref must be a tag, branch or full commit hash such as v1.2.3 or main, "
                          f"not '{ref}'. Letters, digits and . _ + -, not starting with - or ., and no /.")
    if "run" in tool:
        run = tool["run"]
        if not isinstance(run, list) or not run or not all(isinstance(a, str) for a in run):
            errors.append(f"{at}: run must be a list, the command and its arguments, such as [make, build]. "
                          "It's never passed to a shell, so it can't be one string.")
        else:
            first = run[0]
            if first.startswith("./"):
                problem = _path_problem(first[2:])
                if problem:
                    errors.append(f"{at}: run starts with {first}, which {problem}.")
            elif not COMMAND_RE.match(first):
                errors.append(f"{at}: run must start with a command on the user's PATH, such as make, or a "
                              f"path in the checkout starting with ./, not '{first}'.")
            for arg in run[1:]:
                if "\0" in arg or "\n" in arg or "\r" in arg:
                    errors.append(f"{at}: run can't have NUL or line breaks in its arguments.")
                    break
    return errors


def _github_errors(tool, at, commands):
    """Problems with a github tool's version, asset and bin. commands
    collects every tool's commands, so two can't share one."""
    errors = []
    source = tool.get("source", False)
    if not isinstance(source, bool):
        errors.append(f"{at}: source must be true or false, not {source!r}.")
        return errors
    if source:
        errors.extend(_github_source_errors(tool, at))
    for key in sorted(set(tool) & {"ref", "run"} if not source else ()):
        errors.append(f"{at}: {key} goes with source: true, a checkout of the repo. "
                      "A release takes version:.")
    if "version" in tool and not source:
        version = tool["version"]
        if not isinstance(version, str):
            errors.append(f"{at}: version must be quoted text, a release tag such as \"14.1.1\", "
                          f"not {version!r}. YAML reads 0.10 as the number 0.1.")
        elif not REF_RE.match(version) or ".." in version:
            errors.append(f"{at}: version must be a release tag such as 14.1.1 or v14.1.1, not '{version}'.")
    if "asset" in tool and not source:
        asset = tool["asset"]
        if not isinstance(asset, str) or not ASSET_GLOB_RE.match(asset):
            errors.append(f"{at}: asset must be a pattern for one release asset's name, such as "
                          f"\"*linux_amd64.tar.gz\": letters, digits, . _ + - and the wildcards * and ?.")
    names = tool.get("bin", None)
    if names is not None and (not isinstance(names, list) or not names
                              or not all(isinstance(n, str) for n in names)):
        errors.append(f"{at}: bin must be a list of the "
                      + ("paths of its commands in the checkout, such as [bin/tool]." if source
                         else "commands to put on PATH, such as [rg]."))
        return errors
    if source:
        for path in names or []:
            problem = _path_problem(path)
            if problem:
                errors.append(f"{at}: bin entry '{path}' {problem}.")
                return errors
    for name in ([p.rsplit("/", 1)[-1] for p in names or []] if source else _github_bin(tool)):
        if not COMMAND_RE.match(name):
            errors.append(f"{at}: bin has '{name}', which can't be a command: letters, digits and . _ + -, not starting "
                          "with . or -." + ("" if "bin" in tool else " Set bin: to the commands it has."))
        elif name in commands:
            errors.append(f"{at}: bin puts {name} on PATH, as {commands[name]} does already. "
                          "Two tools can't share a command.")
        else:
            commands[name] = at
    return errors


def workstation_secret_env(values):
    """The WORKSTATION_ENV_* entries of a secrets file, prefix removed."""
    return {k[len(SECRET_ENV_PREFIX):]: v for k, v in (values or {}).items()
            if k.startswith(SECRET_ENV_PREFIX)}


def _env_name_error(name):
    if not ENV_NAME_RE.match(name):
        return "isn't a valid variable name: letters, digits and _, not starting with a digit"
    if name.upper() in RESERVED_ENV or name.upper().startswith(RESERVED_ENV_PREFIXES):
        return ("is set by the deploy or NixOS, so it can't be changed here "
                f"(reserved: {', '.join(sorted(RESERVED_ENV))}, LD_*, NIX_*)")
    return None


def workstation_env_errors(environment, secret_env, secret_names=(), where="settings.environment",
                           secrets_where="the secrets file"):
    """Problems with settings.environment and the secret variables, as
    messages. secret_names is every WORKSTATION_ENV_ name in the secrets
    file, including ones the .env reader skipped as invalid."""
    errors = []
    if not isinstance(environment, dict):
        return [f"{where} must be a mapping of NAME: value."]
    for name, value in environment.items():
        if not isinstance(name, str):
            errors.append(f"{where}: name {name!r} must be text.")
            continue
        problem = _env_name_error(name)
        if problem:
            errors.append(f"{where}: {name} {problem}.")
        if value is None or isinstance(value, (dict, list)):
            errors.append(f"{where}: {name} must have a single value, such as a word or quoted text.")
    for full in secret_names:
        name = full[len(SECRET_ENV_PREFIX):]
        problem = _env_name_error(name)
        if problem:
            errors.append(f"{secrets_where}: {full} sets {name}, which {problem}.")
    for name in secret_env:
        if name in environment:
            errors.append(f"{name} is set both in {where} and as {SECRET_ENV_PREFIX}{name} "
                          f"in {secrets_where}. Keep one.")
    return errors


# The env file

def _env_value(value):
    if isinstance(value, bool):
        value = "true" if value else "false"
    return shlex.quote(str(value))


def workstation_env_file(environment, secret_env):
    """The text of ~/.config/nixlab/env: defaults, then the host's
    environment, then its secret variables. Every value is shell-quoted."""
    lines = [
        "# Written by the deploy (roles/workstation). Changes here are lost on the next deploy:",
        "# set variables in the host's settings.environment, or as WORKSTATION_ENV_<NAME>",
        "# in its secrets file. Every shell loads this file (environment.extraInit).",
    ]
    for name, value in ENV_DEFAULTS:
        lines.append(f"{name}={value}")
    for name, value in environment.items():
        lines.append(f"{name}={_env_value(value)}")
    for name in sorted(secret_env):
        lines.append(f"{name}={_env_value(secret_env[name])}")
    return "\n".join(lines) + "\n"


# Package managers

# nixpkgs packages that provide each kind's package manager. nodejs-slim
# packages are left out: they don't include npm.
PACKAGE_MANAGERS = {
    "npm": (re.compile(r"^nodejs(_\d+)?$"), "nodejs_22", "Node.js, which includes npm,"),
    "uv": (re.compile(r"^(uv|python3\d*Packages\.uv)$"), "uv", "uv"),
}


def workstation_package_manager_errors(tools, packages, where="settings"):
    """npm and uv tools need their package manager in settings.packages.
    The deploy never adds it, so removing a tool never removes the package
    manager, and the user has it for their own use."""
    kinds = {k for t in tools if isinstance(t, dict) for k in PACKAGE_MANAGERS if k in t}
    errors = []
    for kind in sorted(kinds):
        pattern, example, what = PACKAGE_MANAGERS[kind]
        if not any(isinstance(p, str) and pattern.match(p) for p in packages):
            errors.append(f"{where}: {kind} tools need {what} in packages, such as "
                          f"'- {example}'. Add it, or remove the {kind} tools.")
    return errors


# What is installed

def workstation_npm_installed(npm_ls_json):
    """{name: version} from `npm ls -g --depth=0 --json`."""
    try:
        data = json.loads(npm_ls_json or "{}")
    except ValueError:
        return {}
    deps = data.get("dependencies") or {}
    return {name: info.get("version", "") for name, info in deps.items() if isinstance(info, dict)}


def workstation_uv_installed(uv_tool_list):
    """{normalized name: version} from `uv tool list`, whose tool lines
    look like "ruff v0.8.4" (with "- ruff" lines for their commands)."""
    found = {}
    for line in (uv_tool_list or "").splitlines():
        match = re.match(r"^(\S+) v(\S+)", line)
        if match:
            found[pypi_normalize(match.group(1))] = match.group(2)
    return found


def _github_installed_files(results, base, depth=2):
    """{owner/repo (lower case): the parsed installed file} from the
    slurped <base>/<owner>/<repo>/installed files. A file that isn't the
    deploy's JSON counts as not installed."""
    found = {}
    prefix = base.rstrip("/") + "/"
    for result in results or []:
        path = (result or {}).get("source") or ""
        if not path.startswith(prefix) or not path.endswith("/installed"):
            continue
        # <owner>/<repo>/installed (depth 2), or <gitea host>/<owner>/<repo>/installed (3).
        parts = path[len(prefix):].split("/")
        if len(parts) != depth + 1:
            continue
        try:
            data = json.loads(base64.b64decode(result.get("content") or ""))
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("commit" if data.get("source") else "tag"), str):
            found["/".join(parts[:-1]).lower()] = data
    return found


def workstation_github_installed(results, base, depth=2):
    """{owner/repo: release tag, or a checkout's commit} for
    workstation_installed.github, from the slurped installed files under
    base (~/.local/share/nixlab/github)."""
    return {key: data["commit"] if data.get("source") else data["tag"]
            for key, data in _github_installed_files(results, base, depth).items()}


def workstation_github_installed_data(results, base, depth=2):
    """{owner/repo: {tag, folder, asset, bin}}, what each installed file
    says, for upgrades and removal."""
    return _github_installed_files(results, base, depth)


# Gitea servers (docs/plans/GITHUB-TOOLS.md, "Gitea servers")

_NC = []


def _nc():
    """plugins/filter/network_config.py, for service_endpoint and the
    workstation's uses of git."""
    if not _NC:
        path = pathlib.Path(__file__).resolve().parent / "network_config.py"
        spec = importlib.util.spec_from_file_location("nixlab_network_config_for_workstation", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NC.append(module)
    return _NC[0]


def workstation_gitea_servers(inventory, host_id, tools):
    """The Gitea hosts a workstation's tools use: {servers, problems,
    proxy_cas}. servers maps server: as written ('' when left out) to
    {host, base, api}, base being https://<route>/ through the network's
    proxy, or https://<name>:<port>/ when Gitea serves HTTPS itself.
    problems says why one can't be used (no such host, plain HTTP, a
    certificate the workstation won't trust, no reach: entry): the deploy
    stops on them before the switch. proxy_cas lists the proxies whose own
    authority the workstation must trust (a route on a network without a
    PKI), as {network, proxy}."""
    nc = _nc()
    hosts = inventory["hosts"]
    me = hosts[host_id]
    mine = me["network"]
    servers, problems, cas = {}, [], []
    for use in nc._workstation_uses({"settings": {"tools": tools}}):
        ref, at = use["ref"], f"settings.{use['setting']}"
        written = ref if isinstance(ref, str) else ""
        target = (nc.service_default(inventory, host_id, "git") if ref is None
                  else nc.service_target(inventory, host_id, ref) if isinstance(ref, str) else None)
        if target is None or not nc.offering(hosts[target]["type"], "git"):
            problems.append(f"{at}: " + ("there's no single gitea host on this network to install from; name "
                                         "one with server:." if ref is None else f"{ref} isn't a gitea host."))
            continue
        endpoint = nc.service_endpoint(inventory, target, "git", host_id)
        gitea_net = hosts[target]["network"]
        if endpoint["same_network"] and endpoint["routes"]:
            base = f"https://{endpoint['routes'][0]['fqdn']}/"
            if gitea_net["security"]["pki"]["provider"] != "openbao" and gitea_net.get("proxy"):
                cas.append({"network": gitea_net["name"], "proxy": gitea_net["proxy"]})
        elif endpoint["tls"] == "pki":
            base = f"https://{endpoint['name']}:{endpoint['port']}/"
            theirs, ours = gitea_net["security"]["pki"], mine["security"]["pki"]
            if ours["provider"] != "openbao" or ours.get("instance") != theirs.get("instance"):
                problems.append(f"{at}: {target}'s certificate is from {theirs.get('instance')}'s PKI, which "
                                f"network {mine['name']} doesn't use, so this workstation won't trust it.")
                continue
        else:
            problems.append(f"{at}: {target} serves Gitea over plain HTTP, so downloads and any token would "
                            "cross in clear. Give it a proxy: route, or use one that serves HTTPS.")
            continue
        if not endpoint["same_network"] and not any(
                r.get("host") == target and int(r.get("port") or 0) == endpoint["port"] for r in me.get("reach") or []):
            problems.append(f"{at}: {target} is on another network, which the router doesn't let this workstation "
                            f"reach without {{host: {target}, port: {endpoint['port']}}} in its reach:.")
            continue
        servers[written] = {"host": target, "base": base, "api": f"{base}api/v1"}
    unique = []
    for ca in cas:
        if ca not in unique:
            unique.append(ca)
    return {"servers": servers, "problems": problems, "proxy_cas": unique}


def workstation_gitea_tokens(secrets, servers):
    """Tokens for the Gitea servers, from the host's secrets: {tokens:
    {host ID: token}, problems}. WORKSTATION_GITEA_TOKEN_<host ID> is a
    server's own; a plain WORKSTATION_GITEA_TOKEN is allowed when there's
    only one server. Problems name keys, never values."""
    secrets = secrets or {}
    hosts = sorted({s["host"] for s in (servers or {}).values()})
    tokens, problems = {}, []
    for host in hosts:
        value = secrets.get(_gitea_token_name(host))
        if value:
            tokens[host] = value
    if secrets.get(GITEA_TOKEN):
        if len(hosts) > 1:
            problems.append(f"{GITEA_TOKEN} is set, but the tools use {len(hosts)} Gitea servers "
                            f"({', '.join(hosts)}): name each one's token "
                            + ", ".join(_gitea_token_name(h) for h in hosts) + ".")
        elif hosts and hosts[0] not in tokens:
            tokens[hosts[0]] = secrets[GITEA_TOKEN]
    known = {_gitea_token_name(h) for h in hosts} | {GITEA_TOKEN}
    for key in sorted(k for k in secrets if k.startswith(GITEA_TOKEN + "_") and k not in known):
        problems.append(f"{key} names no Gitea server the tools use"
                        + (f" (they use {', '.join(_gitea_token_name(h) for h in hosts)})." if hosts else "."))
    return {"tokens": tokens, "problems": problems}


def workstation_git_auth_env(token, web):
    """Environment that gives git a token for one server only, through
    GIT_CONFIG_* (never on a command line, where ps would show it): an
    Authorization header for URLs under web. GitHub takes the token as
    basic auth for x-access-token, as its own actions/checkout sends it;
    Gitea takes "token <token>"."""
    if not token or not web:
        return {}
    web = web.rstrip("/")
    if web == GITHUB:
        value = "basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
    else:
        value = f"token {token}"
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{web}/.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: {value}"}


# Installing a github tool (roles/workstation/tasks/github.yml)

def _folder_name(tag):
    """A release's folder, from its tag: the tag when it's a plain name,
    else a hash of it (GitHub allows / and more in tags)."""
    if REF_RE.match(tag) and ".." not in tag:
        return tag
    return "tag-" + hashlib.sha256(tag.encode()).hexdigest()[:16]


def workstation_github_release(results, item, arch, installed_tag, home):
    """What to install for one github action, from the API's answers to
    item.github.releases (a uri loop's results, tried in order):
    {tag, folder, asset, download, skip, unchecked, error}. skip: an
    upgrade that found the installed release still the latest."""
    repo = item["github"]["repo"]
    out = {"tag": None, "folder": None, "asset": None, "download": None, "skip": False, "unchecked": False,
           "error": None}
    answers = [r for r in results or [] if isinstance(r, dict) and not r.get("skipped")]
    release = next((r.get("json") for r in answers if r.get("status") == 200 and isinstance(r.get("json"), dict)),
                   None)
    if release is None:
        statuses = ", ".join(str(r.get("status")) for r in answers) or "nothing"
        limited = [r for r in answers if r.get("status") in (401, 403, 429)]
        who = item["github"].get("server") if item["github"].get("kind") == "gitea" else "GitHub"
        private = (f" {item['github']['server']} answers 404 for a private repo without a token: set "
                   f"{item['github']['token_name']} in the host's secrets." if item["github"].get("kind") == "gitea" else "")
        message = ((limited[0].get("json") or {}).get("message") or "").strip() if limited else ""
        if limited and item["github"].get("kind") == "gitea":
            out["error"] = (f"{repo}: {item['github']['server']} refused the request ({limited[0].get('status')}: "
                            f"{message or 'no reason given'}). A private repo needs {item['github']['token_name']} "
                            "in the host's secrets.")
        elif limited:
            out["error"] = (f"{repo}: GitHub refused the request ({limited[0].get('status')}: {message or 'no reason given'}). "
                            "Unauthenticated requests are limited to 60 an hour for each address, and an isolated "
                            "network's VMs share their router's. Wait, or set WORKSTATION_GITHUB_TOKEN.")
        elif item["entry"].get("version"):
            tried = ", ".join(p.rsplit("/", 1)[-1] for p in item["github"]["releases"])
            out["error"] = (f"{repo}: no release tagged {tried} ({who} answered {statuses}). Check version: "
                            "against the repo's releases." + private)
        else:
            out["error"] = (f"{repo}: no latest release ({who} answered {statuses}). The repo may have no "
                            "releases, only drafts or pre-releases, or not exist. Set version: to a tag, or use "
                            "another kind." + private)
        return out
    asset = workstation_github_asset(release, {"github": repo, "asset": item["entry"].get("asset")}, arch)
    tag = release.get("tag_name")
    out.update(tag=tag, asset=asset)
    if asset["error"]:
        out["error"] = asset["error"]
        return out
    if not isinstance(tag, str) or not tag:
        out["error"] = f"{repo}: GitHub's answer has no tag_name."
        return out
    out["folder"] = _folder_name(tag)
    out["skip"] = item["action"] == "upgrade" and tag == installed_tag
    out["unchecked"] = asset["sha256"] is None
    safe = re.sub(r"[^A-Za-z0-9._+-]", "_", asset["name"])
    digest = hashlib.sha256(f"{repo.lower()}\n{tag}\n{asset['name']}".encode()).hexdigest()[:16]
    out["download"] = f"{home.rstrip('/')}/{SCRIPT_DIR}/github-{digest}-{safe}"
    return out


def workstation_github_links(find_results, new_dir, final_dir):
    """The symlinks for a github tool's commands: {links: [{name,
    target}], errors}. find_results is a find loop over bin, one per
    command name (item) in the unpacked folder new_dir. Each must find
    exactly one executable file; its link points at the same file once
    new_dir is renamed final_dir."""
    links, errors = [], []
    new_dir, final_dir = new_dir.rstrip("/"), final_dir.rstrip("/")
    for result in find_results or []:
        name = result.get("item")
        files = [f for f in result.get("files") or []
                 if isinstance(f.get("mode"), str) and int(f["mode"], 8) & 0o100]
        others = [f for f in result.get("files") or [] if f not in files]
        if len(files) == 1:
            links.append({"name": name, "target": final_dir + files[0]["path"][len(new_dir):]})
            continue
        shown = lambda fs: ", ".join(sorted(f["path"][len(new_dir) + 1:] for f in fs))
        if files:
            errors.append(f"{name}: several programs of that name in the release ({shown(files)}). "
                          "The deploy can't tell which to put on PATH.")
        else:
            errors.append(f"{name}: no program of that name in the release"
                          + (f" ({shown(others)} isn't executable)" if others else "")
                          + ". Set bin: to the commands it has.")
    return {"links": links, "errors": errors}


def workstation_github_checkout(commit, item):
    """The folder a source checkout's commit is installed in: the commit,
    plus a hash of run: when there is one, so a changed build gets a
    folder of its own and the installed one stays until it's replaced."""
    run = item["github"].get("run") or []
    return commit + (f"-{hashlib.sha256(json.dumps(run).encode()).hexdigest()[:8]}" if run else "")


def workstation_github_source_links(stats, item, folder):
    """The symlinks for a source checkout's bin paths: {links: [{name,
    target}], errors}. stats is a stat loop (follow: true) over the paths
    joined to folder; each must be an executable file."""
    links, errors = [], []
    folder = folder.rstrip("/")
    for path, result in zip(item["github"]["bin"], stats or []):
        st = (result or {}).get("stat") or {}
        name = path.rsplit("/", 1)[-1]
        if not st.get("exists"):
            errors.append(f"{path} isn't in the checkout" + (" after run:" if item["github"].get("run") else "")
                          + ". Check bin: against the repo.")
        elif not st.get("isreg"):
            errors.append(f"{path} isn't a file.")
        elif not st.get("xusr"):
            errors.append(f"{path} isn't executable. Make it so in the repo, or with run:.")
        else:
            links.append({"name": name, "target": f"{folder}/{path}"})
    return {"links": links, "errors": errors}


def workstation_github_clashes(stats, base):
    """Commands a github tool can't link because ~/.local/bin already has
    something of that name the deploy didn't make (decision 7): a file,
    or a symlink pointing outside base (~/.local/share/nixlab/github, or a
    list with the gitea folder too). stats is a stat loop (follow: false)
    over the names."""
    bases = tuple(b.rstrip("/") + "/" for b in ([base] if isinstance(base, str) else base))
    problems = []
    for result in stats or []:
        st = result.get("stat") or {}
        if not st.get("exists"):
            continue
        path = st.get("path") or result.get("item")
        if st.get("islnk") and str(st.get("lnk_target") or st.get("lnk_source") or "").startswith(bases):
            continue
        what = f"a symlink to {st.get('lnk_target')}" if st.get("islnk") else "a file"
        problems.append(f"{path} is {what}, which this deploy didn't make. Remove or rename it, or leave the "
                        "command out of bin:.")
    return problems


def workstation_github_own_links(stats, tool_dir):
    """The paths of a stat loop (follow: false) that are symlinks into
    tool_dir: the ones a github tool's removal or reinstall may delete."""
    tool_dir = tool_dir.rstrip("/") + "/"
    return [r["stat"]["path"] for r in stats or []
            if (r.get("stat") or {}).get("islnk")
            and str(r["stat"].get("lnk_target") or r["stat"].get("lnk_source") or "").startswith(tool_dir)]


# Decisions

def _server(tool, servers):
    """The gitea a tool's server: names (servers is workstation_gitea_servers'
    servers, by server: as written, '' for the default): its host ID, or
    server: as written when it isn't known."""
    written = tool.get("server") if isinstance(tool.get("server"), str) else ""
    return ((servers or {}).get(written) or {}).get("host") or written


def _normalize(tool, servers=None):
    """A tool entry in the form the install record keeps. A gitea tool, or
    an npm or uv tool with server:, also gets host, its gitea's host ID."""
    kind = next(k for k in KINDS if k in tool)
    entry = {"kind": kind, "name": tool[kind]}
    if kind in ("npm", "uv"):
        entry["version"] = tool.get("version")
        entry["repo"] = tool.get("repo")
        entry["ref"] = tool.get("ref")
        if "server" in tool:
            entry["server"] = tool["server"]
            entry["host"] = _server(tool, servers)
    if kind == "uv":
        entry["with"] = list(tool.get("with") or [])
        entry["python"] = tool.get("python")
    if kind == "curl":
        entry["creates"] = tool["creates"]
    if kind == "gitea":
        entry["server"] = tool.get("server")
        entry["host"] = _server(tool, servers)
    if kind in REPO_KINDS:
        entry["source"] = tool.get("source") is True
        if entry["source"]:
            entry["ref"] = tool.get("ref")
            entry["run"] = list(tool.get("run") or [])
            entry["version"] = None
            entry["asset"] = None
        else:
            entry["version"] = tool.get("version")
            entry["asset"] = tool.get("asset")
        entry["bin"] = _github_bin(tool)
    return entry


def _key(entry):
    if entry["kind"] == "uv":
        return ("uv", pypi_normalize(entry["name"]))
    if entry["kind"] == "github":
        return ("github", entry["name"].lower())
    if entry["kind"] == "gitea":
        return ("gitea", f"{entry.get('host', '')}/{entry['name']}".lower())
    return (entry["kind"], entry["name"])


def workstation_github_version_matches(tag, version):
    """Whether a release tag is a github tool's version: the same, or with
    a leading v on one and not the other (decision 4), so 14.1.1 matches
    v14.1.1."""
    if tag is None or version is None:
        return False
    strip = lambda t: t[1:] if t[:1] in ("v", "V") and t[1:2].isdigit() else t
    return tag == version or strip(tag) == strip(version)


def _release_paths(entry):
    """The API paths under /repos/<owner>/<repo>/ that give a github
    tool's release, to try in order: its tag as written, then with or
    without a leading v."""
    version = entry["version"]
    if not version:
        return ["releases/latest"]
    other = version[1:] if version[:1] in ("v", "V") and version[1:2].isdigit() else "v" + version
    return [f"releases/tags/{version}", f"releases/tags/{other}"]


def _gitea_token_name(host):
    """The secret holding a token for one gitea: WORKSTATION_GITEA_TOKEN_<host ID>."""
    return f"{GITEA_TOKEN}_{re.sub(r'[^A-Z0-9]', '_', str(host).upper())}"


def _github_item(entry, home, servers=None):
    """What github.yml and github-source.yml need for a github or gitea
    tool: where it goes, the API and clone addresses, and its commands."""
    name = entry["name"].lower()
    item = {"kind": entry["kind"], "repo": entry["name"],
            "releases": [] if entry.get("source") else _release_paths(entry), "bin": entry["bin"],
            "commands": _commands(entry), "source": bool(entry.get("source"))}
    if entry["kind"] == "gitea":
        server = (servers or {}).get(entry.get("server") or "") or {}
        base = server.get("base") or ""
        item.update(dir=f"{home.rstrip('/')}/{GITEA_DIR}/{str(entry.get('host') or '').lower()}/{name}",
                    server=entry.get("host"), api=f"{base}api/v1", web=base.rstrip("/"),
                    headers={"Accept": "application/json"}, ca_path=SYSTEM_CA,
                    token_name=_gitea_token_name(entry.get("host")))
    else:
        item.update(dir=f"{home.rstrip('/')}/{GITHUB_DIR}/{name}", server=None, api=GITHUB_API, web=GITHUB,
                    headers=dict(GITHUB_HEADERS), ca_path=None, token_name="WORKSTATION_GITHUB_TOKEN")
    if entry.get("source"):
        item.update(url=f"{item['web']}/{entry['name']}", ref=entry.get("ref"), run=entry.get("run") or [],
                    run_line=" ".join(shlex.quote(a) for a in entry.get("run") or []))
    return item


def _asset_type(name):
    """archive (with its format) or binary for an asset name, or None when
    it isn't a program: a checksum, a package for another installer, ..."""
    low = name.lower()
    for ext in ARCHIVES:
        if low.endswith(ext):
            return "archive"
    if "." in low and low.rsplit(".", 1)[1] in NOT_PROGRAMS:
        return None
    return "binary"


def _linux_asset(name, tokens):
    """Whether an asset is for Linux on one of tokens' architectures, and
    a type the deploy can install: an archive, or a bare binary (nothing
    with a dot after the architecture)."""
    low = name.lower()
    if "linux" not in low:
        return False
    for token in tokens:
        match = re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", low)
        if match:
            if low.endswith(ARCHIVES):
                return True
            return "." not in low[match.end():]
    return False


def workstation_github_asset(release, tool, arch):
    """The release asset to install for a github tool: {name, url,
    api_url, sha256, type, tag, error}. url is the browser download, and
    api_url the API's (for private repos, with a token). sha256 is the
    API's digest, or None when the release has none. type is archive or
    binary. error, when it isn't None, says why there's no asset, listing
    the names to choose from."""
    release = release if isinstance(release, dict) else {}
    assets = [a for a in release.get("assets") or [] if isinstance(a, dict) and a.get("name")]
    names = [a["name"] for a in assets]
    repo, tag = tool.get("github"), release.get("tag_name")
    listing = f"Its assets: {', '.join(names)}." if names else "It has no assets."
    result = {"name": None, "url": None, "api_url": None, "sha256": None, "type": None, "tag": tag, "error": None}

    pattern = tool.get("asset")
    if pattern:
        found = [a for a in assets if fnmatch.fnmatchcase(a["name"], pattern)]
        if len(found) != 1:
            result["error"] = (f"{repo} {tag}: asset: {pattern} matches {len(found) or 'none'} of the release's "
                               f"assets{' (' + ', '.join(a['name'] for a in found) + ')' if found else ''}, "
                               f"and must match one. {listing}")
            return result
        chosen = found[0]
        if _asset_type(chosen["name"]) is None:
            result["error"] = (f"{repo} {tag}: asset {chosen['name']} isn't a program or an archive the deploy "
                               f"can unpack ({', '.join(ARCHIVES)}, or a bare binary). {listing}")
            return result
    else:
        tokens = ARCH_NAMES.get(arch)
        if not tokens:
            result["error"] = (f"{repo} {tag}: the deploy doesn't know how release assets name the {arch} "
                               f"architecture. Set asset: to the one to install. {listing}")
            return result
        found = [a for a in assets if _linux_asset(a["name"], tokens)]
        musl = [a for a in found if "musl" in a["name"].lower()]
        if len(found) > 1 and musl:
            found = musl  # decision 3: static musl builds over glibc ones
        if len(found) != 1:
            which = (f"several Linux {arch} assets ({', '.join(a['name'] for a in found)})" if found
                     else f"no Linux {arch} asset it can install")
            result["error"] = f"{repo} {tag}: {which}. Set asset: to a pattern for the one to install. {listing}"
            return result
        chosen = found[0]

    digest = chosen.get("digest")
    result.update(name=chosen["name"], url=chosen.get("browser_download_url"), api_url=chosen.get("url"),
                  sha256=digest.split(":", 1)[1] if isinstance(digest, str) and digest.startswith("sha256:") else None,
                  type=_asset_type(chosen["name"]))
    return result


def _home_path(home, path):
    return home.rstrip("/") + path[1:] if path.startswith("~/") else path


def _script(home, url):
    return f"{home.rstrip('/')}/{SCRIPT_DIR}/{hashlib.sha256(url.encode()).hexdigest()[:16]}.sh"


def _source(entry, servers=None):
    """Where an npm or uv tool with repo: is installed from, as its
    package manager writes it; None without repo:. With server:, from that
    Gitea, at its base address (workstation_gitea_servers)."""
    repo, ref = entry.get("repo"), entry.get("ref")
    if not repo:
        return None
    if "server" in entry:
        base = ((servers or {}).get(entry["server"] or "") or {}).get("base") or f"https://{entry['host']}/"
        if entry["kind"] == "npm":
            return f"git+{base}{repo}.git" + (f"#{ref}" if ref else "")
        return f"git+{base}{repo}" + (f"@{ref}" if ref else "")
    if entry["kind"] == "npm":
        return f"github:{repo}" + (f"#{ref}" if ref else "")
    return f"git+{GITHUB}/{repo}" + (f"@{ref}" if ref else "")


def _tool_env(entry):
    """Environment for an npm or uv tool's command beyond the deploy's:
    from a Gitea, the system's certificates (uv and npm don't read them by
    default) and git told where they are."""
    if "server" not in entry:
        return {}
    return {"UV_NATIVE_TLS": "1", "NODE_EXTRA_CA_CERTS": SYSTEM_CA, "GIT_SSL_CAINFO": SYSTEM_CA}


def _fixed(entry):
    """Whether a tool installed from a repo stays where it is: its ref is
    a full commit hash or looks like a release tag."""
    return bool(entry.get("ref") and FIXED_REF_RE.match(entry["ref"]))


def _argv(action, entry, home, servers=None):
    """The command for an npm, uv or curl action. github and gitea tools
    are installed by tasks (github.yml), not one command: None."""
    kind, name = entry["kind"], entry["name"]
    if kind in REPO_KINDS:
        return None
    source = _source(entry, servers) if kind in ("npm", "uv") else None
    if kind == "npm":
        if action == "uninstall":
            return ["npm", "uninstall", "--global", name]
        # npm fetches a repo's ref again each time, so an upgrade is an install.
        target = source or name + (f"@{entry['version']}" if entry["version"] else
                                   "@latest" if action == "upgrade" else "")
        return ["npm", "install", "--global", "--no-fund", "--no-audit", target]
    if kind == "uv":
        if action == "uninstall":
            return ["uv", "tool", "uninstall", pypi_normalize(name)]
        # uv keeps where a tool came from, so this fetches a repo's branch
        # again, and moves a PyPI tool to its latest release.
        if action == "upgrade":
            return ["uv", "tool", "upgrade", pypi_normalize(name)]
        argv = ["uv", "tool", "install"]
        if action == "reinstall":
            argv.append("--reinstall")
        if entry["python"]:
            argv += ["--python", entry["python"]]
        for w in entry["with"]:
            argv += ["--with", w]
        if source:
            # The requirement keeps any extras; uv refuses the install when
            # the repo's package has another name.
            argv += ["--from", f"{name} @ {source}", name.split("[", 1)[0]]
        else:
            argv.append(name + (f"=={entry['version']}" if entry["version"] else ""))
        return argv
    return ["bash", _script(home, name)]


def workstation_tool_actions(tools, record, installed, upgrade, home, servers=None):
    """What to do for each tool, in order: a list of
    {action, entry, argv, reason, script, creates}.

    tools      settings.tools (already checked)
    record     the entries the deploy installed last time
               (~/.local/state/nixlab/tools.json), or []
    installed  {"npm": {name: version}, "uv": {name: version},
                "curl": {url: True if its creates path exists},
                "available": {"npm": bool, "uv": bool}}
    upgrade    -e workstation_upgrade=true
    home       the user's home folder
    servers    workstation_gitea_servers' servers, for gitea tools and
               npm and uv tools with server:

    action is one of install, reinstall, upgrade, uninstall, keep (nothing
    to do) or leave (a removed tool the deploy can't uninstall).
    """
    entries = [_normalize(t, servers) for t in tools]
    recorded = {_key(e): e for e in (record or []) if isinstance(e, dict) and "kind" in e}
    available = installed.get("available", {})
    actions = []

    def add(action, entry, reason):
        item = {"action": action, "entry": entry, "reason": reason, "argv": None,
                "script": None, "creates": None, "github": None, "env": {}}
        if action not in ("keep", "leave"):
            item["argv"] = _argv(action, entry, home, servers)
            item["env"] = _tool_env(entry)
        if entry["kind"] == "curl":
            item["script"] = _script(home, entry["name"])
            item["creates"] = _home_path(home, entry["creates"])
        item["github"] = _github_item(entry, home, servers) if entry["kind"] in REPO_KINDS else None
        actions.append(item)

    for entry in entries:
        kind, key = entry["kind"], _key(entry)
        before = recorded.get(key)
        if kind == "curl":
            if not installed.get("curl", {}).get(entry["name"]):
                add("install", entry, f"{entry['creates']} is missing")
            elif upgrade:
                add("install", entry, "upgrade: running the script again")
            else:
                add("keep", entry, "installed")
            continue
        if kind in REPO_KINDS and entry["source"]:
            commit = installed.get(kind, {}).get(key[1])
            ref = entry["ref"] or "the default branch"
            if commit is None:
                add("install", entry, "not installed")
            elif before is None:
                add("reinstall", entry, f"at {commit[:12]}, with no install record")
            elif not before.get("source") or ((before.get("ref"), before.get("run"), before.get("bin"))
                                              != (entry["ref"], entry["run"], entry["bin"])):
                add("reinstall", entry, "source:, ref:, run: or bin: changed")
            elif FULL_HASH_RE.match(entry["ref"] or "") and commit != entry["ref"]:
                add("reinstall", entry, f"at {commit[:12]}, ref: is {entry['ref'][:12]}")
            elif upgrade and not _fixed(entry):
                add("upgrade", entry, f"at {commit[:12]}: fetching {ref} again")
            else:
                add("keep", entry, f"at {commit[:12]} ({ref})")
            continue
        if kind in REPO_KINDS:
            tag = installed.get(kind, {}).get(key[1])
            if tag is None:
                add("install", entry, "not installed")
            elif entry["version"] and not workstation_github_version_matches(tag, entry["version"]):
                add("install", entry, f"at {tag}, pinned to {entry['version']}")
            elif before is None:
                add("reinstall", entry, f"at {tag}, with no install record")
            elif before.get("source") or (before.get("asset"), before.get("bin")) != (entry["asset"], entry["bin"]):
                add("reinstall", entry, "source:, asset: or bin: changed")
            elif upgrade and not entry["version"]:
                add("upgrade", entry, f"at {tag}: the latest release, if it's newer")
            else:
                add("keep", entry, f"at {tag}")
            continue

        version = installed.get(kind, {}).get(key[1])
        pinned = entry["version"]
        source = _source(entry, servers)
        if version is None:
            add("install", entry, "not installed")
        elif source and before is None:
            # Installed, but not by the deploy: it may be from the registry.
            add("reinstall", entry, f"at {version}, installing from {source}")
        elif before is not None and ((before.get("repo"), before.get("ref"), before.get("host"))
                                     != (entry["repo"], entry["ref"], entry.get("host"))):
            add("reinstall", entry, f"repo: or ref: changed, installing from {source or 'the registry'}")
        elif pinned and version != pinned:
            add("reinstall" if kind == "uv" else "install", entry,
                f"at {version}, pinned to {pinned}")
        elif kind == "uv" and (
                (before is None and (entry["with"] or entry["python"]))
                or (before is not None and (before.get("with") or [], before.get("python"))
                    != (entry["with"], entry["python"]))):
            add("reinstall", entry, "with: or python: changed")
        elif upgrade and source and _fixed(entry):
            add("keep", entry, f"at {version}, from {source}, which doesn't move")
        elif upgrade and not pinned:
            add("upgrade", entry, f"upgrade from {version}" + (f", from {source}" if source else ""))
        else:
            add("keep", entry, f"at {version}")

    current = {_key(e) for e in entries}
    for key, entry in recorded.items():
        if key in current:
            continue
        kind = entry["kind"]
        if kind == "curl":
            add("leave", entry, "removed from the list; its files stay, as the deploy "
                                "doesn't know what the script wrote")
        elif kind in REPO_KINDS:
            if key[1] in installed.get(kind, {}):
                add("uninstall", entry, "removed from the list")
        elif not available.get(kind):
            add("leave", entry, f"removed from the list, but {kind} isn't installed anymore "
                                f"to uninstall it")
        elif key[1] in installed.get(kind, {}):
            add("uninstall", entry, "removed from the list")
    return actions


def workstation_tool_record(tools, servers=None):
    """The install record to keep after a deploy: the listed tools."""
    return [_normalize(t, servers) for t in tools]


def workstation_pin_errors(tools, installed, servers=None):
    """Pinned npm and uv tools that aren't at their version after the
    deploy, as messages."""
    errors = []
    for entry in (_normalize(t, servers) for t in tools):
        if entry["kind"] == "curl" or not entry["version"]:
            continue
        version = installed.get(entry["kind"], {}).get(_key(entry)[1])
        if entry["kind"] in REPO_KINDS and workstation_github_version_matches(version, entry["version"]):
            continue
        if version != entry["version"]:
            errors.append(f"{entry['kind']}: {entry['name']} is at {version or 'nothing'}, "
                          f"pinned to {entry['version']}.")
    return errors


def workstation_source_errors(tools, before, after, servers=None):
    """npm and uv tools with repo: that aren't installed under their name
    after the deploy, as messages. The name must be the repo's package
    name, which is what npm ls and uv tool list report; otherwise every
    deploy would install it again. before and after are
    workstation_installed from before and after installing."""
    errors = []
    entries = [_normalize(t, servers) for t in tools]
    listed = {_key(e) for e in entries}
    for entry in entries:
        kind = entry["kind"]
        if kind not in ("npm", "uv") or not entry["repo"] or _key(entry)[1] in after.get(kind, {}):
            continue
        new = sorted(n for n in after.get(kind, {}) if n not in before.get(kind, {}) and (kind, n) not in listed)
        if new:
            errors.append(f"{kind}: {entry['name']} from {entry['repo']} installed as {', '.join(new)}. "
                          f"Set {kind}: to that, the repo's package name.")
        else:
            errors.append(f"{kind}: {entry['name']} from {entry['repo']} isn't installed under that name. "
                          f"Set {kind}: to the repo's package name.")
    return errors


def workstation_tool_versions(tools, installed, servers=None):
    """One line per tool: its name and installed version."""
    lines = []
    for entry in (_normalize(t, servers) for t in tools):
        if entry["kind"] == "curl":
            lines.append(f"curl: {entry['name']} ({entry['creates']})")
            continue
        version = installed.get(entry["kind"], {}).get(_key(entry)[1], "not installed")
        where = f"{entry['host']}: " if entry["kind"] == "gitea" else ""
        if entry["kind"] in REPO_KINDS and entry["source"]:
            lines.append(f"{entry['kind']}: {where}{entry['name']} {version[:12]} "
                         f"(source, {entry['ref'] or 'default branch'})")
            continue
        if entry["kind"] == "gitea":
            lines.append(f"gitea: {where}{entry['name']} {version}{' (pinned)' if entry['version'] else ''}")
            continue
        pin = " (pinned)" if entry["version"] else ""
        source = (f" (from {entry['host'] + ':' if entry.get('host') else ''}{entry['repo']}"
                  + (f"@{entry['ref']}" if entry["ref"] else "") + ")" if entry.get("repo") else "")
        lines.append(f"{entry['kind']}: {entry['name']} {version}{pin}{source}")
    return lines


class FilterModule:
    def filters(self):
        return {
            "workstation_tools_errors": workstation_tools_errors,
            "workstation_secret_env": workstation_secret_env,
            "workstation_env_errors": workstation_env_errors,
            "workstation_env_file": workstation_env_file,
            "workstation_package_manager_errors": workstation_package_manager_errors,
            "workstation_npm_installed": workstation_npm_installed,
            "workstation_uv_installed": workstation_uv_installed,
            "workstation_tool_actions": workstation_tool_actions,
            "workstation_tool_record": workstation_tool_record,
            "workstation_pin_errors": workstation_pin_errors,
            "workstation_source_errors": workstation_source_errors,
            "workstation_github_asset": workstation_github_asset,
            "workstation_gitea_servers": workstation_gitea_servers,
            "workstation_gitea_tokens": workstation_gitea_tokens,
            "workstation_git_auth_env": workstation_git_auth_env,
            "workstation_github_version_matches": workstation_github_version_matches,
            "workstation_github_installed": workstation_github_installed,
            "workstation_github_installed_data": workstation_github_installed_data,
            "workstation_github_release": workstation_github_release,
            "workstation_github_links": workstation_github_links,
            "workstation_github_checkout": workstation_github_checkout,
            "workstation_github_source_links": workstation_github_source_links,
            "workstation_github_clashes": workstation_github_clashes,
            "workstation_github_own_links": workstation_github_own_links,
            "workstation_tool_versions": workstation_tool_versions,
        }
