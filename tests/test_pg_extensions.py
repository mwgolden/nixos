"""Tests for PostgreSQL extensions on postgres hosts
(docs/plans/completed/PG-EXTENSIONS.md): settings.extensions, settings.create_extensions,
preloading, unfree packages, the catalogue checks and the removal guard.

    .venv/bin/python -m unittest discover -s tests
"""

import copy
import json
import pathlib
import sys
import unittest

import jinja2

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc
from site_fixture import TEMPLATES

sys.path.insert(0, str(pathlib.Path(ROOT) / "plugins" / "filter"))
import postgres as postgres_filter  # noqa: E402

sys.path.insert(0, str(pathlib.Path(ROOT) / "scripts"))
import postgres_extensions as catalogue_script  # noqa: E402

JINJA_DIR = pathlib.Path(ROOT) / "roles" / "postgres" / "templates"


def render(name, **values):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(JINJA_DIR)), trim_blocks=True,
                             keep_trailing_newline=True)
    env.filters["to_json"] = json.dumps
    return env.get_template(name).render(**values)


def postgres_nix(**values):
    base = {"postgres_version": 17, "postgres_port": 5432, "postgres_allowed_networks": ["10.1.0.0/24"],
            "postgres_extensions": [], "postgres_preload_libraries": []}
    return render("postgres.nix.j2", **{**base, **values})


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def settings(self, **values):
        host = next(h for h in self.configs["lab"]["hosts"] if h["name"] == "postgres")
        host.setdefault("settings", {}).update(values)
        return host["settings"]

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def assertError(self, text):
        found = self.errors()
        self.assertTrue(any(text in e for e in found), f"no error with {text!r} in {found}")

    def assertNoErrorWith(self, text):
        found = self.errors()
        self.assertFalse(any(text in e for e in found), f"an error with {text!r} in {found}")


class Install(Base):
    """E1.1: settings.extensions builds packages into the server."""

    def test_none(self):
        self.assertIn("extensions = ps: [ ];", postgres_nix())

    def test_quoted(self):
        text = postgres_nix(postgres_extensions=["postgis", "pgsql-http"])
        self.assertIn('extensions = ps: [ ps."postgis" ps."pgsql-http" ];', text)

    def test_valid(self):
        self.settings(extensions=["postgis", "pgvector", "h3-pg"])
        self.assertNoErrorWith("settings.extensions")
        self.assertFalse([w for w in self.warnings() if "settings.extensions" in w])

    def test_not_a_list(self):
        self.settings(extensions="postgis")
        self.assertError("settings.extensions must be a list of package names")

    def test_bad_name(self):
        self.settings(extensions=['postgis"; evil = "'])
        self.assertError("isn't a package name")

    def test_twice(self):
        self.settings(extensions=["pgvector", "pgvector"])
        self.assertError("settings.extensions lists pgvector twice.")

    def test_schema_default(self):
        prop = nc.settings_schema("postgres")["properties"]["extensions"]
        self.assertEqual(prop["default"], [])


class Create(Base):
    """E1.2: settings.create_extensions runs CREATE EXTENSION per database."""

    def test_sql(self):
        text = render("extensions.sql.j2", names=["vector", "uuid-ossp"], schema="")
        self.assertEqual(text.strip().splitlines(), ['CREATE EXTENSION IF NOT EXISTS "vector" CASCADE;',
                                                     'CREATE EXTENSION IF NOT EXISTS "uuid-ossp" CASCADE;'])

    def test_sql_schema(self):
        text = render("extensions.sql.j2", names=["pg_cron"], schema="cron")
        self.assertIn('CREATE EXTENSION IF NOT EXISTS "pg_cron" SCHEMA "cron" CASCADE;', text)

    def test_valid(self):
        self.settings(extensions=["pgvector", "pg_cron"],
                      create_extensions=[{"extensions": ["vector", "pg_stat_statements"]},
                                         {"database": "other", "extensions": ["pg_cron"], "schema": "cron"}])
        self.assertNoErrorWith("create_extensions")
        self.assertFalse([w for w in self.warnings() if "create_extensions" in w])

    def test_database_defaults_to_users_database(self):
        settings = self.settings(create_extensions=[{"extensions": ["vector"]}])
        settings.pop("users_database")
        settings.pop("users", None)
        settings.pop("schemas", None)
        self.assertError("settings.create_extensions[0] names no database, and there's no settings.users_database")

    def test_shapes(self):
        self.settings(create_extensions=["vector"])
        self.assertError("settings.create_extensions[0] must be a mapping")
        self.settings(create_extensions="vector")
        self.assertError("settings.create_extensions must be a list")

    def test_entry_problems(self):
        self.settings(create_extensions=[{"extensions": [], "tables": 1},
                                         {"extensions": ["bad name"], "schema": "Cron", "database": "a;b"}])
        for text in ("[0] takes database, extensions and schema, not tables.",
                     "[0].extensions must list one or more extension names",
                     "[1].extensions: 'bad name' isn't an extension name",
                     "[1].schema: 'Cron' isn't a schema name",
                     "[1].database: 'a;b' isn't a database name"):
            self.assertError(text)

    def test_twice(self):
        self.settings(create_extensions=[{"extensions": ["vector"]}, {"database": "Adventureworks", "extensions": ["vector"]}])
        self.assertError("lists vector twice for database Adventureworks.")


class Preload(unittest.TestCase):
    """E1.3: shared_preload_libraries for the extensions that need it."""

    preload = staticmethod(postgres_filter.postgres_preload)

    def test_none_needed(self):
        self.assertEqual(self.preload({"extensions": ["pgvector"]}), [])
        # The application settings' value then stands alone.
        self.assertEqual(self.preload({"extensions": ["pgvector"]}, {"shared_preload_libraries": "auto_explain"}), [])

    def test_packages_and_contrib(self):
        settings = {"extensions": ["pgvector", "pg_cron", "timescaledb"],
                    "create_extensions": [{"extensions": ["vector", "pg_stat_statements"]}]}
        self.assertEqual(self.preload(settings), ["pg_cron", "timescaledb", "pg_stat_statements"])

    def test_contrib_only(self):
        self.assertEqual(self.preload({"create_extensions": [{"extensions": ["pg_stat_statements"]}]}),
                         ["pg_stat_statements"])

    def test_union_with_app_settings(self):
        app = {"shared_preload_libraries": "auto_explain, 'pg_cron'"}
        self.assertEqual(self.preload({"extensions": ["pg_cron"]}, app), ["pg_cron", "auto_explain"])
        self.assertEqual(self.preload({"extensions": ["pg_cron"]}, {"shared_preload_libraries": ["pg_hint_plan"]}),
                         ["pg_cron", "pg_hint_plan"])

    def test_first(self):
        app = {"shared_preload_libraries": "auto_explain,citus"}
        self.assertEqual(self.preload({"extensions": ["pg_cron", "citus"]}, app), ["citus", "pg_cron", "auto_explain"])

    def test_bad_shapes_ignored(self):
        # Checks report these; the filter just mustn't fail.
        self.assertEqual(self.preload({"extensions": [{"x": 1}], "create_extensions": ["x", {"extensions": "y"}]}), [])

    def test_rendered(self):
        text = postgres_nix(postgres_preload_libraries=["citus", "pg_cron"])
        self.assertIn('settings.shared_preload_libraries = lib.mkOverride 40 "citus,pg_cron";', text)
        self.assertIn("{ lib, pkgs, ... }:", text)
        self.assertNotIn("shared_preload_libraries", postgres_nix())

    def test_spec_libraries(self):
        spec = postgres_filter.preload_spec()
        for section in ("packages", "contrib"):
            for name, entry in spec[section].items():
                self.assertTrue(entry.get("library"), name)
                self.assertLessEqual(set(entry), {"library", "first"}, name)


class Unfree(unittest.TestCase):
    """E1.4: the listed packages, and only those, may be unfree."""

    def test_predicate(self):
        text = postgres_nix(postgres_version=16, postgres_extensions=["timescaledb", "pgvector"])
        self.assertIn("nixpkgs.config.allowUnfreePredicate = pkg:", text)
        self.assertIn('(map (name: lib.getName pkgs.postgresql_16.pkgs.${name}) [ "timescaledb" "pgvector" ]);', text)

    def test_none_without_extensions(self):
        self.assertNotIn("allowUnfree", postgres_nix())

    def test_nothing_else_allows_unfree(self):
        # The predicate is the only unfree switch on a postgres VM, so a
        # second definition elsewhere would clash with it.
        for path in [pathlib.Path(ROOT) / "modules" / "common.nix",
                     pathlib.Path(ROOT) / "roles" / "postgres" / "files" / "configuration.nix"]:
            self.assertNotIn("allowUnfree", path.read_text(), path)


class Catalogue(unittest.TestCase):
    """E2.1: scripts/postgres-extensions and the catalogues it made."""

    def test_assembly(self):
        found = {"17": {"server": "/nix/store/a-postgresql-17.11", "version": "17.11", "packages": {
            "pgvector": {"out": "/nix/store/b-pgvector", "version": "0.8.2", "unfree": False},
            "timescaledb": {"out": "/nix/store/c-timescaledb", "version": "2.27.1", "unfree": True},
            "citus": {"available": False}}}}
        listing = ("/nix/store/a-postgresql-17.11\tpgcrypto\n/nix/store/a-postgresql-17.11\tplpgsql\n"
                   "/nix/store/b-pgvector\tvector\n/nix/store/b-pgvector\tvector--0.8.2\n")
        out = catalogue_script.catalogue("26.05", "cf9d2fb3e50f", found, listing)
        self.assertEqual(out["nixpkgs"], "cf9d2fb")
        self.assertEqual(out["versions"]["17"], {
            "server": "17.11", "contrib": ["pgcrypto", "plpgsql"],
            "packages": {"citus": {"available": False}, "pgvector": {"sql": ["vector"], "version": "0.8.2"},
                         "timescaledb": {"unfree": True, "version": "2.27.1"}}})

    def test_committed(self):
        found = sorted((pathlib.Path(ROOT) / "roles" / "postgres").glob("extensions.*.json"))
        self.assertTrue(found)
        versions = {str(v) for v in nc.settings_schema("postgres")["properties"]["version"]["enum"]}
        for path in found:
            data = json.loads(path.read_text())
            self.assertEqual(path.name, f"extensions.{data['release']}.json")
            self.assertEqual(set(data["versions"]), versions, path.name)
            seventeen = data["versions"]["17"]
            self.assertIn("pg_stat_statements", seventeen["contrib"])
            self.assertEqual(seventeen["packages"]["pgvector"]["sql"], ["vector"])
            # Every package extensions.yml preloads is one nixpkgs has.
            for name in postgres_filter.preload_spec()["packages"]:
                self.assertIn(name, seventeen["packages"], f"{path.name}: {name}")
            for name in postgres_filter.preload_spec()["contrib"]:
                self.assertIn(name, seventeen["contrib"], f"{path.name}: {name}")


class CatalogueChecks(Base):
    """E2.2: names checked against the host's release and major version."""

    release = "26.05"

    def warnings(self, release=None):
        templates = copy.deepcopy(TEMPLATES)
        templates["templates"]["nixos-2605"]["release"] = release or self.release
        return [w for w in nc.network_config_warnings(self.files, templates, TEMPLATE_IP)
                if "extensions" in w]

    def assertOnly(self, *texts, release=None):
        found = self.warnings(release)
        self.assertEqual(len(found), len(texts), found)
        for text, warning in zip(texts, found):
            self.assertIn(text, warning)

    def test_clean(self):
        self.settings(extensions=["postgis", "pgvector", "pg_cron"],
                      create_extensions=[{"extensions": ["vector", "postgis_topology", "pg_stat_statements"]}])
        self.assertOnly()

    def test_unknown_package(self):
        self.settings(extensions=["pgvectr"])
        self.assertOnly("settings.extensions: pgvectr isn't a PostgreSQL 17 extension package in NixOS 26.05's "
                        "nixpkgs, so the build would fail. Did you mean pgvector?")

    def test_sql_name_as_package(self):
        self.settings(extensions=["vector"])
        self.assertOnly("vector is the SQL name; the package is pgvector.")

    def test_other_version(self):
        self.settings(version=18, extensions=["citus"])
        self.assertOnly("citus is broken or unavailable for PostgreSQL 18 in NixOS 26.05's nixpkgs")

    def test_unfree(self):
        self.settings(extensions=["timescaledb"], create_extensions=[{"extensions": ["timescaledb", "nope"]}])
        # timescaledb's SQL names are unknown (not in the cache), so nothing
        # is said about create_extensions.
        self.assertOnly("settings.extensions: timescaledb is under a licence nixpkgs marks unfree")

    def test_create_needs_package(self):
        self.settings(create_extensions=[{"extensions": ["vector"]}])
        self.assertOnly("settings.create_extensions: vector comes from package pgvector, which settings.extensions "
                        "doesn't list.")

    def test_create_unknown(self):
        self.settings(extensions=["pgvector"], create_extensions=[{"extensions": ["vectr"]}])
        self.assertOnly("settings.create_extensions: vectr isn't contrib in PostgreSQL 17, and no package in "
                        "settings.extensions provides it")

    def test_release_without_catalogue(self):
        self.settings(extensions=["pgvector"])
        newest = max(["26.05", "26.11"], key=nc._release_key)
        self.assertOnly(f"there's no catalogue of PostgreSQL extensions for release 35.05 yet, so the extensions "
                        f"were checked against release {newest}'s. Make one with scripts/postgres-extensions "
                        "--template <a 35.05 template>.", release="35.05")

    def test_lookup(self):
        catalogue, release, exact = nc.pg_extensions_catalogue("26.05")
        self.assertEqual((catalogue["release"], release, exact), ("26.05", "26.05", True))
        self.assertFalse(nc.pg_extensions_catalogue("35.05")[2])


class RemovalGuard(unittest.TestCase):
    """E2.3: a package taken out while a database still has its extensions."""

    def test_record_rendered(self):
        text = postgres_nix(postgres_extensions=["pgvector", "pgsql-http"])
        self.assertIn('environment.etc."nixlab/postgres-extensions.json".text = builtins.toJSON {', text)
        self.assertIn('packages = lib.genAttrs [ "pgvector" "pgsql-http" ]', text)
        self.assertIn('(name: "${pkgs.postgresql_17.pkgs.${name}}");', text)
        # Written with none too, so the next deploy knows nothing was installed.
        self.assertIn("packages = lib.genAttrs [ ]", postgres_nix())

    def test_removed(self):
        installed = {"version": 17, "packages": {"pgvector": "/nix/store/a-pgvector", "postgis": "/nix/store/b"}}
        removed = postgres_filter.postgres_removed_packages
        self.assertEqual(removed(installed, ["postgis"], 17), {"pgvector": "/nix/store/a-pgvector"})
        self.assertEqual(removed(installed, ["postgis", "pgvector"], "17"), {})
        # A new major version starts an empty data directory.
        self.assertEqual(removed(installed, [], 18), {})
        self.assertEqual(removed({}, [], 17), {})

    def test_names(self):
        self.assertEqual(postgres_filter.postgres_extension_names(
            ["/s/share/postgresql/extension/postgis.control", "/s/share/postgresql/extension/postgis--3.6.control",
             "/s/share/postgresql/extension/postgis_topology.control"]), ["postgis", "postgis_topology"])

    def test_problems(self):
        problems = postgres_filter.postgres_removal_problems(
            {"pgvector": ["vector"], "postgis": ["postgis", "postgis_topology"]},
            {"app": ["plpgsql", "vector"], "gis": ["postgis"], "other": ["plpgsql"]})
        self.assertEqual(problems, [
            "vector (package pgvector) is still created in app; DROP EXTENSION it there first, or keep pgvector "
            "in settings.extensions.",
            "postgis (package postgis) is still created in gis; DROP EXTENSION it there first, or keep postgis "
            "in settings.extensions."])
        self.assertEqual(postgres_filter.postgres_removal_problems({"pgvector": ["vector"]}, {"app": []}), [])

    def test_runs_before_the_switch(self):
        text = (pathlib.Path(ROOT) / "roles" / "postgres" / "tasks" / "configure.yml").read_text()
        self.assertLess(text.index("extensions-guard.yml"), text.index("Install PostgreSQL settings"))
        self.assertLess(text.index("Install PostgreSQL settings"), text.index("tasks_from: switch"))


if __name__ == "__main__":
    unittest.main()
