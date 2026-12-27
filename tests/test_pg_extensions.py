"""Tests for PostgreSQL extensions on postgres hosts
(docs/plans/PG-EXTENSIONS.md): settings.extensions, settings.create_extensions,
preloading, unfree packages, the catalogue checks and the removal guard.

    .venv/bin/python -m unittest discover -s tests
"""

import json
import pathlib
import unittest

import jinja2

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

TEMPLATES = pathlib.Path(ROOT) / "roles" / "postgres" / "templates"


def render(name, **values):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)), trim_blocks=True,
                             keep_trailing_newline=True)
    env.filters["to_json"] = json.dumps
    return env.get_template(name).render(**values)


def postgres_nix(**values):
    base = {"postgres_version": 17, "postgres_port": 5432, "postgres_allowed_networks": ["10.1.0.0/24"],
            "postgres_extensions": []}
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
        self.settings(create_extensions=[{"extensions": ["vector", "pg_stat_statements"]},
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


if __name__ == "__main__":
    unittest.main()
