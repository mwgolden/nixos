"""Builds roles/postgres/extensions.<release>.json from what
scripts/postgres-extensions found (docs/plans/completed/PG-EXTENSIONS.md, 3.6):

  eval.json    {version: {server, version, packages: {name: {out, version,
               unfree} or {available: false}}}}, from nix eval
  listing.txt  "<store path>\\t<extension>" per control file, from the cache

The catalogue, per major version: the server's version, contrib (the
server's own extensions) and each package's version, SQL names ("sql",
left out when the cache had no listing, as for unfree packages), and
"unfree" or "available": false when they apply.

  python3 scripts/postgres_extensions.py <release> <rev> eval.json listing.txt
"""

import json
import sys


def catalogue(release, rev, found, listing):
    controls = {}
    for line in listing.splitlines():
        path, _, name = line.partition("\t")
        # <name>--<version>.control is a secondary control file of <name>.
        if name and "--" not in name:
            controls.setdefault(path, set()).add(name)
    versions = {}
    for version, entry in sorted(found.items(), key=lambda kv: int(kv[0])):
        packages = {}
        for name, pkg in sorted(entry["packages"].items()):
            if pkg.get("available") is False:
                packages[name] = {"available": False}
                continue
            out = {"version": pkg.get("version") or ""}
            if pkg["out"] in controls:
                out["sql"] = sorted(controls[pkg["out"]])
            if pkg.get("unfree"):
                out["unfree"] = True
            packages[name] = out
        versions[version] = {"server": entry["version"], "contrib": sorted(controls.get(entry["server"], ())),
                             "packages": packages}
    return {"made_by": "scripts/postgres-extensions", "release": release, "nixpkgs": rev[:7], "versions": versions}


def main(argv):
    if len(argv) != 5:
        print(__doc__.strip().splitlines()[-1].strip(), file=sys.stderr)
        return 2
    release, rev, eval_path, listing_path = argv[1:]
    with open(eval_path) as f:
        found = json.load(f)
    with open(listing_path) as f:
        listing = f.read()
    json.dump(catalogue(release, rev, found, listing), sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
