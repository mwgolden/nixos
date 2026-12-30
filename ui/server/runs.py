"""Starting playbooks, watching them and keeping their history.

A run is one ansible-playbook process, started from the repository root
with proxmox/.env loaded, as the README's commands do. Only the actions
in ACTIONS can be run, each with checked arguments. Each run gets a
folder under ui-runs/:

    run.json      what was run, by whom and how it ended
    output.log    ansible-playbook's output, as a terminal shows it
    events.jsonl  plays, tasks and results (plugins/callback/nixlab_events.py)

Nothing secret is written there: the environment is passed to the
process and never stored.

The run locks are the playbooks' own (plugins/callback/nixlab_lock.py), so
the app and terminal runs are held to the same rule; this module only
checks them first to say what's busy.
"""

import datetime
import importlib.util
import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time

from .networks import NAME_RE

RUNS_DIR = "ui-runs"
# A move's snapshot (nixos_templates.move_snapshot_name).
SNAPSHOT_RE = re.compile(r"^nixlab-pre-[A-Za-z0-9-]{1,40}$")
# An installer ISO in build/ (nixos_templates.ISO_NAME_RE), by name alone.
ISO_RE = re.compile(r"^nixos-installer-[A-Za-z0-9_-][A-Za-z0-9._-]*\.iso$")
# bootstrap.sh's check of an ISO's pin, from this code's own checkout.
ISO_TOOL = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "iso_tool.py"
KEEP_RUNS = 100
# Cancel: SIGINT (as Ctrl-C), then SIGTERM, then SIGKILL.
GRACE_INT = 20
GRACE_TERM = 10


class RunError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _flag(value):
    return "true" if value else "false"


# action -> (playbook or script, what it needs, options, lock kind)
#   needs:   "network", "host", "confirm" (the network's or host's name,
#            typed, for a destroy), "confirm-host" (the host's name, typed),
#            "snapshot" (a move snapshot's name, as -e snapshot), "rollback-
#            snapshot" (the same, as -e rollback_snapshot), "older_than_days"
#            (that option given), "template" (a declared template's name), "template?"
#            (one, or the default when none is given), "confirm-force" (the
#            template's name, typed, when the force or rebuild option is set),
#            "iso" (an ISO's name in build/: --upload-only build/<iso>), "iso?"
#            (optional: --from-iso build/<iso>, which must record the
#            template's pin), "iso-only" (bootstrap.sh --iso-only),
#            "iso-clean" (bootstrap.sh --clean), "iso-remove" (an ISO's name,
#            in build/ or only in Proxmox: -e iso_remove)
#   options: name -> extra var (for a playbook) or flag (for a script), for
#            booleans the UI may set; or name -> (extra var, lowest,
#            highest) for a whole number
ACTIONS = {
    "validate": ("playbooks/validate-network.yaml", (), {}, None),
    "diagram": ("playbooks/diagram-network.yaml", ("network?",), {}, None),
    "verify": ("playbooks/verify-network.yaml", ("network",), {}, "network"),
    # parallel: hosts deployed at the same time, as the playbook's
    # deploy_parallel_error allows (docs/plans/completed/PARALLEL-DEPLOY.md).
    # transit_routers: on a transit network, its attached networks' routers
    # after its gateway (docs/plans/completed/TRANSIT-GATEWAY.md); the run then locks
    # those networks too (nixlab_lock_also, set in check).
    "deploy-network": ("playbooks/deploy-network.yaml", ("network",),
                       {"restart": "proxmox_vm_restart", "move_disks": "nixos_base_data_disk_move",
                        "parallel": ("deploy_parallel", 1, 8),
                        "transit_routers": "transit_routers"}, "network"),
    "deploy-host": ("playbooks/deploy-host.yaml", ("network", "host"),
                    {"restart": "proxmox_vm_restart", "move_disks": "nixos_base_data_disk_move"}, "network"),
    # A host's VM moved to the network its entry is now in (docs/plans/
    # MOVE-HOST.md, 3.2): from is the network it leaves, whose lock the run
    # takes too (nixlab_lock_also). follow_ups redeploys what the move
    # touched afterwards (step 7).
    "move-host": ("playbooks/move-host.yaml", ("network", "host", "from"),
                  {"restart": "proxmox_vm_restart", "follow_ups": "follow_ups"}, "network"),
    "destroy-host": ("playbooks/destroy-host.yaml", ("network", "host", "confirm"), {}, "network"),
    # The data disks a host's file marks remove: true (docs/plans/completed/DATA-DISK.md,
    # 3.10). Typed: the host's name. keep_volume detaches without deleting.
    "remove-data-disk": ("playbooks/remove-data-disk.yaml", ("network", "host", "confirm-remove"),
                         {"keep_volume": "keep_volume"}, "network"),
    "destroy-network": ("playbooks/destroy-network.yaml", ("network", "confirm"),
                        {"remove_bridge": "remove_bridge"}, "network"),
    # Moves a host to the template its file names (docs/plans/completed/NIXOS-TEMPLATES.md,
    # 4.3): build, snapshot, switch, reboot, check, and back on failure.
    "template-move": ("playbooks/move-template.yaml", ("network", "host", "confirm-host"), {}, "network"),
    # A move's snapshot: removed (decision 8), and rolled back to, which
    # throws away what the VM wrote since (move-template.yaml, 4.3 step 7).
    # Every host on a network whose file asks for the template, updated to
    # its pin one at a time (4.4): -e host=all -e nixos_update=true
    # -e update_template=<template>. Typed: the template's name.
    "template-update": ("playbooks/move-template.yaml", ("network", "update-template"), {}, "network"),
    "snapshot-remove": ("playbooks/remove-snapshots.yaml", ("network", "host", "snapshot"), {}, "network"),
    "snapshot-remove-old": ("playbooks/remove-snapshots.yaml", ("network", "older_than_days"),
                            {"older_than_days": ("older_than_days", 1, 3650)}, "network"),
    "snapshot-rollback": ("playbooks/move-template.yaml", ("network", "host", "confirm-host", "rollback-snapshot"), {},
                          "network"),
    # Builds the ISO, then runs proxmox/bootstrap.yaml, which takes the
    # template lock itself. rebuild builds and checks into the scratch ID
    # before the template is replaced (3.11); force destroys it first.
    # With an ISO from build/, the template is built from it (--from-iso)
    # instead of building one.
    "template-build": ("bootstrap.sh", ("template?", "confirm-force", "iso?"),
                       {"force": "--force", "rebuild": "--rebuild"}, "template"),
    # The ISO stages on their own (3.11, "Building the ISO"). Neither touches
    # a VM or a template, so operators may run them (decision 16). A build
    # holds the ISO lock alone; an upload shares it.
    "iso-build": ("bootstrap.sh", ("template?", "iso-only"), {}, "iso"),
    "iso-upload": ("bootstrap.sh", ("iso",), {}, "iso-upload"),
    # Clean up: what no template needs, from build/ and Proxmox, then the
    # Nix store's garbage (decision 18); and one ISO by hand. Both hold the
    # ISO lock alone, so nothing is using what they remove.
    "iso-clean": ("bootstrap.sh", ("iso-clean",), {}, "iso"),
    "iso-delete": ("proxmox/clean-isos.yaml", ("iso-remove",), {}, "iso"),
    # A linked clone at the check ID, checked, then removed; adopt records
    # a template built before builds recorded themselves.
    "template-check": ("playbooks/check-template.yaml", ("template",), {"adopt": "adopt"}, "template"),
    # The Tests tab: the unit tests, an evaluation of flake.nix, and one of
    # every host type against each template's nixpkgs.
    "test-unit": ("scripts/run-tests.sh", (), {}, None),
    "test-flake": ("scripts/check-flake.sh", (), {}, None),
    "test-eval": ("scripts/check-eval.sh", (), {}, None),
    # New template...: pins the branch and runs the evaluation check against
    # a draft of site/ (ui/server/newtemplate.py). Touches no VM.
    "template-declare": ("scripts/template-declare.sh", ("template-draft",), {}, None),
}


def load_env_file(path, base_env):
    """The environment after sourcing a shell file such as proxmox/.env,
    the way the README's 'source proxmox/.env' does. {} changes if the file
    is missing."""
    if not pathlib.Path(path).is_file():
        return {}
    result = subprocess.run(["bash", "-c", 'set -a; source "$1" >/dev/null; env -0', "bash", str(path)],
                            env=base_env, capture_output=True, timeout=20, check=False)
    if result.returncode != 0:
        raise RunError(f"Sourcing {path} failed: {result.stderr.decode(errors='replace').strip()}", 500)
    env = {}
    for item in result.stdout.split(b"\0"):
        name, sep, value = item.decode(errors="replace").partition("=")
        if sep:
            env[name] = value
    shell = {"_", "SHLVL", "PWD", "OLDPWD"}
    return {k: v for k, v in env.items() if base_env.get(k) != v and k not in shell}


def run_source(root, networks):
    """Which network files a run reads, and what to record about them.

    When the network folder is a repository of its own, the selected
    release's checkout (its own folder, not the releases/selected link, so
    a selection made during the run doesn't change its files); refused when
    nothing is selected. Otherwise the folder itself, as before.
    Returns {"networks", "dir", "record", "warnings"}."""
    from .networks import Networks
    from .releases import Releases, Selection
    from .repo import Repo

    repo = Repo(networks.dir)
    if repo.why_not():
        return {"networks": networks, "dir": networks.dir.resolve(), "warnings": [],
                "record": {"network_files": networks.folder}}
    code = Repo(root)
    releases = Releases(repo, networks, code)
    current = Selection(releases).current()
    if current is None:
        raise RunError("No release is selected. Deploys use only a release of the network files: make one and "
                       "select it on the Releases page.", 409)
    path = (pathlib.Path(root) / "releases" / current["tag"]).resolve()
    if not (path / ".git").exists():
        raise RunError(f"The selected release's checkout, releases/{current['tag']}/, is missing. "
                       "Select the release again.", 409)
    code_commit = code.git("rev-parse", "HEAD", check=False) or ""
    code_dirty = bool(code.git("status", "--porcelain", "--untracked-files=no", check=False))
    made_with = next((r["code_commit"] for r in releases.existing() if r["tag"] == current["tag"]), "")
    warnings = []
    if made_with.split(" ")[0] != code_commit or code_dirty:
        warnings.append(f"The code has changed since {current['tag']} was released (made with "
                        f"{made_with[:12] or 'unknown'}, now {code_commit[:12]}{', with uncommitted changes' if code_dirty else ''}). "
                        "It passed today's checks when selected.")
    record = {"release": {k: current[k] for k in ("tag", "commit", "code_name")},
              "code_commit": code_commit, "code_dirty": code_dirty}
    return {"networks": Networks(root, directory=path), "dir": path, "record": record, "warnings": warnings}


# What a failed run's output says when OpenBao stopped it: host_secrets's
# "Require OpenBao" (roles/host_secrets/tasks/main.yml).
SEALED_RE = re.compile(r"OpenBao on (\S+) \((https?://[^,)\s]+).*?is sealed or down")


def failure_hint(output):
    """A hint for a failed run, from its output, or None."""
    match = SEALED_RE.search(output)
    if not match:
        return None
    return {"kind": "openbao", "host": match.group(1),
            "message": f"OpenBao on {match.group(1)} is sealed or down, and it holds secrets this run needs. "
                       "If the header shows it sealed, an admin can unseal it there; then run this again."}


class Runs:
    def __init__(self, root, networks, locks, ansible_playbook=None, actions=None, keep=KEEP_RUNS,
                 env_file="proxmox/.env", grace=(GRACE_INT, GRACE_TERM), template_name="nixos-template",
                 source=run_source, templates=None):
        self.root = pathlib.Path(root)
        self.dir = self.root / RUNS_DIR
        self.networks = networks
        self.locks = locks
        self.actions = actions or ACTIONS
        self.ansible_playbook = ansible_playbook or str(pathlib.Path(sys.executable).parent / "ansible-playbook")
        self.env_file = self.root / env_file
        self.grace = grace
        self.template_name = template_name
        # () -> (default name, {name: template}): the declared templates
        # (Template.declared). Without it, only the default can be built,
        # confirmed by typing template_name.
        self.templates = templates
        self.source = source
        self.then = {}
        self.mutex = threading.Lock()
        self.procs = {}  # run id -> Popen
        self.dir.mkdir(exist_ok=True)
        self._tidy(keep)

    # History

    def _tidy(self, keep):
        """Marks runs that were going when the server last stopped, and
        keeps only the newest runs."""
        folders = sorted((p for p in self.dir.iterdir() if (p / "run.json").is_file()), key=lambda p: p.name)
        for path in folders:
            run = self._read(path)
            if run and run.get("status") in ("running", "cancelling"):
                run.update(status="interrupted", finished=run.get("finished") or _now())
                self._write(path, run)
        for path in folders[:-keep] if keep else []:
            shutil.rmtree(path, ignore_errors=True)

    @staticmethod
    def _read(path):
        try:
            return json.loads((path / "run.json").read_text())
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write(path, run):
        tmp = path / "run.json.tmp"
        tmp.write_text(json.dumps(run, indent=2))
        tmp.replace(path / "run.json")

    def path(self, run_id):
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-z0-9-]+-[0-9a-f]{6}", run_id or ""):
            return None
        path = self.dir / run_id
        return path if (path / "run.json").is_file() else None

    def list(self):
        runs = []
        for path in sorted(self.dir.iterdir(), reverse=True):
            run = self._read(path) if path.is_dir() else None
            if run:
                runs.append(run)
        return runs

    def get(self, run_id):
        path = self.path(run_id)
        return self._read(path) if path else None

    # Starting

    def files_for(self, action):
        """The run's network files (run_source), or None for a script such
        as bootstrap.sh, which reads none."""
        if action in self.actions and self.actions[action][0].endswith(".sh"):
            return None
        return self.source(self.root, self.networks)

    def _template(self, needs, template):
        """The template a run is for: (its name, or None for the default
        when none was given; what must be typed to force or rebuild it)."""
        if template is None and "template?" in needs:
            if self.templates is None:
                return None, self.template_name
            default, _ = self.templates()
            return None, default or self.template_name
        known = self.templates()[1] if self.templates else {}
        if not isinstance(template, str) or template not in known:
            raise RunError(f"There is no template '{template or ''}' in site/templates.yaml."
                           + (f" Declared: {', '.join(sorted(known))}." if known else ""))
        return template, template

    def _iso(self, iso):
        """build/<iso>, after checking the name and that it's there."""
        if not isinstance(iso, str) or not ISO_RE.match(iso):
            raise RunError(f"'{iso or ''}' isn't an installer ISO's name (nixos-installer-....iso).")
        path = self.root / "build" / iso
        if not path.is_file():
            raise RunError(f"There is no {iso} in build/.", 404)
        return path

    def _iso_pin_problem(self, path, name):
        """Why template name can't be built from the ISO at path, by
        iso_tool.py's own rule (its record must hold the pin), or ""."""
        known = self.templates()[1] if self.templates else {}
        pin = (known.get(name) or {}).get("nixpkgs") or {}
        spec = importlib.util.spec_from_file_location("iso_tool", ISO_TOOL)
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        return tool.from_iso_problem(str(path), {"name": name, "rev": pin.get("rev"), "narHash": pin.get("narHash")})

    def check(self, action, network=None, host=None, confirm=None, options=None, files=None, template=None,
              snapshot=None, iso=None, source=None):
        """The extra vars for a run, after checking its arguments against
        the files it will read (files_for)."""
        if action not in self.actions:
            raise RunError(f"Unknown action '{action}'.")
        playbook, needs, allowed, _ = self.actions[action]
        nets = (files or {}).get("networks") or self.networks
        extra = {}
        if network or "network" in needs:
            if not network or not NAME_RE.match(network) or network not in nets.names():
                raise RunError(f"There is no network '{network or ''}' in {nets.folder}.")
            extra["network"] = network
        if "host" in needs:
            hosts = nets.host_names(network)
            if host not in hosts:
                raise RunError(f"There is no host '{host or ''}' in {nets.label(network)}.")
            extra["host"] = host
        if "from" in needs:
            if not source or not NAME_RE.match(source) or source not in nets.names():
                raise RunError(f"There is no network '{source or ''}' for the host to come from.")
            if source == network:
                raise RunError(f"{host} is already on {network}: a move needs the network it comes from.")
            extra["from"] = source
            extra["nixlab_lock_also"] = source
        elif source is not None:
            raise RunError(f"{action} isn't a move.")
        if "snapshot" in needs or "rollback-snapshot" in needs:
            if not isinstance(snapshot, str) or not SNAPSHOT_RE.match(snapshot):
                raise RunError(f"'{snapshot or ''}' isn't a move snapshot's name (nixlab-pre-...).")
            extra["snapshot" if "snapshot" in needs else "rollback_snapshot"] = snapshot
        elif snapshot is not None:
            raise RunError(f"{action} isn't for a snapshot.")
        if "older_than_days" in needs and "older_than_days" not in (options or {}):
            raise RunError("Give older_than_days, a number of days.")
        if "confirm-host" in needs and confirm != host:
            raise RunError(f"Type '{host}' to confirm.")
        if "confirm-remove" in needs:
            if confirm != host:
                raise RunError(f"Type '{host}' to confirm.")
            extra["confirm_remove"] = host
        core = nets.core_hosts(network) if network else []
        if action == "destroy-network" and core:
            raise RunError(f"{network} has core hosts ({', '.join(core)}), which destroy-network never deletes.", 409)
        if "confirm" in needs:
            target = host if "host" in needs else network
            if "host" in needs and host in core:
                # A core host: a second, different confirmation (destroy-host's confirm_core).
                if confirm != f"core {host}":
                    raise RunError(f"{host} is a core host: type 'core {host}' to confirm.")
                extra["confirm_core"] = host
            elif confirm != target:
                raise RunError(f"Type '{target}' to confirm.")
            extra["confirm_destroy"] = target
        flags = []
        typed_name = self.template_name
        if "template-draft" in needs:
            if not isinstance(template, str) or not re.match(r"^[a-z][a-z0-9-]{0,30}$", template) or \
                    not (self.root / "ui-state" / "template-drafts" / template / "request.json").is_file():
                raise RunError(f"There's no draft of a template called '{template or ''}'.")
            flags += ["--draft", template]
        elif "update-template" in needs:
            chosen, _ = self._template(("template",), template)
            if confirm != chosen:
                raise RunError(f"Type '{chosen}' to confirm.")
            extra.update(host="all", nixos_update="true", update_template=chosen)
        elif "template" in needs or "template?" in needs:
            chosen, typed_name = self._template(needs, template)
            if chosen and playbook.endswith(".sh"):
                flags += ["--template", chosen]
            elif chosen:
                extra["template"] = chosen
        elif template is not None:
            raise RunError(f"{action} isn't for a template.")
        if "iso-remove" in needs:
            if not isinstance(iso, str) or not ISO_RE.match(iso):
                raise RunError(f"'{iso or ''}' isn't an installer ISO's name (nixos-installer-....iso).")
            extra["iso_remove"] = iso
        elif "iso" in needs or ("iso?" in needs and iso is not None):
            path = self._iso(iso)
            if "iso" in needs:
                flags += ["--upload-only", f"build/{iso}"]
            else:
                problem = self._iso_pin_problem(path, typed_name)
                if problem:
                    raise RunError(problem, 409)
                flags += ["--from-iso", f"build/{iso}"]
        elif iso is not None:
            raise RunError(f"{action} isn't for an ISO.")
        if "iso-only" in needs:
            flags.append("--iso-only")
        if "iso-clean" in needs:
            flags.append("--clean")
        if (options or {}).get("force") and (options or {}).get("rebuild"):
            raise RunError("Choose force or rebuild, not both: a rebuild never destroys the template first.")
        for name, value in (options or {}).items():
            if name not in allowed:
                raise RunError(f"'{name}' isn't an option of {action}.")
            if isinstance(allowed[name], tuple):
                var, low, high = allowed[name]
                if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                    raise RunError(f"'{name}' must be a whole number from {low} to {high}.")
                extra[var] = str(value)
                continue
            if not isinstance(value, bool):
                raise RunError(f"'{name}' must be true or false.")
            if value and allowed[name].startswith("--"):
                flags.append(allowed[name])
            elif value:
                extra[allowed[name]] = _flag(value)
        if extra.get("transit_routers") == "true":
            attached = nets.attachments(network)
            if not attached:
                raise RunError(f"{network} isn't a transit network with attachments, so it has no routers to redeploy.")
            extra["nixlab_lock_also"] = ",".join(sorted(attached))
        if "confirm-force" in needs and ((options or {}).get("force") or (options or {}).get("rebuild")) \
                and confirm != typed_name:
            raise RunError(f"Type '{typed_name}' to confirm.")
        return playbook, extra, flags

    def start(self, action, network=None, host=None, confirm=None, options=None, user=None, then=None,
              template=None, snapshot=None, iso=None, source=None):
        """then: (what, fn) to do once the run succeeds, such as deleting the
        network file after a destroy. what is recorded on the run; fn's
        result (a message) or its error is added when it's done. Lost if
        the server stops during the run."""
        if action not in self.actions:
            raise RunError(f"Unknown action '{action}'.")
        files = self.files_for(action)
        playbook, extra, flags = self.check(action, network, host, confirm, options, files, template, snapshot, iso,
                                            source)
        if files and "release" in (files.get("record") or {}):
            # Pinned explicitly: it wins over releases/selected, which may change during the run.
            extra["network_config_dir"] = str(files["dir"])
        kind = self.actions[action][3]
        with self.mutex:
            if kind:
                for name in [network] + [n for n in extra.get("nixlab_lock_also", "").split(",") if n]:
                    busy = self.locks.busy(kind, name)
                    if busy:
                        raise RunError(busy, 409)
            started = datetime.datetime.now()
            run_id = f"{started:%Y%m%d-%H%M%S}-{action}-{secrets.token_hex(3)}"
            path = self.dir / run_id
            path.mkdir()
            if playbook.endswith(".sh"):
                command = [str(self.root / playbook)] + flags
                shown = [f"./{playbook}"] + flags
            else:
                command = [self.ansible_playbook, playbook] + [a for k, v in extra.items() for a in ("-e", f"{k}={v}")]
                shown = ["ansible-playbook"] + command[1:]
            run = {
                "id": run_id, "action": action, "playbook": playbook, "network": network, "host": host,
                **({"from": source} if source else {}),
                **({"template": template} if template else {}),
                **({"snapshot": snapshot} if snapshot else {}),
                **({"iso": iso} if iso else {}),
                "user": user,
                "options": {k: v for k, v in (options or {}).items() if v},
                "command": shown,
                "started": _now(started), "finished": None, "status": "running", "rc": None, "pid": None,
                **((files or {}).get("record") or {}),
                "warnings": (files or {}).get("warnings") or [],
                **({"then": then[0]} if then else {}),
            }
            env = self._env(path, files["dir"] if files else None)
            with open(path / "output.log", "wb") as log:
                proc = subprocess.Popen(command, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            run["pid"] = proc.pid
            self._write(path, run)
            self.procs[run_id] = proc
            if then:
                self.then[run_id] = then[1]
        threading.Thread(target=self._wait, args=(run_id, path, proc), daemon=True).start()
        return run

    def _env(self, path, networks_dir=None):
        env = dict(os.environ)
        env.update(load_env_file(self.env_file, env))
        env.update({
            "NIXLAB_EVENTS_FILE": str(path / "events.jsonl"),
            # The run's own files (run_source), so the playbook reads what was checked.
            "NIXLAB_NETWORKS_DIR": str(networks_dir or self.networks.dir.resolve()),
            "NIXLAB_RUN_SOURCE": "the app",
            # Recorded where a run leaves a mark, such as a template's notes.
            "NIXLAB_UI_RUN": path.name,
            "ANSIBLE_FORCE_COLOR": "0",
            "ANSIBLE_NOCOLOR": "1",
            "PYTHONUNBUFFERED": "1",
        })
        # The playbooks' callbacks; ansible.cfg names the same folder.
        env["ANSIBLE_CALLBACK_PLUGINS"] = os.pathsep.join(
            p for p in (str(self.root / "plugins" / "callback"), os.environ.get("ANSIBLE_CALLBACK_PLUGINS")) if p)
        return env

    def _wait(self, run_id, path, proc):
        rc = proc.wait()
        # The follow-up runs before the run is marked finished, so whoever is
        # watching the run sees its outcome with the run's.
        then = self.then.pop(run_id, None)
        outcome = {}
        with self.mutex:
            cancelled = (self._read(path) or {}).get("status") == "cancelling"
        if then:
            if rc == 0 and not cancelled:
                try:
                    outcome = {"then_result": then()}
                except Exception as err:  # reported on the run, which is over either way
                    outcome = {"then_error": str(err)}
            else:
                outcome = {"then_result": "Not done, since the run didn't succeed."}
        with self.mutex:
            self.procs.pop(run_id, None)
            run = self._read(path) or {}
            cancelled = run.get("status") == "cancelling"
            run.update(rc=rc, finished=_now(),
                       status="cancelled" if cancelled else ("succeeded" if rc == 0 else "failed"), **outcome)
            if run["status"] == "failed":
                try:
                    hint = failure_hint((path / "output.log").read_text(errors="replace")[-200_000:])
                except OSError:
                    hint = None
                if hint:
                    run["hint"] = hint
            self._write(path, run)

    # Stopping

    def cancel(self, run_id):
        with self.mutex:
            proc = self.procs.get(run_id)
            path = self.path(run_id)
            if proc is None or path is None:
                raise RunError("That run isn't going.", 409)
            run = self._read(path)
            if run.get("status") == "running":
                run["status"] = "cancelling"
                self._write(path, run)
        _signal(proc, signal.SIGINT)
        threading.Thread(target=self._escalate, args=(proc,), daemon=True).start()
        return self.get(run_id)

    def _escalate(self, proc):
        for sig, wait in ((signal.SIGTERM, self.grace[0]), (signal.SIGKILL, self.grace[1])):
            try:
                proc.wait(timeout=wait)
                return
            except subprocess.TimeoutExpired:
                _signal(proc, sig)

    def stop_all(self, timeout=10):
        """Stops every run, for when the server stops."""
        procs = list(self.procs.values())
        for proc in procs:
            _signal(proc, signal.SIGINT)
        deadline = time.monotonic() + timeout
        for proc in procs:
            try:
                proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                _signal(proc, signal.SIGKILL)

    # Reading a run as it goes

    def applied_app_settings(self, host_ids):
        """{host ID: {"values", "run", "finished"}}: the application settings
        the newest run that reached each host without failing on it
        installed (docs/plans/completed/APP-SETTINGS.md; roles/nixos_base sets
        nixos_base_app_settings_change, which the run's events carry). A host
        no kept run deployed is left out: what it has isn't known here."""
        wanted, found = set(host_ids), {}
        for run in self.list():
            if not wanted - set(found):
                break
            if run.get("status") in ("running", "cancelling"):
                continue
            path = self.path(run.get("id", ""))
            if path is None:
                continue
            changes, failed = {}, set()
            try:
                lines = (path / "events.jsonl").read_text(errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "result":
                    change = event.get("app_settings")
                    if isinstance(change, dict) and change.get("host") in wanted:
                        changes[change["host"]] = change
                elif event.get("type") == "stats":
                    failed = {h for h, s in (event.get("hosts") or {}).items()
                              if s.get("failures") or s.get("unreachable")}
            for host, change in changes.items():
                # A host that failed may have been rolled back, or not
                # switched: an older run says what it has.
                if host not in found and host not in failed and run.get("status") != "cancelled":
                    found[host] = {"values": change.get("values") or {}, "lines": change.get("lines") or [],
                                   "run": run.get("id"), "finished": run.get("finished")}
        return found

    def read_from(self, run_id, output_pos=0, events_pos=0):
        """New output and events since the given byte offsets."""
        path = self.path(run_id)
        if path is None:
            return None
        output, output_pos = _read_from(path / "output.log", output_pos)
        events_text, events_pos = _read_from(path / "events.jsonl", events_pos, whole_lines=True)
        events = []
        for line in events_text.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        return {"output": output, "output_pos": output_pos, "events": events, "events_pos": events_pos,
                "run": self._read(path)}


def _read_from(path, pos, whole_lines=False):
    try:
        with open(path, "rb") as f:
            f.seek(pos)
            data = f.read(1 << 20)
    except FileNotFoundError:
        return "", pos
    if whole_lines:
        end = data.rfind(b"\n") + 1
        data = data[:end]
    return data.decode("utf-8", errors="replace"), pos + len(data)


def _signal(proc, sig):
    """Signals the run's whole process group, as Ctrl-C in a terminal does."""
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _now(when=None):
    return (when or datetime.datetime.now()).astimezone().isoformat(timespec="seconds")
