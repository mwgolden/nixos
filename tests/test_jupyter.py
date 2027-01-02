"""Tests for jupyter hosts in network files (docs/plans/completed/JUPYTER.md, story 1.1).

    .venv/bin/python -m unittest discover -s tests -p test_jupyter.py
"""

import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

import jinja2
import yaml

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 50, "storage": "local-lvm"}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}
        self.app_settings = {"files": {}}

    def hub(self, network="home", **extra):
        ip = {"home": "192.168.1.40", "lab": "10.1.0.40"}[network]
        entry = {"name": "jupyter", "type": "jupyter", "vm_id": 940, "ip": ip, "data_disk": dict(DISK),
                 "proxy": [{"name": "notebooks", "port": 8000}], **extra}
        self.configs[network]["hosts"].append(entry)
        if not any(h["type"] == "proxy" for h in self.configs[network]["hosts"]):
            proxy_ip = {"home": "192.168.1.41", "lab": "10.1.0.41"}[network]
            self.configs[network]["hosts"].append({"name": "proxy", "type": "proxy", "vm_id": 941, "ip": proxy_ip})
        return entry

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP, app_settings=self.app_settings)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP, app_settings=self.app_settings)

    def assertError(self, text):
        found = self.errors()
        self.assertTrue(any(text in e for e in found), f"no error with {text!r} in {found}")

    def assertWarning(self, text):
        found = self.warnings()
        self.assertTrue(any(text in w for w in found), f"no warning with {text!r} in {found}")


class Validation(Base):
    def test_defaults(self):
        self.hub()
        self.assertEqual(self.errors(), [])
        self.assertFalse([w for w in self.warnings() if "jupyter" in w])

    def test_kernels(self):
        self.hub(settings={"kernels": [{"name": "data", "packages": ["pandas"]},
                                       {"name": "data-2", "display_name": "Data", "packages": []}]})
        self.assertEqual(self.errors(), [])

    def test_kernel_names(self):
        self.hub(settings={"kernels": [{"name": "Python", "packages": []}]})
        self.assertError("settings.kernels[0].name must be lowercase letters")

    def test_jupyters_own_names(self):
        for name in ("python", "python3"):
            with self.subTest(name=name):
                self.setUp()
                self.hub(settings={"kernels": [{"name": name, "packages": []}]})
                self.assertError(f"settings.kernels[0].name {name} is Jupyter's own name")

    def test_kernel_names_are_unique(self):
        self.hub(settings={"kernels": [{"name": "data", "packages": []}, {"name": "data", "packages": []}]})
        self.assertError("settings.kernels[1].name data is used by another kernel")

    def test_a_kernel_needs_packages(self):
        self.hub(settings={"kernels": [{"name": "data"}]})
        self.assertError("settings.kernels[0].packages must be a list")

    def test_package_names(self):
        self.hub(settings={"kernels": [{"name": "data", "packages": ["pandas", "rm -rf /"]}]})
        self.assertError("'rm -rf /' isn't a python3Packages name")

    def test_no_kernels(self):
        self.hub(settings={"kernels": []})
        self.assertError("settings.kernels must be a list of kernels")

    def test_never_exposed(self):
        self.hub(network="lab", expose=[{"port": 8000}])
        self.assertError("expose: port 8000 is the hub's plain HTTP")

    def test_without_a_route(self):
        self.hub(proxy=[])
        self.assertWarning("it has no proxy: route")

    def test_pyspark(self):
        self.hub(settings={"kernels": [{"name": "data", "packages": ["pyspark"]}]})
        self.assertWarning("packages has pyspark")

    def test_ldap_names_a_host_offering_it(self):
        self.configs["home"]["hosts"].append({"name": "ldap", "type": "ldap", "vm_id": 945, "ip": "192.168.1.45"})
        self.hub(settings={"auth": "ldap", "ldap": {"host": "ldap", "group": "jupyter"}})
        self.assertEqual(self.errors(), [])
        inv = nc.network_config_inventory(self.configs)
        edges = [e for e in nc.host_relations(inv) if e["source"] == "service"]
        self.assertEqual([(e["from"], e["to"], e["port"]) for e in edges], [("home.jupyter", "home.ldap", 3890)])
        self.assertEqual(nc.service_target(inv, "home.jupyter", "ldap"), "home.ldap")

    def test_ldap_needs_a_host(self):
        self.hub(settings={"auth": "ldap"})
        self.assertError("auth is ldap, so settings.ldap.host must name a host that offers ldap")

    def test_ldap_by_service(self):
        self.hub(settings={"auth": "ldap", "ldap": {"host": "gitea"}})
        self.assertError("'gitea', which doesn't offer ldap")

    def test_ldap_on_another_network(self):
        self.configs["lab"]["hosts"].append({"name": "ldap", "type": "ldap", "vm_id": 945, "ip": "10.1.0.45"})
        self.hub(settings={"auth": "ldap", "ldap": {"host": "lab.ldap"}})
        self.assertWarning("is on another network: LDAP logins are plain")

    def test_limits_validated(self):
        self.hub(settings={"limits": {"memory": "4GB", "idle": "an hour"}})
        self.assertError("settings.limits.memory must be a size such as 4G")
        self.assertError("settings.limits.idle must be a time such as 1h")

    def test_local_users_validated(self):
        self.hub(settings={"local_users": ["alice", "Bob", "admin", "data-team", "data_team"]})
        self.assertError("settings.local_users: 'Bob' must be a user name")
        self.assertError("settings.local_users: 'admin' must be a user name")
        self.assertError("settings.local_users: data-team and data_team would share a password")

    def test_registered(self):
        for names in (nc.HOST_TYPES, nc.DATA_DISK_TYPES, nc.SECRET_TYPES):
            self.assertIn("jupyter", names)


LDAP = {"host": "lab.ldap", "address": "10.1.0.60", "port": 3890, "extras": {"base_dn": "dc=lab,dc=home,dc=arpa"}}


def render(settings=None, user="hubadmin", ldap=None, connections=None):
    """roles/jupyter/templates/jupyter.nix.j2 with the role's defaults."""
    defaults = yaml.safe_load((pathlib.Path(ROOT) / "roles" / "jupyter" / "defaults" / "main.yml").read_text())
    merged = dict(defaults["jupyter_settings_defaults"], **(settings or {}))
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "jupyter" / "templates")),
                             trim_blocks=True, keep_trailing_newline=True)
    env.filters["to_json"] = json.dumps
    admins = list(dict.fromkeys([user] + list(merged.get("admins") or [])))
    local_users = list(dict.fromkeys([user] + list(merged.get("local_users") or [])))
    ldap_settings = dict(defaults["jupyter_settings_defaults"]["ldap"], **(merged.get("ldap") or {}))
    limits = dict(defaults["jupyter_settings_defaults"]["limits"], **(merged.get("limits") or {}))
    idle = limits["idle"]
    idle_seconds = int(idle[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[idle[-1]] if idle else 0
    return env.get_template("jupyter.nix.j2").render(
        jupyter_settings=merged, jupyter_user=user, jupyter_admins=admins, jupyter_local_users=local_users,
        jupyter_ldap=ldap or {}, jupyter_ldap_settings=ldap_settings,
        jupyter_limits=limits, jupyter_idle_seconds=idle_seconds,
        jupyter_net_connections=connections or {"connections": [], "kernel_env": {}, "hand_spec": {}},
        jupyter_connections_dir=defaults["jupyter_connections_dir"],
        jupyter_verify_token_file=defaults["jupyter_verify_token_file"])


sys_path = str(pathlib.Path(ROOT) / "plugins" / "filter")
import sys  # noqa: E402
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)
import jupyter as jupyter_filter  # noqa: E402


class Connections(Base):
    """J3.1: kernels' connections, from the network files and the targets' contracts."""

    def setUp(self):
        super().setUp()
        lab_pg = next(h for h in self.configs["lab"]["hosts"] if h["name"] == "postgres")
        lab_pg.setdefault("settings", {})["users_database"] = "warehouse"
        self.configs["lab"]["hosts"].append({"name": "nats", "type": "nats", "vm_id": 961, "ip": "10.1.0.61",
                                             "data_disk": {"size_gb": 10, "storage": "local-lvm"}})

    def connections(self, kernels, network="lab"):
        self.hub(network=network, settings={"kernels": kernels})
        self.assertEqual(self.errors(), [])
        return jupyter_filter.jupyter_connections(nc.network_config_inventory(self.configs), f"{network}.jupyter")

    def test_same_network(self):
        got = self.connections([{"name": "data", "packages": [], "connections": [
            {"host": "postgres", "user": "analyst"}, {"host": "nats"}]}])
        pg, nats = got["connections"]
        self.assertEqual((pg["name"], pg["service"], pg["user"], pg["login"]["path"], pg["login"]["password_key"], pg["hand"]),
                         ("POSTGRES_ANALYST", "postgresql", "analyst", "postgres-users", "ANALYST_PASSWORD", ""))
        self.assertEqual((nats["name"], nats["login"]["user_key"], nats["hand"]), ("NATS", "NATS_USER", ""))
        env = got["kernel_env"]["data"]
        self.assertEqual(env["NIXLAB_CONNECTIONS"], "POSTGRES_ANALYST,NATS")
        self.assertEqual((env["NIXLAB_POSTGRES_ANALYST_ADDRESS"], env["NIXLAB_POSTGRES_ANALYST_PORT"],
                          env["NIXLAB_POSTGRES_ANALYST_DATABASE"]), ("10.1.0.12", "5432", "warehouse"))
        self.assertEqual(got["hand_spec"], {})

    def test_another_network_is_put_in_by_hand(self):
        got = self.connections([{"name": "data", "packages": [], "connections": [{"host": "lab.nats"}]}], network="home")
        (nats,) = got["connections"]
        self.assertEqual(nats["name"], "LAB_NATS")
        self.assertEqual(nats["hand"], {"user": "CONN_LAB_NATS_USER", "password": "CONN_LAB_NATS_PASSWORD"})
        self.assertEqual(sorted(got["hand_spec"]), ["CONN_LAB_NATS_PASSWORD", "CONN_LAB_NATS_USER"])
        # lab keeps its secrets in files in the fixtures; with an OpenBao, the hint is bao kv get.
        self.assertIn("NATS_PASSWORD in secrets/lab/nats.env", got["hand_spec"]["CONN_LAB_NATS_PASSWORD"]["hand"])

    def test_a_service_not_offered_or_unsupported(self):
        self.hub(network="lab", settings={"kernels": [{"name": "data", "packages": [], "connections": [{"host": "router"}]}]})
        self.assertError("'router', which offers nothing: name the service")

    def test_postgres_needs_a_user(self):
        self.hub(network="lab", settings={"kernels": [{"name": "data", "packages": [], "connections": [{"host": "postgres"}]}]})
        self.assertError("logs in as one of its declared users: name it with user")

    def test_the_kernels_get_their_env_and_the_logins(self):
        got = self.connections([{"name": "data", "packages": [], "connections": [{"host": "nats"}]},
                                {"name": "bare", "packages": []}])
        text = render({"kernels": [{"name": "data", "packages": []}, {"name": "bare", "packages": []}]}, connections=got)
        self.assertIn('"NIXLAB_CONNECTIONS" = "NATS";', text)
        self.assertIn('"NIXLAB_NATS_PORT" = "4222";', text)
        self.assertIn('c.SystemdSpawner.unit_extra_properties = {"LoadCredential": "nixlab:/etc/nixlab/jupyter/connections"}', text)
        self.assertIn('"bare" = kernelOf "bare" "bare"\n          [ ]\n          { }\n          "";', text)


class NixlabModule(unittest.TestCase):
    """The nixlab module kernels import, run here with a stand-in environment."""

    def module(self, env, creds):
        import importlib.util
        import textwrap
        text = (pathlib.Path(ROOT) / "roles" / "jupyter" / "templates" / "jupyter.nix.j2").read_text()
        source = textwrap.dedent(re.search(r'writeTextDir "nixlab/__init__.py" \'\'\n(.*?)\n  \'\';', text, re.S).group(1))
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, tmp)
        for name, value in creds.items():
            (tmp / f"nixlab_{name}.json").write_text(json.dumps(value))
        (tmp / "nixlab.py").write_text(source)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(env, CREDENTIALS_DIRECTORY=str(tmp))
        spec = importlib.util.spec_from_file_location("nixlab_test", tmp / "nixlab.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    ENV = {"NIXLAB_CONNECTIONS": "POSTGRES_ANALYST,GARAGE,NATS",
           "NIXLAB_POSTGRES_ANALYST_SERVICE": "postgresql", "NIXLAB_POSTGRES_ANALYST_ADDRESS": "10.1.0.12",
           "NIXLAB_POSTGRES_ANALYST_PORT": "5432", "NIXLAB_POSTGRES_ANALYST_DATABASE": "warehouse",
           "NIXLAB_GARAGE_SERVICE": "s3", "NIXLAB_GARAGE_ADDRESS": "10.1.0.15", "NIXLAB_GARAGE_PORT": "3900",
           "NIXLAB_GARAGE_REGION": "garage",
           "NIXLAB_NATS_SERVICE": "nats", "NIXLAB_NATS_ADDRESS": "10.1.0.18", "NIXLAB_NATS_PORT": "4222"}
    CREDS = {"postgres_analyst": {"user": "analyst", "password": "p@ss/word"},
             "garage": {"user": "GK1", "password": "secret"}, "nats": {"user": "app", "password": "pw"}}

    def test_helpers(self):
        m = self.module(self.ENV, self.CREDS)
        self.assertEqual(m.connections(), {"postgres_analyst": "postgresql", "garage": "s3", "nats": "nats"})
        self.assertEqual(m.postgresql(), "postgresql+psycopg://analyst:p%40ss%2Fword@10.1.0.12:5432/warehouse")
        self.assertEqual(m.s3(), {"endpoint_url": "http://10.1.0.15:3900", "region_name": "garage",
                                  "aws_access_key_id": "GK1", "aws_secret_access_key": "secret"})
        self.assertEqual(m.nats(), {"servers": ["nats://10.1.0.18:4222"], "user": "app", "password": "pw"})

    def test_amqp(self):
        env = {"NIXLAB_CONNECTIONS": "MQ,MQ_SHOP", "NIXLAB_MQ_SERVICE": "amqp", "NIXLAB_MQ_ADDRESS": "10.1.0.50",
               "NIXLAB_MQ_PORT": "5671", "NIXLAB_MQ_TLS": "pki",
               "NIXLAB_MQ_SHOP_SERVICE": "amqp", "NIXLAB_MQ_SHOP_ADDRESS": "10.1.0.50",
               "NIXLAB_MQ_SHOP_PORT": "5672", "NIXLAB_MQ_SHOP_TLS": "none"}
        m = self.module(env, {"mq": {"user": "app", "password": "p@ss/w"}, "mq_shop": {"user": "shop", "password": "x"}})
        url = m.amqp("mq")
        self.assertTrue(url.startswith("amqps://app:p%40ss%2Fw@10.1.0.50:5671/%2F?ssl_options="), url)
        self.assertEqual(m.amqp("mq_shop", vhost="shop"), "amqp://shop:x@10.1.0.50:5672/shop")
        try:
            import pika
        except ImportError:
            return
        params = pika.URLParameters(url)
        self.assertEqual((params.host, params.port, params.virtual_host, params.credentials.password),
                         ("10.1.0.50", 5671, "/", "p@ss/w"))
        self.assertIsNotNone(params.ssl_options)

    def test_kafka(self):
        env = {"NIXLAB_CONNECTIONS": "KAFKA_1", "NIXLAB_KAFKA_1_SERVICE": "kafka", "NIXLAB_KAFKA_1_ADDRESS": "10.1.0.55",
               "NIXLAB_KAFKA_1_PORT": "9092", "NIXLAB_KAFKA_1_TLS": "pki"}
        m = self.module(env, {"kafka_1": {"user": "app", "password": "pw"}})
        self.assertEqual(m.kafka(), {"bootstrap.servers": "10.1.0.55:9092", "security.protocol": "SASL_SSL",
                                     "sasl.mechanisms": "SCRAM-SHA-512", "sasl.username": "app", "sasl.password": "pw",
                                     "ssl.ca.location": "/etc/ssl/certs/ca-certificates.crt"})
        self.assertEqual(m.kafka(**{"group.id": "nb"})["group.id"], "nb")
        env["NIXLAB_KAFKA_1_TLS"] = "none"
        m = self.module(env, {"kafka_1": {"user": "app", "password": "pw"}})
        self.assertEqual(m.kafka()["security.protocol"], "SASL_PLAINTEXT")
        self.assertNotIn("ssl.ca.location", m.kafka())

    def test_names_and_absence(self):
        m = self.module(self.ENV, self.CREDS)
        self.assertEqual(m.s3("garage")["aws_access_key_id"], "GK1")
        with self.assertRaises(LookupError):
            m.s3("other")
        m = self.module({"NIXLAB_CONNECTIONS": ""}, {})
        with self.assertRaises(LookupError):
            m.nats()


class Template(unittest.TestCase):
    """J1.2: the hub's NixOS configuration."""

    def test_kernels(self):
        text = render({"kernels": [{"name": "data", "display_name": "Python 3", "packages": ["pandas", "scikit-learn"]},
                                   {"name": "bare", "packages": []}]})
        self.assertIn('"data" = kernelOf "data" "Python 3"\n          [ "pandas" "scikit-learn" ]\n          { }\n          "";', text)
        self.assertIn('"bare" = kernelOf "bare" "bare"\n          [ ]\n          { }\n          "";', text)

    def test_logins(self):
        text = render({"admins": ["alice"]})
        self.assertIn('c.Authenticator.allowed_users = {"hubadmin"}', text)
        self.assertIn('c.Authenticator.admin_users = {"hubadmin", "alice"}', text)
        self.assertIn('services.openssh.settings.DenyUsers = [ "hubadmin" ];', text)
        self.assertIn('shell = "${pkgs.shadow}/bin/nologin";', text)
        self.assertNotIn("hashedPassword", text)

    def test_the_python_compiles(self):
        """extraConfig is Python the hub runs when it starts."""
        text = render({"admins": ["alice"]})
        python = re.search(r"extraConfig = ''\n(.*?)\n      '';", text, re.S).group(1)
        python = "\n".join(line[8:] for line in python.splitlines()).replace("${appSettings}", "/x.json")
        compile(python, "jupyterhub_config.py", "exec")
        self.assertIn("c.SystemdSpawner.dynamic_users = True", python)
        self.assertIn('c.JupyterHub.hub_ip = "127.0.0.1"', python)
        self.assertIn("--KernelSpecManager.ensure_native_kernel=False", python)
        self.assertIn("--MappingKernelManager.default_kernel_name=data", python)
        self.assertIn('"--KernelSpecManager.allowed_kernelspecs=data",', python)
        self.assertIn("c.Spawner.pre_spawn_hook = _nixlab_runtime_link", python)

    def test_ldap(self):
        text = render({"auth": "ldap", "ldap": {"host": "ldap", "group": "jupyter"}}, ldap=LDAP)
        python = re.search(r"extraConfig = ''\n(.*?)\n      '';", text, re.S).group(1)
        python = "\n".join(line[8:] for line in python.splitlines()).replace("${appSettings}", "/x.json")
        compile(python, "jupyterhub_config.py", "exec")
        for line in ('c.LDAPAuthenticator.server_address = "10.1.0.60"', "c.LDAPAuthenticator.server_port = 3890",
                     'c.LDAPAuthenticator.bind_dn_template = ["uid={username},ou=people,dc=lab,dc=home,dc=arpa"]',
                     'c.LDAPAuthenticator.search_filter = "(&({userattr}={username})(memberOf=cn=jupyter,ou=groups,dc=lab,dc=home,dc=arpa))"',
                     "c.Authenticator.allow_all = True", "c.JupyterHub.authenticator_class = NixlabAuthenticator",
                     'if data.get("username") in {"hubadmin"}:'):
            self.assertIn(line, python)
        self.assertNotIn("allowed_users", python)
        self.assertIn("p.jupyterhub-ldapauthenticator", text)

    def test_ldap_without_a_group(self):
        python = render({"auth": "ldap", "ldap": {"host": "ldap"}}, ldap=LDAP)
        self.assertNotIn("search_filter", python)
        self.assertIn("c.Authenticator.allow_all = True", python)

    def test_local_only(self):
        text = render()
        self.assertIn('c.Authenticator.allowed_users = {"hubadmin"}', text)
        self.assertNotIn("LDAP", text.split("extraConfig")[1].split("'';")[0])

    def test_limits(self):
        text = render({"limits": {"memory": "4G", "cpus": 1.5, "idle": "30m"}})
        self.assertIn('c.SystemdSpawner.mem_limit = "4G"', text)
        self.assertIn("c.SystemdSpawner.cpu_limit = 1.5", text)
        self.assertIn('"--ServerApp.shutdown_no_activity_timeout=1800",', text)
        self.assertIn('"--MappingKernelManager.cull_idle_timeout=1800",', text)
        python = re.search(r"extraConfig = ''\n(.*?)\n      '';", text, re.S).group(1)
        compile("\n".join(line[8:] for line in python.splitlines()).replace("${appSettings}", "/x.json"), "c.py", "exec")

    def test_no_limits(self):
        text = render()
        for absent in ("mem_limit", "cpu_limit", "shutdown_no_activity_timeout"):
            self.assertNotIn(absent, text)

    def test_more_local_users(self):
        text = render({"local_users": ["alice", "bob"], "admins": ["alice"]})
        self.assertIn('c.Authenticator.allowed_users = {"hubadmin", "alice", "bob"}', text)
        self.assertIn('c.Authenticator.admin_users = {"hubadmin", "alice"}', text)
        self.assertIn('services.openssh.settings.DenyUsers = [ "hubadmin" "alice" "bob" ];', text)
        self.assertEqual(text.count("isSystemUser = true;"), 3)
        ldap = render({"auth": "ldap", "ldap": {"host": "ldap"}, "local_users": ["alice"]}, ldap=LDAP)
        self.assertIn('if data.get("username") in {"hubadmin", "alice"}:', ldap)

    def test_port(self):
        self.assertIn("port = 8123;", render({"port": 8123}))


@unittest.skipUnless(os.environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to evaluate with Nix")
class Kernels(unittest.TestCase):
    """J1.3: the kernels evaluate against the pin, and a missing package names its kernel."""

    def evaluate(self, kernels, attr):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp)
            (cfg / "jupyter.nix").write_text(render({"kernels": kernels}))
            (cfg / "configuration.nix").write_text(
                '{ imports = [ ./jupyter.nix ];'
                ' fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };'
                ' boot.loader.grub.devices = [ "/dev/sda" ]; system.stateVersion = "25.05"; }\n')
            expr = ('let f = builtins.getFlake "path:/repo"; c = (f.inputs.nixpkgs.lib.nixosSystem { system = "x86_64-linux"; '
                    f'modules = [ /cfg/configuration.nix ]; }}).config; in {attr}')
            return subprocess.run(
                ["docker", "run", "--rm", "-v", f"{ROOT}:/repo:ro", "-v", f"{cfg}:/cfg:ro", "nixos-lab:nix",
                 "nix", "--extra-experimental-features", "nix-command flakes", "eval", "--json", "--impure",
                 "--expr", expr], capture_output=True, text=True, timeout=1200)

    def test_two_kernels(self):
        result = self.evaluate([{"name": "data", "display_name": "Python 3", "packages": ["pandas"]},
                                {"name": "plots", "packages": ["matplotlib"]}],
                               "builtins.mapAttrs (n: k: { inherit (k) displayName language; py = builtins.elemAt k.argv 0; })"
                               " c.services.jupyterhub.kernels")
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        got = json.loads(result.stdout)
        self.assertEqual({n: (k["displayName"], k["language"]) for n, k in got.items()},
                         {"data": ("Python 3", "python"), "plots": ("plots", "python")})
        self.assertNotEqual(got["data"]["py"], got["plots"]["py"])
        self.assertTrue(got["data"]["py"].endswith("/bin/python3.13") or "/bin/python" in got["data"]["py"])

    def test_a_missing_package(self):
        result = self.evaluate([{"name": "data", "packages": ["pandas", "no-such-package"]}],
                               "builtins.mapAttrs (n: k: builtins.elemAt k.argv 0) c.services.jupyterhub.kernels")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kernel data lists no-such-package, which isn't in python3Packages", result.stderr)


class SparkKernel(Base):
    """J2.2: a kernel's spark: is a Spark Connect client of a spark_driver."""

    def cluster(self, network="lab", connect=None, pki=False):
        prefix = {"lab": "10.1.0.", "home": "192.168.1."}[network]
        hosts = self.configs[network]["hosts"]
        hosts.append({"name": "spark", "type": "spark_master", "vm_id": 970, "ip": prefix + "70"})
        hosts.append({"name": "spark-w1", "type": "spark_worker", "vm_id": 971, "ip": prefix + "71",
                      "data_disk": dict(DISK), "settings": {"cluster": "spark"}})
        hosts.append({"name": "batch", "type": "spark_driver", "vm_id": 972, "ip": prefix + "72",
                      "settings": {"cluster": "spark", "connect": connect if connect is not None else {}}})
        # A Connect server needs a core cap.
        self.app_settings["files"].setdefault(network, {})["batch"] = {"spark.cores.max": 1}
        if pki:
            self.configs["home"]["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120,
                                                  "ip": "192.168.1.20", "data_disk": dict(DISK),
                                                  "settings": {"tls": "pki", "pki": True}})
            for net in ("home", "lab"):
                self.configs[net]["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}

    def kernels(self, connect="batch", **kernel):
        return [{"name": "spark", "packages": ["pandas"], "spark": {"connect": connect}, **kernel}]

    def got(self, network="lab"):
        return jupyter_filter.jupyter_connections(nc.network_config_inventory(self.configs), f"{network}.jupyter")

    def test_without_a_token(self):
        self.cluster()
        self.hub(network="lab", settings={"kernels": self.kernels()})
        self.assertEqual(self.errors(), [])
        got = self.got()
        self.assertEqual(got["kernel_spark"]["spark"], {"connection": "BATCH", "remote": "sc://10.1.0.72:15002/",
                                                        "tls": False, "version": "4.0", "token": False})
        env = got["kernel_env"]["spark"]
        self.assertEqual((env["SPARK_REMOTE"], env["NIXLAB_SPARK"]), ("sc://10.1.0.72:15002/", ""))
        self.assertNotIn("GRPC_DEFAULT_SSL_ROOTS_FILE_PATH", env)
        # Not one of nixlab's connections.
        self.assertEqual(env.get("NIXLAB_CONNECTIONS", ""), "")

    def test_with_a_token(self):
        self.cluster(pki=True)
        self.hub(network="lab", settings={"kernels": self.kernels()})
        self.assertEqual(self.errors(), [])
        got = self.got()
        spark = got["kernel_spark"]["spark"]
        self.assertTrue(spark["tls"] and spark["token"])
        self.assertRegex(spark["remote"], r"^sc://[a-z0-9.-]+:15002/;use_ssl=true$")
        conn = next(c for c in got["connections"] if c["name"] == "BATCH")
        # Read from the driver on the hub's own network.
        self.assertEqual((conn["login"]["kind"], conn["login"]["path"], conn["login"]["password_key"], conn["hand"]),
                         ("secrets", "batch", "SPARK_CONNECT_TOKEN", ""))
        env = got["kernel_env"]["spark"]
        self.assertEqual((env["NIXLAB_SPARK"], env["GRPC_DEFAULT_SSL_ROOTS_FILE_PATH"]),
                         ("BATCH", "/etc/ssl/certs/ca-certificates.crt"))

    def test_a_token_from_another_network_is_put_in_by_hand(self):
        self.cluster(network="home", pki=True)
        self.hub(network="lab", settings={"kernels": self.kernels("home.batch")})
        got = self.got()
        conn = next(c for c in got["connections"] if c["service"] == "spark-connect")
        self.assertTrue(conn["hand"]["password"].startswith("CONN_HOME_BATCH"))
        self.assertIn(conn["hand"]["password"], got["hand_spec"])

    def test_names_a_connect_server(self):
        self.cluster(connect=None)
        self.configs["lab"]["hosts"][-1]["settings"].pop("connect")
        self.hub(network="lab", settings={"kernels": self.kernels()})
        self.assertError("settings.kernels[0].spark.connect is 'batch', which doesn't offer spark-connect")

    def test_pyspark_in_packages(self):
        self.cluster()
        self.hub(network="lab", settings={"kernels": self.kernels(packages=["pyspark"])})
        self.assertWarning("kernel spark lists pyspark, but its spark: gives it PySpark's Connect client")

    def test_the_kernel(self):
        self.cluster()
        self.hub(network="lab", settings={"kernels": self.kernels()})
        got = self.got()
        text = render(settings={"kernels": self.kernels()}, connections=got)
        self.assertIn('"SPARK_REMOTE" = "sc://10.1.0.72:15002/";', text)
        self.assertIn('(if spark then "nixlab_kernel" else "ipykernel_launcher")', text)
        self.assertIn('pkgs.callPackage ./pyspark-client.nix { version = sparkVersion; }', text)
        self.assertRegex(text, r'"NIXLAB_SPARK" = "";\s*}\s*"4\.0";')
        self.assertIn('runpy.run_module("ipykernel_launcher"', text)


if __name__ == "__main__":
    unittest.main()
