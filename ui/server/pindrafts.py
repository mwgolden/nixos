"""The daily pin check and its drafts (docs/plans/completed/NIXOS-TEMPLATES.md, 3.10).

For every template in the branch's site/templates.yaml, check() reads
GitHub's comparison of the pin with its branch (freshness.Freshness, asked
again rather than from the day's cache). When the pin is behind, it pins
the branch's head with scripts/template_pin.py, as Update pin... does, and
writes a draft:

    <drafts>/<template>.json
    {template, from: <the pin now>, to: <the new nixpkgs block>,
     compare_url, found, checked, ahead_by}

<drafts> is $NIXLAB_PIN_DRAFTS (/var/lib/nixlab/pin-drafts on the UI
machine), else ui-state/pin-drafts in the checkout. Nothing here commits,
releases or deploys, or writes in the network repository: a draft is
reviewed and saved on the Templates page.

- A newer check replaces the draft. When the branch's head is the draft's
  already, the draft is kept as it is (found stays when it was found), and
  Nix isn't asked again.
- A draft whose `from` no longer matches the template's pin in the branch
  (someone updated it another way), or whose template is gone, is dropped,
  by check() and when the drafts are read.
- A pin that's not behind has no draft.
- When GitHub can't be read, the draft (if any) is kept and the error
  reported.

Run it as python -m ui.server.pindrafts from the checkout: a daily timer on
the UI machine (nixlab-pin-check), cron on a workstation. It exits 1 when a
template couldn't be checked, so the unit shows as failed."""

import datetime
import json
import os
import pathlib
import re
import sys

from .freshness import Freshness
from .networks import Networks

DRAFTS = pathlib.Path("ui-state") / "pin-drafts"
COMPARE = "https://github.com/NixOS/nixpkgs/compare/{old}...{new}"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def _template_pin(root):
    """scripts/template_pin.py from the checkout at root."""
    scripts = str(pathlib.Path(root).resolve() / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import template_pin
    return template_pin


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


class PinDrafts:
    def __init__(self, root, templates=None, freshness=None, head=None, pin=None, now=_now,
                 directory=None, environ=os.environ):
        """templates: a function giving {name: entry} from the branch's
        site/templates.yaml. head(branch) gives the branch's head commit and
        pin(branch, rev) the nixpkgs block (template_pin's own, by default)."""
        self.root = pathlib.Path(root)
        chosen = directory or environ.get("NIXLAB_PIN_DRAFTS")
        self.dir = pathlib.Path(chosen) if chosen else self.root / DRAFTS
        self.templates = templates or self._branch_templates
        self.freshness = freshness or Freshness(root)
        self.head = head or (lambda branch: _template_pin(self.root).branch_head(branch))
        self.pin = pin or (lambda branch, rev: _template_pin(self.root).pin(branch, rev))
        self.now = now

    def _branch_templates(self):
        loaded = Networks(self.root).vars.loaded
        return (loaded.get("templates") or {}).get("templates") or {}

    def _path(self, name):
        if not NAME_RE.match(str(name)):
            raise ValueError(f"'{name}' isn't a template name.")
        return self.dir / f"{name}.json"

    def _read(self, name):
        try:
            data = json.loads(self._path(name).read_text())
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _write(self, name, draft):
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self._path(name)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(draft, indent=2, sort_keys=True) + "\n")
        tmp.replace(path)

    def remove(self, name):
        """Removes the template's draft; True if there was one."""
        try:
            self._path(name).unlink()
            return True
        except FileNotFoundError:
            return False

    @staticmethod
    def _matches(draft, entry):
        """Whether the draft was made from the pin the template has now."""
        pin = (entry or {}).get("nixpkgs") if isinstance(entry, dict) else None
        return bool(isinstance(pin, dict) and isinstance(draft.get("from"), dict)
                    and pin.get("rev") and draft["from"].get("rev") == pin.get("rev")
                    and draft["from"].get("branch") == pin.get("branch"))

    def drafts(self):
        """{name: draft} for every draft that still applies. Drafts whose
        template is gone or whose pin has changed are removed."""
        if not self.dir.is_dir():
            return {}
        templates = self.templates()
        out = {}
        for path in sorted(self.dir.glob("*.json")):
            name = path.stem
            if not NAME_RE.match(name):
                continue
            draft = self._read(name)
            if draft is None or draft.get("template") != name or not self._matches(draft, templates.get(name)):
                self.remove(name)
                continue
            out[name] = draft
        return out

    def check(self):
        """Checks every template: [{template, outcome, detail}], outcome one
        of drafted, kept, current, dropped, skipped or error."""
        templates = self.templates()
        report = []
        # Drafts for templates that are gone, or whose pin moved, go first.
        self.drafts()
        for name, entry in sorted(templates.items()):
            if not NAME_RE.match(str(name)) or not isinstance(entry, dict):
                continue
            pin = entry.get("nixpkgs") if isinstance(entry.get("nixpkgs"), dict) else {}
            branch, rev = pin.get("branch"), pin.get("rev")
            if not branch or not rev:
                report.append({"template": name, "outcome": "skipped", "detail": "It has no pin to compare."})
                continue
            compare = self.freshness.compare(branch, rev, refresh=True)
            if compare.get("error"):
                report.append({"template": name, "outcome": "error", "detail": compare["error"]})
                continue
            ahead = compare.get("ahead_by")
            if not ahead:
                dropped = self.remove(name)
                report.append({"template": name, "outcome": "dropped" if dropped else "current",
                               "detail": f"{branch} has nothing newer than {rev[:12]}."})
                continue
            try:
                head = self.head(branch)
            except Exception as err:  # noqa: BLE001 - reported, and the unit fails
                report.append({"template": name, "outcome": "error", "detail": str(err)})
                continue
            now = self.now().isoformat(timespec="seconds")
            old = self._read(name)
            if old and self._matches(old, entry) and (old.get("to") or {}).get("rev") == head:
                old.update(checked=now, ahead_by=ahead)
                self._write(name, old)
                report.append({"template": name, "outcome": "kept",
                               "detail": f"The draft to {head[:12]} is still the head of {branch}."})
                continue
            try:
                block = self.pin(branch, head)
            except Exception as err:  # noqa: BLE001 - reported, and the unit fails
                report.append({"template": name, "outcome": "error", "detail": str(err)})
                continue
            if block.get("branch") != branch or block.get("rev") != head:
                report.append({"template": name, "outcome": "error",
                               "detail": f"The pin made is {block.get('branch')} {block.get('rev')}, "
                                         f"not {branch} {head}."})
                continue
            self._write(name, {"template": name, "from": dict(pin), "to": block,
                               "compare_url": COMPARE.format(old=rev, new=block["rev"]),
                               "found": now, "checked": now, "ahead_by": ahead})
            report.append({"template": name, "outcome": "drafted",
                           "detail": f"{rev[:12]} ({pin.get('date')}) to {head[:12]} ({block.get('date')}), "
                                     f"{ahead} commits."})
        return report


def main(argv=None, out=sys.stdout, drafts=None):
    """python -m ui.server.pindrafts: checks every template once."""
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        print("usage: python -m ui.server.pindrafts   (from the checkout; drafts in $NIXLAB_PIN_DRAFTS "
              "or ui-state/pin-drafts)", file=sys.stderr)
        return 2
    drafts = drafts or PinDrafts(pathlib.Path.cwd())
    report = drafts.check()
    if not report:
        print("No templates are declared.", file=out)
    for line in report:
        print(f"{line['template']}: {line['outcome']}. {line['detail']}", file=out)
    print(f"Drafts are in {drafts.dir}. Nothing was committed.", file=out)
    return 1 if any(r["outcome"] == "error" for r in report) else 0


if __name__ == "__main__":
    sys.exit(main())
