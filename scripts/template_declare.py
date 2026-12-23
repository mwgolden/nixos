"""The check before a new template is declared (docs/plans/completed/NIXOS-TEMPLATES.md,
3.11, step 1), for the web UI's New template...: pins the release branch's
head, writes a draft of site/ with the template in it, and runs the
evaluation check (scripts/check-eval.sh) against that draft. Nothing is
committed and nothing in Proxmox changes; the UI saves the template
afterwards, if the person chooses to.

    scripts/template-declare.sh --draft <name>

The draft is ui-state/template-drafts/<name>/: request.json, which the UI
writes ({name, branch, entry, site_from}), site/ (the draft), and
result.json, written here ({pin, eval_ok, checked, run}). Exits 0 when the
pin was made and every type evaluates, 1 when some type doesn't (the pin
is still recorded: a release the code hasn't been tested on may be
declared with its failures listed), 2 when there's no pin."""

import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import template_pin  # noqa: E402

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
DRAFTS = pathlib.Path("ui-state") / "template-drafts"


def draft_dir(root, name):
    if not NAME_RE.match(name or ""):
        raise ValueError(f"'{name}' isn't a template name.")
    return pathlib.Path(root) / DRAFTS / name


def write_site(folder, site_from, name, entry):
    """folder/site/: a copy of site_from/site/ with templates.yaml declaring
    name as entry."""
    site = pathlib.Path(folder) / "site"
    shutil.rmtree(site, ignore_errors=True)
    shutil.copytree(pathlib.Path(site_from) / "site", site)
    path = site / "templates.yaml"
    data = (yaml.safe_load(path.read_text()) if path.exists() else None) or {}
    data.setdefault("templates", {})
    if not isinstance(data["templates"], dict):
        data["templates"] = {}
    data["templates"][name] = entry
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return site


RESULT_RE = re.compile(r"^(ok|FAILED)\s+(\S+)")


def stream(argv, cwd, env, out):
    """Runs argv, copying its output to out as it comes. (rc, output)."""
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    for line in proc.stdout:
        out.write(line)
        out.flush()
        lines.append(line)
    return proc.wait(), "".join(lines)


def type_results(output):
    """{"ok": [types], "failed": [types]} from check-eval.sh's lines."""
    found = {"ok": [], "failed": []}
    for line in output.splitlines():
        m = RESULT_RE.match(line)
        if m:
            found["ok" if m.group(1) == "ok" else "failed"].append(m.group(2))
    return {k: sorted(set(v)) for k, v in found.items()}


def main(argv, root=ROOT, pin=template_pin.pin, run=stream, environ=os.environ, out=sys.stdout):
    if len(argv) != 3 or argv[1] != "--draft":
        print("usage: scripts/template-declare.sh --draft <name>", file=sys.stderr)
        return 2
    folder = draft_dir(root, argv[2])
    request = json.loads((folder / "request.json").read_text())
    name, branch = request["name"], request["branch"]
    (folder / "result.json").unlink(missing_ok=True)
    print(f"==> Pinning {name} to the head of {branch}", file=out, flush=True)
    try:
        block = pin(branch)
    except template_pin.PinError as err:
        print(f"error: {err}", file=out, flush=True)
        return 2
    print(f"==> {block['rev']} ({block['date']}), {block['narHash']}", file=out, flush=True)
    entry = {**request["entry"], "nixpkgs": block}
    write_site(folder, request["site_from"], name, entry)
    print(f"==> Checking that every host type evaluates on {name}", file=out, flush=True)
    rc, output = run([str(pathlib.Path(root) / "scripts" / "check-eval.sh"), "--template", name, "--site", str(folder)],
                     cwd=root, env=dict(environ), out=out)
    types = type_results(output)
    result = {"pin": block, "entry": entry, "eval_ok": rc == 0, "types_ok": types["ok"], "types_failed": types["failed"],
              "checked": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
              "run": environ.get("NIXLAB_UI_RUN", "terminal")}
    (folder / "result.json").write_text(json.dumps(result, indent=2))
    failed = f": {', '.join(types['failed'])}" if types["failed"] else ""
    print(f"==> {'Every host type evaluates' if result['eval_ok'] else 'Some host types do not evaluate'} on {name}{failed}. "
          "Nothing is saved until you save it on the Templates page.", file=out, flush=True)
    return 0 if result["eval_ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
