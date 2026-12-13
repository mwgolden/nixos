"""The UI machine's settings checks (plugins/filter/ui_host.py) and
playbooks/ui-host.yaml up to the point it would read Proxmox
(docs/plans/HOME-CORE-ROADMAP.md, S8.1).

    .venv/bin/python -m unittest tests.test_ui_host

The playbook runs against fixture network files and a temporary settings
file, and with no Proxmox token, so it can't reach Proxmox: each case stops
at the settings check, before anything is read or changed there.

With NIXLAB_TEST_NIX=1, the UI machine's NixOS configuration is also
rendered and evaluated with the flake's nixpkgs, in the project image's nix
stage (nixos-lab:nix, which bootstrap.sh builds). It downloads nixpkgs.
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

import ui_host  # noqa: E402

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGq3x0b2uTzL7Wj9f0m1Jx8bJq2y1lY0y4Q0wJ7sX0aB nixlab admin\n"
SETTINGS = {"vm_id": 101, "name": "nixlab", "ip": "192.168.1.2", "network": "home", "cores": 2,
            "memory_mb": 4096, "storage": "local-lvm", "admin_key_files": ["~/.ssh/nixlab_admin.pub"]}


def network_files(reserved=("192.168.1.2",)):
    files = []
    for path in sorted(FIXTURES.glob("*.yaml")):
        config = yaml.safe_load(path.read_text())
        if config["network"].get("type") == "home":
            config["network"]["reserved"] = list(reserved)
        files.append({"file": path.stem, "config": config})
    return files


def errors(settings=None, files=None, keys=None):
    return ui_host.ui_host_errors(settings if settings is not None else SETTINGS,
                                  files if files is not None else network_files(), 110, "192.168.1.10",
                                  keys if keys is not None else {"~/.ssh/nixlab_admin.pub": KEY})


def changed(**kw):
    s = copy.deepcopy(SETTINGS)
    for k, v in kw.items():
        if v is None:
            s.pop(k)
        else:
            s[k] = v
    return s


class TestSettings(unittest.TestCase):
    def test_good_settings(self):
        self.assertEqual(errors(), [])

    def test_address_must_be_reserved(self):
        (e,) = errors(files=network_files(reserved=()))
        self.assertIn("isn't in reserved: in home.yaml", e)

    def test_address_and_id_clear_of_every_host(self):
        files = network_files()
        host = files[0]["config"]["hosts"][0]
        e = errors(changed(vm_id=int(host["vm_id"])), files)
        self.assertTrue(any(f"is host {files[0]['file']}.{host['name']}'s" in x for x in e), e)
        files[0]["config"]["hosts"][0] = dict(host, ip="192.168.1.2")
        self.assertTrue(any("ip 192.168.1.2 is host" in x for x in errors(files=files)))

    def test_not_the_template(self):
        self.assertTrue(any("template's." in x for x in errors(changed(vm_id=110))))
        e = errors(changed(ip="192.168.1.10"), network_files(reserved=("192.168.1.10",)))
        self.assertTrue(any("template's address" in x for x in e), e)

    def test_network_must_be_a_home_one(self):
        lab = next(f["file"] for f in network_files() if f["config"]["network"]["type"] != "home")
        self.assertTrue(any("isn't a home network" in x for x in errors(changed(network=lab))))
        self.assertTrue(any("has no file" in x for x in errors(changed(network="nowhere"))))

    def test_address_in_the_network(self):
        e = errors(changed(ip="10.9.9.9"), network_files(reserved=("10.9.9.9",)))
        self.assertTrue(any("isn't in network home's" in x for x in e), e)
        self.assertTrue(any("not an IPv4 address" in x for x in errors(changed(ip="nixlab"))))

    def test_required_and_unknown(self):
        e = errors(changed(admin_key_files=None, colour="blue"))
        self.assertTrue(any("admin_key_files is required" in x for x in e))
        self.assertTrue(any("unknown setting 'colour'" in x for x in e))
        self.assertEqual(ui_host.ui_host_errors([], [], 110, "x"), ["ui-host/settings.yaml must be a mapping of settings."])

    def test_values(self):
        self.assertTrue(any("vm_id must be" in x for x in errors(changed(vm_id="101"))))
        self.assertTrue(any("cores must be" in x for x in errors(changed(cores=0))))
        self.assertTrue(any("name must be" in x for x in errors(changed(name="NixLab"))))

    def test_admin_keys(self):
        self.assertTrue(any("can't be read" in x for x in errors(keys={"~/.ssh/nixlab_admin.pub": None})))
        e = errors(keys={"~/.ssh/nixlab_admin.pub": "-----BEGIN OPENSSH PRIVATE KEY-----\n"})
        self.assertTrue(any("isn't an SSH public key" in x for x in e), e)


class TestProxmox(unittest.TestCase):
    def test_free_or_already_this_machine(self):
        self.assertEqual(ui_host.ui_host_proxmox_errors(SETTINGS, [{"vmid": 110, "name": "nixos-template"}]), [])
        self.assertEqual(ui_host.ui_host_proxmox_errors(SETTINGS, [{"vmid": 101, "name": "nixlab"}]), [])

    def test_someone_elses_vm(self):
        (e,) = ui_host.ui_host_proxmox_errors(SETTINGS, [{"vmid": 101, "name": "UbuntuSVR04"}])
        self.assertIn("named 'UbuntuSVR04'", e)
        (e,) = ui_host.ui_host_proxmox_errors(SETTINGS, [{"vmid": 140, "name": "nixlab"}])
        self.assertIn("already exists as VM 140", e)

    def test_must_be_untagged(self):
        (e,) = ui_host.ui_host_proxmox_errors(SETTINGS, [{"vmid": 101, "name": "nixlab", "tags": "net-home;nixlab"}])
        self.assertIn("untagged", e)


class TestPlaces(unittest.TestCase):
    def test_new_clone_is_at_the_template_address(self):
        self.assertEqual(ui_host.ui_host_places(SETTINGS, "", True, "192.168.1.10"),
                         [{"ip": "192.168.1.10", "timeout": 240}])

    def test_existing_vm_own_address_first(self):
        places = ui_host.ui_host_places(SETTINGS, "", False, "192.168.1.10")
        self.assertEqual([p["ip"] for p in places], ["192.168.1.2", "192.168.1.10"])
        self.assertEqual(places[0]["timeout"], 60)

    def test_recorded_address_first(self):
        notes = "kept line\nnixlab-address: 192.168.1.3 on vmbr0\n"
        places = ui_host.ui_host_places(SETTINGS, notes, False, "192.168.1.10")
        self.assertEqual([p["ip"] for p in places], ["192.168.1.3", "192.168.1.2", "192.168.1.10"])

    def test_final_place_from_the_home_network(self):
        place = ui_host.ui_host_vm(SETTINGS, network_files(), "vmbr0")
        self.assertEqual(place["vm"], {"name": "nixlab", "vm_id": 101, "dns_name": "nixlab.home.arpa"})
        final = place["final"]
        self.assertEqual((final["ip"], final["prefix_length"], final["gateway"], final["via_router"]),
                         ("192.168.1.2", 24, "192.168.1.1", ""))
        self.assertEqual(place["allow"], ["192.168.1.0/24"])


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestPlaybook(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.nets = self.dir / "networks"
        self.nets.mkdir()
        for f in FIXTURES.glob("*.yaml"):
            shutil.copy(f, self.nets)
        self.key = self.dir / "admin.pub"
        self.key.write_text(KEY)

    def run_playbook(self, settings):
        path = self.dir / "settings.yaml"
        path.write_text(yaml.safe_dump(settings))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("ANSIBLE_", "NIXLAB_", "PROXMOX_", "NIXOS_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_FORCE_COLOR="0")
        return subprocess.run(
            [str(ANSIBLE_PLAYBOOK), "playbooks/ui-host.yaml", "-e", "nixlab_lock=false",
             "-e", f"network_config_dir={self.nets}", "-e", f"ui_host_settings_file={path}",
             "-e", "ui_host_check_only=true"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_stops_when_the_address_isnt_reserved(self):
        result = self.run_playbook(changed(admin_key_files=[str(self.key)]))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("isn't in reserved: in home.yaml", result.stdout)
        self.assertNotIn("Read the VMs in Proxmox", result.stdout)

    def test_reads_the_key_files(self):
        home = self.nets / "home.yaml"
        home.write_text(home.read_text().replace("reserved: []", "reserved: [192.168.1.2]"))
        result = self.run_playbook(changed(admin_key_files=[str(self.dir / "missing.pub")]))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing.pub can't be read", result.stdout)
        self.assertNotIn("isn't in reserved", result.stdout)


@unittest.skipUnless(os.environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to evaluate with Nix")
class TestNixConfiguration(unittest.TestCase):
    """Renders the files ui-host.yaml installs in /etc/nixos, with the same
    variables, and evaluates the system they make."""

    def render(self, out):
        import jinja2
        env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
        env.globals["lookup"] = lambda *a, **k: "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDEPLOY deploy"
        values = dict(ui_host_home="/var/lib/nixlab", ui_host_port=8470, ui_host_allow=["192.168.1.0/24"],
                      ui_host_admin_keys=[KEY.strip()], host_name="nixlab", host_ip="192.168.1.2",
                      host_prefix_length=24, host_gateway="192.168.1.1", host_nameserver="192.168.1.1")
        for src, dst in (("ui-host/configuration.nix.j2", "configuration.nix"), ("modules/common.nix", "common.nix"),
                         ("modules/network.nix.j2", "network.nix")):
            (out / dst).write_text(env.from_string((ROOT / src).read_text()).render(**values))
        for name in ("ssh-trust.nix", "openbao-client.nix", "pki-trust.nix"):
            (out / name).write_text("{ }\n")
        (out / "hardware-configuration.nix").write_text(
            '{ fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; }; }\n')

    def test_evaluates(self):
        out = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out)
        self.render(out)
        system = ('(f.inputs.nixpkgs.lib.nixosSystem { system = "x86_64-linux"; '
                  'modules = [ /cfg/configuration.nix ]; }).config')
        expr = (f'let f = builtins.getFlake "path:/repo"; c = {system}; in {{ '
                'drv = c.system.build.toplevel.drvPath; user = c.users.users.nixlab.home; '
                'keys = c.users.users.admin.openssh.authorizedKeys.keys; '
                'exec = c.systemd.services.nixlab-ui.serviceConfig.ExecStart; '
                'rules = c.networking.firewall.extraInputRules; nixld = c.programs.nix-ld.enable; }')
        result = subprocess.run(
            ["docker", "run", "--rm", "-v", f"{ROOT}:/repo:ro", "-v", f"{out}:/cfg:ro", "nixos-lab:nix",
             "nix", "--extra-experimental-features", "nix-command flakes", "eval", "--json", "--impure",
             "--expr", expr], capture_output=True, text=True, timeout=1200)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        got = json.loads(result.stdout)
        self.assertIn("-nixos-system-nixlab-", got["drv"])
        self.assertEqual(got["user"], "/var/lib/nixlab")
        self.assertIn(KEY.strip(), got["keys"])
        self.assertIn("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDEPLOY deploy", got["keys"])
        self.assertEqual(got["exec"], "/var/lib/nixlab/venv/bin/python -m ui.server")
        self.assertIn("ip saddr 192.168.1.0/24 tcp dport 443 accept", got["rules"])
        self.assertTrue(got["nixld"])


if __name__ == "__main__":
    unittest.main()
