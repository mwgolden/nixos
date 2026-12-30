"""What a postgres host's extensions need (docs/plans/completed/PG-EXTENSIONS.md).
Used by roles/postgres and its tests.

postgres_preload gives shared_preload_libraries: the libraries the
host's extensions need (roles/postgres/extensions.yml), then any its
application settings list, each once, with a first: library ahead of all.

postgres_removed_packages and postgres_removal_problems are the guard
that stops a deploy taking out a package whose extensions a database
still has (3.5).
"""

import pathlib

ROLE_DIR = pathlib.Path(__file__).resolve().parents[2] / "roles" / "postgres"
_SPEC = []


def preload_spec():
    """roles/postgres/extensions.yml, read once."""
    if not _SPEC:
        import yaml
        _SPEC.append(yaml.safe_load((ROLE_DIR / "extensions.yml").read_text()) or {})
    return _SPEC[0]


def _split(value):
    """A shared_preload_libraries value, as application settings may give
    it: a comma-separated string or a list."""
    if isinstance(value, str):
        return [v.strip().strip("'\"") for v in value.split(",") if v.strip().strip("'\"")]
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def _strings(value):
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def postgres_preload(settings, app_settings=None, spec=None):
    """The shared_preload_libraries list for a host: [] when its
    extensions need none, so the application settings' value (if any)
    stands alone."""
    spec = spec if spec is not None else preload_spec()
    settings = settings or {}
    packages, contrib = spec.get("packages") or {}, spec.get("contrib") or {}
    needed = [packages[n] for n in _strings(settings.get("extensions")) if n in packages]
    for create in settings.get("create_extensions") or []:
        if isinstance(create, dict):
            needed += [contrib[n] for n in _strings(create.get("extensions")) if n in contrib]
    if not needed:
        return []
    first = [e["library"] for e in needed if e.get("first")]
    rest = [e["library"] for e in needed if not e.get("first")]
    out = []
    for library in first + rest + _split((app_settings or {}).get("shared_preload_libraries")):
        if library not in out:
            out.append(library)
    # A first: library typed by hand after others still goes first.
    firsts = [lib for lib in out if lib in first]
    return firsts + [lib for lib in out if lib not in firsts]


def postgres_removed_packages(installed, listed, version):
    """{package: store path} of the packages installed now (the VM's
    /etc/nixlab/postgres-extensions.json, as {version, packages}) that
    listed no longer has. {} when the major version changes, since the new
    version starts an empty data directory."""
    installed = installed if isinstance(installed, dict) else {}
    if str(installed.get("version", "")) != str(version):
        return {}
    listed = set(listed or [])
    return {name: path for name, path in sorted((installed.get("packages") or {}).items()) if name not in listed}


def postgres_extension_names(control_files):
    """SQL extension names from control file paths, leaving out the
    secondary <name>--<version>.control files."""
    names = []
    for path in control_files or []:
        base = str(path).rsplit("/", 1)[-1]
        if base.endswith(".control") and "--" not in base:
            names.append(base[:-len(".control")])
    return sorted(set(names))


def postgres_removal_problems(provided, created):
    """Messages for each extension a removed package provides that a
    database still has. provided: {package: [SQL names]}; created:
    {database: [extension names]}."""
    problems = []
    for package, names in sorted((provided or {}).items()):
        for database, there in sorted((created or {}).items()):
            for name in sorted(set(names) & set(there or [])):
                problems.append(f"{name} (package {package}) is still created in {database}; DROP EXTENSION it "
                                f"there first, or keep {package} in settings.extensions.")
    return problems


class FilterModule:
    def filters(self):
        return {"postgres_preload": postgres_preload, "postgres_removed_packages": postgres_removed_packages,
                "postgres_extension_names": postgres_extension_names,
                "postgres_removal_problems": postgres_removal_problems}
