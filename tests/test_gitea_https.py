"""Gitea serving HTTPS with its own certificate on a home network
(roles/gitea, pki.gitea_serves_https; roadmap S12.5).

    .venv/bin/python -m unittest tests.test_gitea_https
    NIXLAB_TEST_NIX=1 .venv/bin/python -m unittest tests.test_gitea_https   # also evaluates it with Nix

gitea.nix is rendered by Ansible with the role's own defaults, for a home
gitea from the fixture networks given an OpenBao PKI.
"""

import copy
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import network_config as nc  # noqa: E402
import pki  # noqa: E402


def configs(pki_on=True, settings=None, route=False):
    loaded = {p.stem: yaml.safe_load(p.read_text()) for p in sorted(FIXTURES.glob("*.yaml"))}
    loaded = copy.deepcopy(loaded)
    home = loaded["home"]
    if pki_on:
        home["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}
        home["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
                              "data_disk": {"size_gb": 10, "storage": "local-lvm"},
                              "settings": {"tls": "pki", "pki": True}})
    gitea = next(h for h in home["hosts"] if h["name"] == "gitea")
    gitea["aliases"] = ["git"]
    gitea.setdefault("settings", {}).update(settings or {})
    return loaded


def gitea_vm(**kw):
    return nc.network_config_inventory(configs(**kw))["hosts"]["home.gitea"]


class TestRule(unittest.TestCase):
    def test_home_with_openbao(self):
        self.assertTrue(pki.gitea_serves_https(gitea_vm()))

    def test_not_without_it(self):
        self.assertFalse(pki.gitea_serves_https(gitea_vm(pki_on=False)))
        self.assertFalse(pki.gitea_serves_https(gitea_vm(settings={"https": False})))
        inv = nc.network_config_inventory(configs())
        self.assertFalse(pki.gitea_serves_https(inv["hosts"]["home.webserver"]))
        lab_gitea = next((h for h in inv["hosts"].values() if h["type"] == "gitea" and h["network"]["name"] == "lab"),
                         None)
        if lab_gitea is not None:
            self.assertFalse(pki.gitea_serves_https(lab_gitea))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestTemplate(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def render(self, cert=True, **kw):
        inv = nc.network_config_inventory(configs(**kw))
        vm = inv["hosts"]["home.gitea"]
        play = self.dir / "play.yaml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "vars": {"role_path": str(ROOT / "roles" / "gitea")},
            "tasks": [
                {"ansible.builtin.include_vars": {"file": str(ROOT / "roles" / "gitea" / "defaults" / "main.yml")}},
                {"ansible.builtin.template": {"src": str(ROOT / "roles" / "gitea" / "templates" / "gitea.nix.j2"),
                                              "dest": str(self.dir / "gitea.nix")}},
                {"ansible.builtin.copy": {"content": "{{ {'url': gitea_url | trim, 'https': gitea_https | bool} | to_json }}",
                                          "dest": str(self.dir / "facts.json")}},
            ],
        }]))
        extra = {"vm": vm, "nixlab": inv, "final": {"ip": vm["ip"], "via_router": ""},
                 "nixos_base_tls_cert": cert, "nixos_base_tls_dir": "/etc/nixlab/tls"}
        (self.dir / "extra.json").write_text(json.dumps(extra))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(play), "-e", f"@{self.dir / 'extra.json'}"],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        return (self.dir / "gitea.nix").read_text(), json.loads((self.dir / "facts.json").read_text())

    def test_https(self):
        text, facts = self.render(settings={"public_host": "git.home.arpa"})
        self.assertEqual(facts, {"url": "https://git.home.arpa/", "https": True})
        for wanted in ('ROOT_URL = "https://git.home.arpa/";', 'PROTOCOL = "https";',
                       'CERT_FILE = "/run/credentials/gitea.service/tls-cert";', "PORT_TO_REDIRECT = 3080;",
                       '"tls-cert:/etc/nixlab/tls/fullchain.pem"', '"tls-key:/etc/nixlab/tls/key.pem"',
                       "--dport 443 -j REDIRECT --to-ports 3000", "--dport 80 -j REDIRECT --to-ports 3080",
                       "allowedTCPPorts = [ 3000 3080 ];", "session.COOKIE_SECURE = true;",
                       "iptables -t nat -X nixlab-gitea"):
            self.assertIn(wanted, text)

    def test_address_without_public_host(self):
        _, facts = self.render()
        self.assertEqual(facts["url"], f"https://{gitea_vm()['ip']}/")

    def test_plain_http_without_a_certificate_or_setting(self):
        for kw in ({"cert": False}, {"settings": {"https": False}}, {"pki_on": False}):
            text, facts = self.render(**kw)
            self.assertFalse(facts["https"], kw)
            self.assertTrue(facts["url"].startswith("http://") and facts["url"].endswith(":3000/"), facts)
            for unwanted in ("PROTOCOL", "LoadCredential", "REDIRECT", "nixlab-gitea"):
                self.assertNotIn(unwanted, text, kw)
            self.assertIn("session.COOKIE_SECURE = false;", text)

    def test_migrations(self):
        text, _ = self.render()
        self.assertNotIn("migrations", text)
        text, _ = self.render(settings={"migrations_allow_local_networks": True,
                                        "migrations_allowed_domains": ["192.168.1.20", "*.home.arpa"]})
        self.assertIn("ALLOW_LOCALNETWORKS = true;", text)
        self.assertIn('ALLOWED_DOMAINS = "192.168.1.20,*.home.arpa";', text)
        text, _ = self.render(settings={"migrations_allow_local_networks": True})
        self.assertIn("ALLOW_LOCALNETWORKS = true;", text)
        self.assertNotIn("ALLOWED_DOMAINS", text)

    @unittest.skipUnless(os.environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to evaluate with Nix")
    def test_evaluates(self):
        text, _ = self.render(settings={"public_host": "git.home.arpa"})
        cfg = self.dir / "cfg"
        cfg.mkdir()
        (cfg / "gitea.nix").write_text(text)
        (cfg / "configuration.nix").write_text(
            '{ imports = [ ./gitea.nix ]; services.gitea.enable = true;'
            ' fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };'
            ' boot.loader.grub.devices = [ "/dev/sda" ]; system.stateVersion = "25.05"; }\n')
        expr = ('let f = builtins.getFlake "path:/repo"; c = (f.inputs.nixpkgs.lib.nixosSystem { system = "x86_64-linux"; '
                'modules = [ /cfg/configuration.nix ]; }).config; in { '
                'cred = c.systemd.services.gitea.serviceConfig.LoadCredential; '
                'proto = c.services.gitea.settings.server.PROTOCOL; '
                'fw = c.networking.firewall.extraCommands; ports = c.networking.firewall.allowedTCPPorts; '
                'drv = c.system.build.toplevel.drvPath; }')
        result = subprocess.run(
            ["docker", "run", "--rm", "-v", f"{ROOT}:/repo:ro", "-v", f"{cfg}:/cfg:ro", "nixos-lab:nix",
             "nix", "--extra-experimental-features", "nix-command flakes", "eval", "--json", "--impure",
             "--expr", expr], capture_output=True, text=True, timeout=1200)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        got = json.loads(result.stdout)
        self.assertEqual(got["proto"], "https")
        self.assertIn("tls-cert:/etc/nixlab/tls/fullchain.pem", got["cred"])
        self.assertIn("--dport 443 -j REDIRECT --to-ports 3000", got["fw"])
        self.assertTrue({3000, 3080} <= set(got["ports"]))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestPorts(unittest.TestCase):
    """roles/gitea/tasks/ports.yml, as network_verify runs it: the redirect
    listener is expected when it serves HTTPS."""

    def ports(self, **kw):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        inv = nc.network_config_inventory(configs(**kw))
        (tmp / "extra.json").write_text(json.dumps({"vm": inv["hosts"]["home.gitea"], "nixlab": inv}))
        (tmp / "play.yaml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [{"ansible.builtin.include_role": {"name": "gitea", "tasks_from": "ports"}},
                      {"ansible.builtin.copy": {"content": "{{ verify_expected_ports | to_json }}",
                                                "dest": str(tmp / "ports.json")}}]}]))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(tmp / "play.yaml"), "-e", f"@{tmp / 'extra.json'}"],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        return json.loads((tmp / "ports.json").read_text())

    def test_ports(self):
        self.assertEqual(self.ports(), [3000, 3080])
        self.assertEqual(self.ports(pki_on=False), [3000])
        self.assertEqual(self.ports(settings={"https": False}), [3000])


class TestRunner(unittest.TestCase):
    """The runner reaches an HTTPS gitea at https://<ip>:<port>/."""

    def test_url(self):
        vm = gitea_vm()
        self.assertTrue(pki.gitea_serves_https(vm))
        text = (ROOT / "roles" / "gitea_runner" / "defaults" / "main.yml").read_text()
        self.assertIn("gitea_serves_https", text)


if __name__ == "__main__":
    unittest.main()
