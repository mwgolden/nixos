"""New template... on the Templates page (docs/plans/completed/NIXOS-TEMPLATES.md, 3.8
and 3.11, step 1): declaring a template for a NixOS release.

1. form(): the release branches GitHub has (nixos-YY.05 and nixos-YY.11,
   not -small or unstable), marked when the code has been checked on that
   release (roles have application settings catalogues for it, F13.4) or
   a template is declared for it already; a suggested name (nixos-YYMM)
   and VM ID (the next free one in the template range); and the build
   settings, each with the value it inherits and from where.
2. prepare(): checks the request, then writes ui-state/template-drafts/
   <name>/request.json for the run that pins the branch's head and runs
   the evaluation check against a draft of site/ (scripts/template-declare.sh).
3. save(): once that run has recorded a pin, writes the template into the
   network repository's site/templates.yaml (keeping its comments), checks
   every network file against it, and commits it. Declaring changes
   nothing in Proxmox: the template is then declared but not built.

The branch's own site files are the ones changed, as the editor changes the
branch's network files; builds use a release made from them."""

import json
import pathlib
import re
import shutil
import subprocess
import threading
import time

from . import editor
from .networks import load_filter

BRANCH_RE = re.compile(r"^nixos-([0-9]{2})\.(05|11)$")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
VM_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
VM_ID_RANGE = (9000, 9099)
NIXPKGS = "https://github.com/NixOS/nixpkgs"
DRAFTS = pathlib.Path("ui-state") / "template-drafts"


class TemplateFormError(Exception):
    def __init__(self, message, status=400, errors=()):
        super().__init__(message)
        self.status = status
        self.errors = list(errors)


def list_branches(run=subprocess.run):
    """The NixOS release branches on GitHub, newest first."""
    got = run(["git", "ls-remote", "--heads", NIXPKGS, "refs/heads/nixos-*"], capture_output=True, text=True,
              timeout=60)
    if got.returncode != 0:
        raise RuntimeError((got.stderr or "").strip() or "git ls-remote failed")
    names = {line.split("refs/heads/", 1)[1] for line in (got.stdout or "").splitlines() if "refs/heads/" in line}
    return sorted((n for n in names if BRANCH_RE.match(n)), key=_branch_key, reverse=True)


def _branch_key(branch):
    m = BRANCH_RE.match(branch)
    return (int(m.group(1)), m.group(2)) if m else (0, "")


def _pin(branch):
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))
    import template_pin
    try:
        return template_pin.pin(branch)
    except template_pin.PinError as err:
        raise TemplateFormError(str(err), 502)


class NewTemplates:
    def __init__(self, root, networks, proxmox, branches=list_branches, max_age=3600, clock=time.monotonic,
                 pin=_pin):
        self.root = pathlib.Path(root)
        self.networks = networks  # the branch's files, as the editor has them
        self.proxmox = proxmox
        self.branches = branches
        self.max_age = max_age
        self.clock = clock
        self.mutex = threading.Lock()
        self.cached = None
        self.tpl = load_filter(self.root, "nixos_templates")
        self.pin = pin
        self.pending_pins = {}  # template -> the nixpkgs block Update pin... made, until saved

    # The form

    def releases(self):
        """{branches: [{branch, release, checked, declared}], error}, cached."""
        with self.mutex:
            now = self.clock()
            if self.cached is None or now - self.cached[0] > self.max_age:
                try:
                    found, error = self.branches(), None
                except Exception as err:  # noqa: BLE001 - shown on the form
                    found, error = [], f"Couldn't list the NixOS branches on GitHub: {err}"
                if not error or self.cached is None:
                    self.cached = (now, found, error)
            _, found, error = self.cached
        declared = {}
        for name, t in (self._templates().get("templates") or {}).items():
            declared.setdefault(str((t or {}).get("release") or ""), []).append(name)
        checked = {p.name.split(".", 1)[1].rsplit(".json", 1)[0]
                   for p in self.root.glob("roles/*/app-settings-keys.*.json")}
        out = []
        for branch in found:
            release = branch[len("nixos-"):]
            out.append({"branch": branch, "release": release, "checked": release in checked,
                        "declared": sorted(declared.get(release, []))})
        return {"branches": out, "error": error}

    def _templates(self):
        return self.networks.vars.loaded.get("templates") or {}

    def _used_ids(self):
        """VM IDs taken: templates', hosts' and Proxmox's (None if unknown)."""
        ids = {int(t["vm_id"]) for t in (self._templates().get("templates") or {}).values()
               if isinstance(t, dict) and isinstance(t.get("vm_id"), int)}
        for config in self.networks._configs().values():
            for host in config.get("hosts") or []:
                if isinstance(host, dict) and isinstance(host.get("vm_id"), int):
                    ids.add(host["vm_id"])
        state = self.proxmox.vms()
        proxmox = {v["vmid"] for v in state["vms"]} if state["available"] else None
        return ids, proxmox

    def suggest_vm_id(self):
        ids, proxmox = self._used_ids()
        taken = ids | (proxmox or set())
        low, high = VM_ID_RANGE
        start = max([i for i in taken if low <= i <= high], default=low - 1) + 1
        for vmid in list(range(start, high + 1)) + list(range(low, start)):
            if vmid not in taken:
                return vmid
        return None

    def form(self):
        values = self.networks.vars.loaded.get("values") or {}
        sources = self.networks.vars.loaded.get("sources") or {}
        names = sorted((self._templates().get("templates") or {}))
        return {
            **self.releases(),
            "templates": names,
            "vm_id_range": list(VM_ID_RANGE),
            "vm_id": self.suggest_vm_id(),
            "build": {k: {"value": values.get(k), "from": sources.get(k) or "default"} for k in self.tpl.BUILD_KEYS},
            "drafts": [self.draft(p.name) for p in sorted((self.root / DRAFTS).glob("*")) if p.is_dir()],
        }

    # The draft

    def entry(self, request):
        """The site/templates.yaml entry a request asks for, without its pin,
        after checking it. Raises TemplateFormError."""
        name = str(request.get("name") or "")
        branch = str(request.get("branch") or "")
        problems = []
        if not NAME_RE.match(name):
            problems.append(f"'{name}' isn't a name: lowercase letters, digits and '-', starting with a letter.")
        if name in (self._templates().get("templates") or {}):
            problems.append(f"There is a template called {name} already.")
        if not BRANCH_RE.match(branch):
            problems.append(f"'{branch}' isn't a NixOS release branch (nixos-YY.05 or nixos-YY.11).")
        vm_id = request.get("vm_id")
        low, high = VM_ID_RANGE
        ids, proxmox = self._used_ids()
        if isinstance(vm_id, bool) or not isinstance(vm_id, int) or not low <= vm_id <= high:
            problems.append(f"The VM ID must be a whole number from {low} to {high}, the template range.")
        elif vm_id in ids:
            problems.append(f"VM ID {vm_id} is a host's or another template's.")
        elif proxmox is None:
            problems.append("Proxmox can't be read, so whether the VM ID is free isn't known.")
        elif vm_id in proxmox:
            problems.append(f"Proxmox has a VM {vm_id} already.")
        vm_name = request.get("vm_name") or None
        if vm_name is not None and not VM_NAME_RE.match(str(vm_name)):
            problems.append(f"'{vm_name}' isn't a VM name.")
        build = {}
        for key, value in (request.get("build") or {}).items():
            if key not in self.tpl.BUILD_KEYS:
                problems.append(f"'{key}' isn't a build setting.")
            elif value not in (None, ""):
                build[key] = value
        if problems:
            raise TemplateFormError("The new template isn't right yet.", errors=problems)
        entry = {"release": branch[len("nixos-"):], "vm_id": vm_id}
        if vm_name and vm_name != name:
            entry["vm_name"] = vm_name
        entry.update(build)
        return name, branch, entry

    def prepare(self, request):
        """Checks a request and writes its draft for the check run. Returns
        the template's name. Raises TemplateFormError."""
        name, branch, entry = self.entry(request)
        folder = self.root / DRAFTS / name
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        (folder / "request.json").write_text(json.dumps(
            {"name": name, "branch": branch, "entry": entry, "site_from": str(self.networks.dir.resolve()),
             "form": request}, indent=2))
        return name

    def draft(self, name):
        """{name, request, result}: a draft and its check's result, if any."""
        if not NAME_RE.match(name or ""):
            return None
        folder = self.root / DRAFTS / name

        def read(file):
            try:
                return json.loads((folder / file).read_text())
            except (OSError, ValueError):
                return None

        request = read("request.json")
        return None if request is None else {"name": name, "request": request, "result": read("result.json")}

    def discard(self, name):
        if NAME_RE.match(name or ""):
            shutil.rmtree(self.root / DRAFTS / name, ignore_errors=True)

    # Saving

    def saved_text(self, name):
        """(path, new text of site/templates.yaml) with the draft's template
        in it. Raises TemplateFormError."""
        found = self.draft(name)
        if found is None:
            raise TemplateFormError(f"There's no draft of {name}. Start again with New template….", 404)
        if not found["result"]:
            raise TemplateFormError(f"{name} hasn't been pinned and checked yet: run the check first.", 409)
        if found["result"]["entry"].get("release") != found["request"]["entry"].get("release"):
            raise TemplateFormError("The check was for another release. Run it again.", 409)
        # Checked again: the files or Proxmox may have changed since.
        self.entry(found["request"].get("form") or {})
        path = self.networks.dir / "site" / "templates.yaml"
        old = path.read_text() if path.exists() else ""
        try:
            new = editor.apply(old or "templates: {}\n", [{"op": "set", "path": ["templates", name],
                                                           "value": found["result"]["entry"]}])
        except editor.EditError as err:
            raise TemplateFormError(f"site/templates.yaml can't be changed: {err}", 409)
        return path, old, new

    # Editing a declared template (F15.7)

    FIXED = {
        "release": "A template's release can't be changed: hosts and their stateVersion refer to it. Declare a new "
                   "template for the other release with New template….",
        "vm_id": "A template's VM ID isn't changed here: its VM and its hosts' records use it.",
        "nixpkgs": "The pin is changed with Update pin…, which checks the new one.",
        "vm_name": "The template VM's name isn't changed here.",
    }

    def edit_text(self, name, build):
        """(path, old, new text of site/templates.yaml) with name's build
        settings changed: a value sets one, None or "" puts it back to what
        it inherits. Only build settings: a change applies to the
        template's next build. Raises TemplateFormError."""
        if name not in (self._templates().get("templates") or {}):
            raise TemplateFormError(f"There is no template '{name}' in the branch's site/templates.yaml.", 404)
        problems = []
        changes = []
        for key, value in (build or {}).items():
            if key in self.FIXED:
                problems.append(self.FIXED[key])
            elif key not in self.tpl.BUILD_KEYS:
                problems.append(f"'{key}' isn't a build setting.")
            elif value in (None, ""):
                changes.append({"op": "delete", "path": ["templates", name, key]})
            else:
                changes.append({"op": "set", "path": ["templates", name, key], "value": value})
        if problems:
            raise TemplateFormError(f"{name} wasn't changed.", errors=problems)
        path = self.networks.dir / "site" / "templates.yaml"
        old = path.read_text()
        try:
            new = editor.apply(old, changes)
        except editor.EditError as err:
            raise TemplateFormError(f"site/templates.yaml can't be changed: {err}", 409)
        return path, old, new

    # Update pin... (F15.9)

    def new_pin(self, name):
        """Pins the head of the template's branch: {old, new, compare_url,
        unchanged}. Kept until saved. Raises TemplateFormError."""
        entry = (self._templates().get("templates") or {}).get(name)
        if not isinstance(entry, dict):
            raise TemplateFormError(f"There is no template '{name}' in the branch's site/templates.yaml.", 404)
        old = dict(entry.get("nixpkgs") or {})
        branch = old.get("branch") or f"nixos-{entry.get('release')}"
        block = self.pin(branch)
        if block.get("branch") != branch:
            raise TemplateFormError(f"The pin is for {block.get('branch')}, not {branch}.", 502)
        self.pending_pins[name] = block
        return {"old": old, "new": block, "unchanged": block.get("rev") == old.get("rev"),
                "compare_url": f"https://github.com/NixOS/nixpkgs/compare/{old.get('rev')}...{block.get('rev')}"
                if old.get("rev") else None}

    def draft_pin(self, name, draft):
        """Review on the daily check's draft (pindrafts.PinDrafts): its pin,
        kept until saved as new_pin's is, without asking Nix again. The
        draft is one that still applies. Raises TemplateFormError."""
        entry = (self._templates().get("templates") or {}).get(name)
        if not isinstance(entry, dict):
            raise TemplateFormError(f"There is no template '{name}' in the branch's site/templates.yaml.", 404)
        if not isinstance(draft, dict):
            raise TemplateFormError(f"There's no pin draft for {name}: the daily check found nothing newer, "
                                    "or the pin has changed since. Use Update pin... instead.", 404)
        old = dict(entry.get("nixpkgs") or {})
        branch = old.get("branch") or f"nixos-{entry.get('release')}"
        to = draft.get("to") if isinstance(draft.get("to"), dict) else {}
        try:
            block = {k: str(to[k]) for k in ("branch", "rev", "narHash", "date")}
        except KeyError:
            raise TemplateFormError(f"{name}'s pin draft has no whole pin. Dismiss it, or use Update pin...", 409) \
                from None
        if block["branch"] != branch or not re.match(r"^[0-9a-f]{40}$", block["rev"]):
            raise TemplateFormError(f"{name}'s pin draft isn't a commit on {branch}. Dismiss it, or use Update pin...",
                                    409)
        self.pending_pins[name] = block
        return {"old": old, "new": block, "unchanged": block["rev"] == old.get("rev"),
                "compare_url": f"https://github.com/NixOS/nixpkgs/compare/{old.get('rev')}...{block['rev']}"
                if old.get("rev") else None,
                "draft": {k: draft.get(k) for k in ("found", "checked", "ahead_by")}}

    def pin_text(self, name):
        """(path, old, new text of site/templates.yaml, block) with the pin
        new_pin made. Raises TemplateFormError."""
        block = self.pending_pins.get(name)
        if block is None:
            raise TemplateFormError(f"There's no new pin for {name}: pin it again.", 409)
        entry = (self._templates().get("templates") or {}).get(name)
        if not isinstance(entry, dict):
            raise TemplateFormError(f"There is no template '{name}' in the branch's site/templates.yaml.", 404)
        if (entry.get("nixpkgs") or {}).get("rev") == block["rev"]:
            raise TemplateFormError(f"{name} is pinned to {block['rev'][:12]} already.", 409)
        path = self.networks.dir / "site" / "templates.yaml"
        old = path.read_text()
        new = editor.apply(old, [{"op": "set", "path": ["templates", name, "nixpkgs"], "value": block}])
        return path, old, new, block

    def check_saved(self, new):
        """The problems every network file would have with new as site/templates.yaml."""
        site = self.networks.dir / "site"
        texts = {n: self.networks.read_text(n) for n in self.networks.names()}
        site_texts = {f: (site / f).read_text() for f in ("proxmox.yaml",) if (site / f).exists()}
        site_texts["templates.yaml"] = new
        _, parse_errors, errors, _ = self.networks._check(texts, None, site_texts)
        return list(parse_errors.values()) + errors
