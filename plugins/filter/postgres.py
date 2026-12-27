"""What a postgres host's extensions need (docs/plans/PG-EXTENSIONS.md).
Used by roles/postgres and its tests.

postgres_preload gives shared_preload_libraries: the libraries the
host's extensions need (roles/postgres/extensions.yml), then any its
application settings list, each once, with a first: library ahead of all.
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


class FilterModule:
    def filters(self):
        return {"postgres_preload": postgres_preload}
