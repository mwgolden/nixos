"""./install-home-core.sh's settings and stage 1 (install/home_core.py;
roadmap S13.1): what it writes, and what makes it refuse.

    .venv/bin/python -m unittest tests.test_install_home_core

Proxmox, the LAN and bootstrap.sh are faked; nothing is reached.
"""

import pathlib
import shutil
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

from install import home_core as hc  # noqa: E402
import network_config as nc  # noqa: E402
import ui_host  # noqa: E402

# This site's values, as the old proxmox/vars.yaml had them; the code's
# defaults for the install's questions come from networks/site/ now, with
# the same values.
VARS = yaml.safe_load((ROOT / "tests" / "fixtures" / "old-vars.yaml").read_text())


def settings(**kw):
    home = pathlib.Path(tempfile.mkdtemp())
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKey me\n")
    s = hc.defaults(home=home)
    s.update(kw)
    return s


class FakeProxmox:
    def __init__(self, vms=(), available=True):
        self.listing = {"available": available, "error": None if available else "Couldn't read Proxmox: down",
                        "vms": list(vms)}

    def vms(self, refresh=False):
        return self.listing


class Ran:
    """Records each command; prints[substring] is what a command whose last
    argument contains it prints."""

    def __init__(self, rc=0, prints=None):
        self.rc, self.calls, self.prints = rc, [], prints or {}

    def __call__(self, argv, cwd=None, capture=False):
        self.calls.append(argv)
        out = next((v for k, v in self.prints.items() if k in argv[-1]), "")
        return type("R", (), {"returncode": self.rc, "stdout": out})()

    def remote(self):
        """The commands run on the UI machine, in order."""
        return [c[-1] for c in self.calls if c[0] == "ssh"]


class TestSettings(unittest.TestCase):
    def test_defaults(self):
        s = settings()
        self.assertEqual((s["ui_ip"], s["openbao_ip"], s["gitea_ip"]), ("192.168.1.40", "192.168.1.41", "192.168.1.42"))
        self.assertEqual((s["ui_vm_id"], s["openbao_vm_id"], s["gitea_vm_id"]), (140, 141, 142))
        self.assertEqual((s["gateway"], s["nameserver"]), ("192.168.1.1", "192.168.1.1"))
        # Never the example's (or the first install's) OpenBao.
        self.assertNotEqual((s["openbao_vm_id"], s["openbao_ip"]), (120, "192.168.1.20"))
        self.assertTrue(s["admin_key"].endswith("id_ed25519.pub"))
        self.assertEqual(hc.settings_errors(s), [])
        other = hc.defaults("10.0.5.0/24")
        self.assertEqual((other["gateway"], other["ui_ip"]), ("10.0.5.1", "10.0.5.40"))

    def test_errors(self):
        cases = {"cidr": "nope", "ui_ip": "10.0.0.5", "openbao_ip": "192.168.1.40", "gitea_ip": "192.168.1.1",
                 "gitea_vm_id": "140", "ui_vm_id": "99", "account": "Admin", "ui_name": "openbao",
                 "admin_key": "/missing.pub"}
        for key, value in cases.items():
            self.assertTrue(hc.settings_errors(settings(**{key: value})), key)

    def test_ask(self):
        # cidr, gateway, nameserver, bridge, storage, the Proxmox host, its node,
        # the template build address, then the UI's name, ID and address...
        answers = iter(["10.0.5.0/24", "", "", "", "", "", "pve2", "", "", "", "10.0.5.77", "", "", "", "", "", "me"])
        s = hc.ask(settings(), read=lambda prompt: next(answers))
        self.assertEqual((s["cidr"], s["gateway"], s["ui_ip"], s["openbao_ip"], s["account"]),
                         ("10.0.5.0/24", "10.0.5.1", "10.0.5.77", "10.0.5.41", "me"))
        # The build address follows the subnet; the Proxmox answers stay.
        self.assertEqual((s["template_ip"], s["proxmox_host"], s["proxmox_node"]),
                         ("10.0.5.10", VARS["proxmox_api_host"], "pve2"))

    def test_proxmox_defaults_come_from_the_code(self):
        s = settings()
        self.assertEqual((s["proxmox_host"], s["proxmox_node"], s["template_ip"]),
                         (VARS["proxmox_api_host"], VARS["proxmox_node"], VARS["template_ip"]))

    def test_proxmox_and_build_address_checked(self):
        for key, value in (("proxmox_host", ""), ("proxmox_node", "a b"), ("template_ip", "10.9.9.9"),
                           ("template_ip", "192.168.1.1"), ("template_ip", "192.168.1.40")):
            self.assertTrue(hc.settings_errors(settings(**{key: value})), (key, value))

    def test_site_files_give_the_installs_settings(self):
        s = settings(proxmox_host="pve.example", proxmox_node="pve9", template_ip="192.168.1.99", storage="fast")
        texts = hc.site_texts(s)
        self.assertEqual(yaml.safe_load(texts["proxmox.yaml"]),
                         {"api_host": "pve.example", "node": "pve9", "disk_storage": "fast", "cloudinit_storage": "fast",
                          "template_build": {"address": "192.168.1.99", "gateway": "192.168.1.1"}})
        templates = yaml.safe_load(texts["templates.yaml"])
        self.assertEqual(templates["templates"]["nixos-2605"]["vm_id"], VARS["template_vm_id"])
        loaded = hc.site_settings(s)
        self.assertEqual(loaded["errors"], [])
        old = loaded["names"]
        self.assertEqual((old["proxmox_api_host"], old["proxmox_node"]), ("pve.example", "pve9"))
        self.assertEqual(loaded["values"]["template_build"]["address"], "192.168.1.99")
        self.assertEqual(loaded["templates"]["templates"]["nixos-2605"]["vm_id"], VARS["template_vm_id"])


class TestFiles(unittest.TestCase):
    def test_home_yaml(self):
        s = settings(cidr="10.0.5.0/24", gateway="10.0.5.1", nameserver="10.0.5.1", ui_ip="10.0.5.40",
                     openbao_ip="10.0.5.41", gitea_ip="10.0.5.42", storage="fast")
        text = hc.render_home((ROOT / hc.EXAMPLE).read_text(), s)
        self.assertIn("# The default home network", text)  # comments kept
        data = yaml.safe_load(text)
        self.assertEqual(data["network"]["reserved"], ["10.0.5.40"])
        hosts = {h["name"]: h for h in data["hosts"]}
        self.assertEqual((hosts["openbao"]["vm_id"], hosts["openbao"]["ip"]), (141, "10.0.5.41"))
        self.assertEqual((hosts["gitea"]["vm_id"], hosts["gitea"]["ip"]), (142, "10.0.5.42"))
        self.assertEqual(hosts["gitea"]["data_disk"]["storage"], "fast")
        files = [{"file": "home", "config": data}]
        self.assertEqual(nc.network_config_errors(files, VARS["template_vm_id"], "10.0.5.10"), [])

    def test_ui_settings(self):
        s = settings()
        text = hc.render_ui_settings(s)
        ui = yaml.safe_load(text)
        home = yaml.safe_load(hc.render_home((ROOT / hc.EXAMPLE).read_text(), s))
        files = [{"file": "home", "config": home}]
        keys = {ui["admin_key_files"][0]: pathlib.Path(s["admin_key"]).read_text()}
        self.assertEqual(ui_host.ui_host_errors(ui, files, VARS["template_vm_id"], VARS["template_ip"], keys), [])


class TestRefusal(unittest.TestCase):
    def test_local(self):
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "networks" / "examples").mkdir(parents=True)
        (root / "networks" / "examples" / "home-core.yaml").write_text("x")
        self.assertEqual(hc.local_marks(root), [])
        (root / "networks" / "home.yaml").write_text("x")
        (root / "secrets" / "home").mkdir(parents=True)
        (root / "secrets" / "home" / "openbao-init.json").write_text("{}")
        reasons = hc.local_marks(root)
        self.assertIn("networks/ already has network files (home.yaml).", reasons)
        self.assertIn("secrets/ has an OpenBao's init file (secrets/home/openbao-init.json).", reasons)

    def test_proxmox(self):
        s = settings()
        vms = [{"vmid": 100, "name": "jellyfin", "tags": "media"},
               {"vmid": 110, "name": "nixos-template", "tags": ""}]
        self.assertEqual(hc.proxmox_marks(vms, s), [])
        taken = hc.proxmox_marks(vms + [{"vmid": 141, "name": "something", "tags": ""}], s)
        self.assertEqual(taken, ["VM 141 (something) exists, but the install would use that ID for openbao."])
        ours = hc.proxmox_marks([{"vmid": 120, "name": "openbao", "tags": "net-home;nixlab;type-openbao"}], s)
        self.assertEqual(len(ours), 1)
        self.assertIn("belongs to an install already", ours[0])
        named = hc.proxmox_marks([{"vmid": 300, "name": "openbao", "tags": ""}], s)
        self.assertEqual(named, ["VM 300 is named openbao, as the install's would be."])
        # Resuming its own install: its planned VMs are fine, anything else isn't.
        own = [{"vmid": 140, "name": "nixlab", "tags": ""}, {"vmid": 141, "name": "openbao", "tags": "nixlab;net-home"}]
        self.assertEqual(hc.proxmox_marks(own, s, own=True), [])
        self.assertTrue(hc.proxmox_marks(own + [{"vmid": 120, "name": "x", "tags": "nixlab"}], s, own=True))
        self.assertTrue(hc.proxmox_marks([{"vmid": 141, "name": "other", "tags": ""}], s, own=True))

    def test_addresses(self):
        s = settings()
        busy = {("192.168.1.41", None), ("192.168.1.41", 8200)}
        reasons = hc.address_marks(s, lambda a, p: (a, p) in busy)
        self.assertEqual(reasons, ["192.168.1.41, planned for openbao, answers on the LAN.",
                                   "Something answers at 192.168.1.41:8200, where OpenBao would be."])
        self.assertEqual(hc.address_marks(s, lambda a, p: (a, p) in busy, own_ids={"openbao"}), [])


class TestStageCheck(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "networks" / "examples").mkdir(parents=True)
        shutil.copy(ROOT / hc.EXAMPLE, self.root / hc.EXAMPLE)
        (self.root / "ui-host").mkdir()

    def install(self, vms=(), answers=lambda a, p: False, rc=0):
        self.ran = Ran(rc)
        return hc.Install(self.root, proxmox=FakeProxmox(vms), answers=answers, run=self.ran)

    def test_clear(self):
        s = settings()
        self.install().stage_check(s, own=False)
        self.assertEqual(self.ran.calls, [[str(self.root / "bootstrap.sh"), "--check"]])
        install = self.install()
        networks = install.write_files(s)
        self.assertTrue((networks / "home.yaml").is_file())
        self.assertEqual(yaml.safe_load((self.root / "ui-host" / "settings.yaml").read_text())["vm_id"], 140)

    def test_existing_install_points_to_the_guide(self):
        (self.root / "networks" / "home.yaml").write_text("x")
        with self.assertRaises(hc.Refused) as caught:
            self.install([{"vmid": 120, "name": "openbao", "tags": "nixlab"}]).stage_check(settings(), own=False)
        reasons = caught.exception.reasons
        self.assertTrue(any("networks/ already has" in r for r in reasons))
        self.assertTrue(any("belongs to an install already" in r for r in reasons))
        self.assertTrue(reasons[-1].endswith("follow docs/MIGRATING-TO-HOME-CORE.md instead."))
        self.assertEqual(self.ran.calls, [])

    def test_prerequisites_and_proxmox(self):
        with self.assertRaises(hc.Refused) as caught:
            self.install(rc=1).stage_check(settings(), own=False)
        self.assertIn("bootstrap.sh --check", caught.exception.reasons[0])
        install = hc.Install(self.root, proxmox=FakeProxmox(available=False), answers=lambda a, p: False, run=Ran())
        with self.assertRaises(hc.Refused) as caught:
            install.stage_check(settings(), own=False)
        self.assertEqual(caught.exception.reasons, ["Couldn't read Proxmox: down"])

    def test_resuming(self):
        s = settings()
        vms = [{"vmid": 140, "name": "nixlab", "tags": ""}]
        # The UI machine it made answers at its address; that's fine now.
        self.install(vms, answers=lambda a, p: a == "192.168.1.40").stage_check(s, own=True)
        with self.assertRaises(hc.Refused):
            self.install(vms, answers=lambda a, p: a == "192.168.1.40").stage_check(s, own=False)


class TestStages(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "networks" / "examples").mkdir(parents=True)
        shutil.copy(ROOT / hc.EXAMPLE, self.root / hc.EXAMPLE)
        (self.root / "ui-host").mkdir()
        (self.root / "proxmox").mkdir()
        (self.root / "proxmox" / ".env").write_text("export PROXMOX_TOKEN_SECRET=x\n")
        self.said = []

    def install(self, **prints):
        self.ran = Ran(prints=prints)
        return hc.Install(self.root, out=self.said.append, proxmox=FakeProxmox(), answers=lambda a, p: False,
                          run=self.ran)

    def test_template(self):
        install = self.install()
        install.stage_template(settings(), [{"vmid": VARS["template_vm_id"], "name": "t", "template": True}])
        self.assertEqual(self.ran.calls, [])
        install.stage_template(settings(), [])
        self.assertEqual(self.ran.calls, [[str(self.root / "bootstrap.sh")]])

    def test_ui_machine_and_first_release(self):
        s = settings()
        install = self.install(**{"release list": "No releases yet: nixlab-ui release make\n"})
        install.stage_ui(s)
        playbook = self.ran.calls[0]
        state = self.root / hc.STATE_DIR
        self.assertEqual(playbook[1:], ["playbooks/ui-host.yaml", "-e", f"network_config_dir={state / 'networks'}",
                                        "-e", f"ui_host_networks_from={state / 'networks'}",
                                        "-e", f"ui_host_bootstrap_from={state / 'bootstrap'}"])
        self.assertTrue((state / "networks" / "home.yaml").is_file())
        # The site files go into the network repository with home.yaml.
        self.assertIn(f"api_host: {s['proxmox_host']}", (state / "networks" / "site" / "proxmox.yaml").read_text())
        self.assertIn("default: nixos-2605", (state / "networks" / "site" / "templates.yaml").read_text())
        self.assertEqual((state / "bootstrap" / "proxmox" / ".env").read_text(), "export PROXMOX_TOKEN_SECRET=x\n")
        self.assertEqual(list((state / "bootstrap" / "secrets").iterdir()), [])
        self.assertEqual(self.ran.remote(), ["nixlab-ui release list",
                                             "nixlab-ui release make --code-name first_light --select --by admin"])
        self.assertEqual(self.ran.calls[1][:3], ["ssh", "-i", ""])
        self.assertIn(f"admin@{s['ui_ip']}", self.ran.calls[1])
        # Run again: a release exists.
        install = self.install(**{"release list": "* 2026-12-13.1 first_light\n"})
        install.stage_ui(s)
        self.assertEqual(self.ran.remote(), ["nixlab-ui release list"])

    def test_account(self):
        self.install(**{"user list": "admin  admin  2026-12-13\n"}).stage_account(settings())
        self.assertEqual(self.ran.remote(), ["nixlab-ui user list"])
        self.install(**{"user list": "There are no accounts yet.\n"}).stage_account(settings())
        self.assertEqual(self.ran.remote(), ["nixlab-ui user list", "nixlab-ui user add admin --role admin"])
        self.assertIn("-t", self.ran.calls[1])

    def test_core(self):
        self.install().stage_core(settings())
        self.assertEqual(self.ran.remote(), [
            "nixlab-ui playbook playbooks/deploy-host.yaml -e network=home -e host=openbao",
            "nixlab-ui playbook playbooks/deploy-host.yaml -e network=home -e host=openbao",
            "nixlab-ui playbook playbooks/deploy-host.yaml -e network=home -e host=gitea",
            "nixlab-ui remote gitea"])
        self.install().stage_core(settings(gitea=False))
        self.assertEqual(len(self.ran.remote()), 2)

    def test_handover(self):
        self.install(**{"openbao-pki-root.crt": "-----BEGIN CERTIFICATE-----\nx\n"}).stage_handover(settings())
        self.assertTrue((self.root / hc.STATE_DIR / "home-root.crt").is_file())
        text = "\n".join(self.said)
        for wanted in ("https://nixlab.home.arpa/", "nixlab.home.arpa -> 192.168.1.40",
                       "openbao.home.arpa -> 192.168.1.41", "gitea.home.arpa -> 192.168.1.42", "Download backup"):
            self.assertIn(wanted, text)

    def test_handover_lists_aliases(self):
        install = self.install()
        data = yaml.safe_load(hc.render_home((ROOT / hc.EXAMPLE).read_text(), settings()))
        next(h for h in data["hosts"] if h["name"] == "gitea")["aliases"] = ["git"]
        (install.state_dir / "networks").mkdir(parents=True)
        (install.state_dir / "networks" / "home.yaml").write_text(yaml.safe_dump(data))
        install.stage_handover(settings())
        text = "\n".join(self.said)
        self.assertIn("git.home.arpa -> 192.168.1.42", text)
        self.assertIn("gitea.home.arpa -> 192.168.1.42", text)
        self.assertIn("public_host: gitea.home.arpa", text)

    def test_handover_without_gitea(self):
        self.install().stage_handover(settings(gitea=False))
        text = "\n".join(self.said)
        self.assertNotIn("gitea.home.arpa", text)
        self.assertIn("Remote page", text)

    def test_no_gitea(self):
        data = yaml.safe_load(hc.render_home((ROOT / hc.EXAMPLE).read_text(), settings(gitea=False)))
        self.assertEqual([h["name"] for h in data["hosts"]], ["openbao"])
        self.assertEqual(nc.network_config_errors([{"file": "home", "config": data}], VARS["template_vm_id"],
                                                  VARS["template_ip"]), [])


if __name__ == "__main__":
    unittest.main()
