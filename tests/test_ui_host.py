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

import network_config as nc  # noqa: E402
import ui_host  # noqa: E402
sys.path.insert(0, str(ROOT / "tests"))
from site_fixture import write_site  # noqa: E402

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
        self.assertTrue(any("template build's address" in x for x in e), e)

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

    def test_template(self):
        # docs/plans/completed/NIXOS-TEMPLATES.md, 3.13: a declared name, else the default.
        templates = {"default": "nixos-2605", "templates": {"nixos-2605": {"vm_id": 110}, "nixos-2611": {"vm_id": 9011}}}
        files = network_files()
        check = lambda s: ui_host.ui_host_errors(s, files, [110, 9011], "192.168.1.10", None, templates)
        self.assertEqual(check(changed(template="nixos-2611")), [])
        e = check(changed(template="nixos-2511"))
        self.assertTrue(any("template 'nixos-2511' isn't a template in site/templates.yaml. "
                            "Declared: nixos-2605, nixos-2611." in x for x in e), e)
        self.assertTrue(any("template must be a template's name" in x for x in check(changed(template=5))))
        vm = ui_host.ui_host_vm(changed(template="nixos-2611"), files, "vmbr0")["vm"]
        self.assertEqual(vm["template"], "nixos-2611")
        self.assertIsNone(ui_host.ui_host_vm(SETTINGS, files, "vmbr0")["vm"]["template"])

    def test_values(self):
        self.assertTrue(any("vm_id must be" in x for x in errors(changed(vm_id="101"))))
        self.assertTrue(any("cores must be" in x for x in errors(changed(cores=0))))
        self.assertTrue(any("name must be" in x for x in errors(changed(name="NixLab"))))

    def test_admin_keys(self):
        self.assertTrue(any("can't be read" in x for x in errors(keys={"~/.ssh/nixlab_admin.pub": None})))
        e = errors(keys={"~/.ssh/nixlab_admin.pub": "-----BEGIN OPENSSH PRIVATE KEY-----\n"})
        self.assertTrue(any("isn't an SSH public key" in x for x in e), e)


class TestDataDisk(unittest.TestCase):
    """The data disk for /var/lib/nixlab (docs/plans/completed/NIXOS-TEMPLATES.md, 3.12, F2.1)."""

    def test_defaults(self):
        self.assertEqual(ui_host.ui_host_data_disk(SETTINGS, "tpl-store"),
                         {"size_gb": 60, "storage": "local-lvm", "serial": "nixlab-data",
                          "setting": "data_disk.size_gb in ui-host/settings.yaml"})

    def test_storage_falls_back_to_the_template_storage(self):
        self.assertEqual(ui_host.ui_host_data_disk(changed(storage=None), "tpl-store")["storage"], "tpl-store")

    def test_overrides(self):
        disk = ui_host.ui_host_data_disk(changed(data_disk={"size_gb": 100, "storage": "fast"}), "x")
        self.assertEqual((disk["size_gb"], disk["storage"]), (100, "fast"))

    def test_one_override_keeps_the_other_default(self):
        disk = ui_host.ui_host_data_disk(changed(data_disk={"size_gb": 80}), "x")
        self.assertEqual((disk["size_gb"], disk["storage"]), (80, "local-lvm"))

    def test_good_settings_have_no_errors(self):
        self.assertEqual(errors(changed(data_disk={"size_gb": 80, "storage": "local-lvm"})), [])
        self.assertEqual(errors(changed(data_disk={})), [])

    def test_bad_values(self):
        for disk, words in (({"size_gb": 0}, "size_gb must be"), ({"size_gb": "60"}, "size_gb must be"),
                            ({"storage": ""}, "storage must be"), ({"serial": "x"}, "unknown setting 'serial'"),
                            ("60", "must be a mapping")):
            e = errors(changed(data_disk=disk))
            self.assertTrue(any(words in x for x in e), (disk, e))


class TestStateAction(unittest.TestCase):
    """Where /var/lib/nixlab is, and what to do (3.12's table, F2.4)."""

    def action(self, **found):
        return ui_host.ui_host_state_action(found)

    def test_on_the_data_disk(self):
        a = self.action(device="/dev/sdb", target="/var/lib/nixlab", source="/dev/sdb", entries=["nixos"])
        self.assertEqual(a["action"], "none")

    def test_on_the_root_with_a_new_disk(self):
        a = self.action(device="/dev/sdb", target="/", source="/dev/sda2", entries=None)
        self.assertEqual(a["action"], "move")
        self.assertIn("new", a["reason"])

    def test_on_the_root_with_an_empty_disk(self):
        a = self.action(device="/dev/sdb", target="/", source="/dev/sda2", entries=["lost+found"])
        self.assertEqual(a["action"], "move")
        self.assertIn("empty", a["reason"])

    def test_on_the_root_with_a_disk_that_has_files(self):
        a = self.action(device="/dev/sdb", target="/", source="/dev/sda2", entries=["runs", "lost+found", "nixos"])
        self.assertEqual((a["action"], a["files"]), ("stop", ["nixos", "runs"]))
        self.assertIn("never merged", a["reason"])

    def test_disk_missing(self):
        a = self.action(device="", target="/", source="/dev/sda2", entries=None)
        self.assertEqual(a["action"], "stop")
        self.assertIn("isn't attached", a["reason"])

    def test_something_else_mounted_there(self):
        a = self.action(device="/dev/sdb", target="/var/lib/nixlab", source="/dev/sdc", entries=[])
        self.assertEqual(a["action"], "stop")
        self.assertIn("/dev/sdc", a["reason"])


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
    def test_new_clone_is_at_its_own_address(self):
        self.assertEqual(ui_host.ui_host_places(SETTINGS, "", True, "192.168.1.10"),
                         [{"ip": "192.168.1.2", "timeout": 240}])

    def test_cloudinit_address_from_the_home_network(self):
        final = ui_host.ui_host_vm(SETTINGS, network_files(), "vmbr0")["final"]
        self.assertEqual(nc.proxmox_cloudinit_wanted(final),
                         {"ipconfig0": "ip=192.168.1.2/24,gw=192.168.1.1", "nameserver": "192.168.1.1"})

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
        self.assertEqual(place["vm"], {"name": "nixlab", "vm_id": 101, "dns_name": "nixlab.home.arpa", "template": None})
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
        write_site(self.nets)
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


    def reserve(self, openbao=False):
        home = self.nets / "home.yaml"
        data = yaml.safe_load(home.read_text())
        data["network"]["reserved"] = ["192.168.1.2"]
        if openbao:
            data["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
                                  "data_disk": {"size_gb": 10, "storage": "local-lvm"},
                                  "settings": {"tls": "pki", "pki": True}})
            data["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}
        home.write_text(yaml.safe_dump(data))

    def test_no_certificate_without_an_openbao(self):
        self.reserve()
        result = self.run_playbook(changed(admin_key_files=[str(self.key)]))
        self.assertIn("No certificate: network home gets none from an OpenBao with TLS", result.stdout)

    def test_certificate_from_home_openbao(self):
        self.reserve(openbao=True)
        result = self.run_playbook(changed(admin_key_files=[str(self.key)]))
        if (ROOT / "secrets" / "home" / "openbao-tls.crt").is_file():
            self.assertIn("It asks https://192.168.1.20:8200 (pki-nixlab/issue/ui) for a certificate for "
                          "nixlab.home.arpa and 192.168.1.2, with the token in "
                          "secrets/home/openbao-nixlab-ui-pki-token", " ".join(result.stdout.split()))
        else:
            self.assertIn("secrets/home/openbao-tls.crt isn't here yet", result.stdout)


class TestEnv(unittest.TestCase):
    TEXT = ("export PROXMOX_TOKEN_ID=automation\nexport PROXMOX_TOKEN_SECRET=s3cret\n"
            "export NIXOS_INSTALLER_KEY=~/.ssh/installer\nexport NIXOS_INSTALLER_PUBLIC_KEY=\"~/.ssh/installer.pub\"\n"
            "export NIXOS_DEPLOYMENT_PUBLIC_KEY=keys/deploy.pub\nexport NIXOS_DEPLOYMENT_PRIVATE_KEY=/k/deploy\n")

    def test_key_files_move_to_keys(self):
        env = ui_host.ui_host_env(self.TEXT, "/var/lib/nixlab/keys", "/home/m", "/src")
        self.assertIn("export PROXMOX_TOKEN_SECRET=s3cret\n", env["text"])
        self.assertIn("export NIXOS_INSTALLER_PUBLIC_KEY=/var/lib/nixlab/keys/installer.pub\n", env["text"])
        self.assertIn("export NIXOS_DEPLOYMENT_PRIVATE_KEY=/var/lib/nixlab/keys/deploy\n", env["text"])
        files = {f["variable"]: f for f in env["files"]}
        self.assertEqual(files["NIXOS_INSTALLER_KEY"]["src"], "/home/m/.ssh/installer")
        self.assertEqual(files["NIXOS_DEPLOYMENT_PUBLIC_KEY"]["src"], "/src/keys/deploy.pub")
        self.assertTrue(files["NIXOS_DEPLOYMENT_PRIVATE_KEY"]["private"])
        self.assertFalse(files["NIXOS_DEPLOYMENT_PUBLIC_KEY"]["private"])

    def test_home_as_a_variable(self):
        # proxmox/.env is sourced by a shell, so $HOME and ${HOME} work there too.
        text = self.TEXT.replace("~/.ssh/installer", "$HOME/.ssh/installer").replace(
            "keys/deploy.pub", "${HOME}/.ssh/deploy.pub")
        files = {f["variable"]: f for f in ui_host.ui_host_env(text, "/k", "/home/m", "/src")["files"]}
        self.assertEqual(files["NIXOS_INSTALLER_KEY"]["src"], "/home/m/.ssh/installer")
        self.assertEqual(files["NIXOS_DEPLOYMENT_PUBLIC_KEY"]["src"], "/home/m/.ssh/deploy.pub")

    def test_missing_variables_named_values_not(self):
        with self.assertRaises(ValueError) as caught:
            ui_host.ui_host_env("export PROXMOX_TOKEN_SECRET=s3cret\n", "/k")
        self.assertIn("NIXOS_DEPLOYMENT_PRIVATE_KEY", str(caught.exception))
        self.assertNotIn("s3cret", str(caught.exception))

    def test_clashing_names(self):
        text = self.TEXT.replace("/k/deploy", "/other/deploy.pub")
        with self.assertRaises(ValueError):
            ui_host.ui_host_env(text, "/k", "/home/m", "/src")

    def test_a_backup_of_a_ui_machine(self):
        """Its .env names the UI machine's own keys folder; the files are in
        the backup's keys/."""
        text = self.TEXT.replace("/k/deploy", "/var/lib/nixlab/keys/deploy")
        env = ui_host.ui_host_env(text, "/var/lib/nixlab/keys", "/home/m", "/backup")
        files = {f["variable"]: f for f in env["files"]}
        self.assertEqual(files["NIXOS_DEPLOYMENT_PRIVATE_KEY"]["src"], "/backup/keys/deploy")
        self.assertIn("export NIXOS_DEPLOYMENT_PRIVATE_KEY=/var/lib/nixlab/keys/deploy\n", env["text"])

    def test_urls(self):
        for url in ("https://gitea.home.arpa/me/networks.git", "git@github.com:me/networks.git", "ssh://git@h/x"):
            self.assertTrue(ui_host.ui_host_is_url(url), url)
        for path in ("networks", "/home/m/networks", "~/n"):
            self.assertFalse(ui_host.ui_host_is_url(path), path)


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestInstall(unittest.TestCase):
    """playbooks/tasks/ui-host-install.yml on this machine, into a temporary
    home, from a temporary code repository: the code, the network repository
    and the bootstrap set. The virtualenv, front end and service steps are
    turned off; they need the UI machine."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.home = self.dir / "home"
        self.home.mkdir()
        self.repo = self.dir / "code"
        self.repo.mkdir()
        (self.repo / "requirements.txt").write_text("fastapi\n")
        (self.repo / ".gitignore").write_text("secrets/*\nproxmox/.env\n")
        (self.repo / "proxmox").mkdir()
        (self.repo / "proxmox" / "vars.yaml").write_text("x: 1\n")
        self.git("init", "-q", "-b", "main")
        self.commit("first")
        self.nets = self.dir / "nets"
        self.nets.mkdir()
        (self.nets / "home.yaml").write_text("network: {name: home}\n")
        (self.nets / "README.md").write_text("not a network file\n")
        self.boot = self.dir / "boot"
        (self.boot / "proxmox").mkdir(parents=True)
        (self.boot / "secrets" / "home").mkdir(parents=True)
        (self.boot / "secrets" / "home" / "openbao-init.json").write_text("{}\n")
        (self.boot / "keys").mkdir()
        for name in ("installer", "installer.pub", "deploy", "deploy.pub"):
            (self.boot / "keys" / name).write_text(f"{name}\n")
        (self.boot / "proxmox" / ".env").write_text(
            "export PROXMOX_TOKEN_SECRET=test\nexport NIXOS_INSTALLER_KEY=keys/installer\n"
            "export NIXOS_INSTALLER_PUBLIC_KEY=keys/installer.pub\n"
            f"export NIXOS_DEPLOYMENT_PUBLIC_KEY={self.boot}/keys/deploy.pub\n"
            "export NIXOS_DEPLOYMENT_PRIVATE_KEY=keys/deploy\n")
        self.play = self.dir / "play.yaml"
        self.play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "vars": {"ui_host_home": str(self.home), "ui_host_port": 0, "ui_host": {},
                     "vm": {"name": "nixlab"}, "final": {"ip": "127.0.0.1"}},
            "tasks": [{"ansible.builtin.import_tasks": str(ROOT / "playbooks" / "tasks" / "ui-host-install.yml")}],
        }]))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.repo), *args], check=True, capture_output=True,
                              text=True, env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                                                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")).stdout.strip()

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def install(self, networks_from=None, bootstrap_from=None):
        user = pathlib.Path.home().owner()
        extra = {"ui_host_repo": str(self.repo), "ui_host_user": user,
                 "ui_host_as": ["env", f"HOME={self.home}", f"PATH={os.environ['PATH']}"],
                 "ui_host_install_venv": False, "ui_host_install_web": False, "ui_host_install_service": False,
                 "ui_host_networks_from": str(networks_from or ""), "ui_host_bootstrap_from": str(bootstrap_from or "")}
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_FORCE_COLOR="0", TMPDIR=str(self.dir))
        return subprocess.run([str(ANSIBLE_PLAYBOOK), str(self.play), "-e", json.dumps(extra)],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_a_folders_site_files_come_too(self):
        """site/ beside the network files is part of the first commit
        (docs/plans/completed/NIXOS-TEMPLATES.md, F4.4)."""
        (self.nets / "site").mkdir()
        (self.nets / "site" / "proxmox.yaml").write_text("api_host: pve.example\n")
        result = self.install(self.nets, self.boot)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        networks = self.home / "networks"
        self.assertEqual((networks / "site" / "proxmox.yaml").read_text(), "api_host: pve.example\n")
        self.assertEqual(self.git("ls-files", cwd=networks).split(), ["home.yaml", "site/proxmox.yaml"])

    def test_installs_then_never_replaces(self):
        first = self.git("rev-parse", "HEAD")
        result = self.install(self.nets, self.boot)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        code = self.home / "nixos"
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=code), first)
        self.assertFalse((self.dir / f"nixlab-ui-code-{first[:12]}.bundle").exists())

        networks = self.home / "networks"
        self.assertEqual(sorted(p.name for p in networks.iterdir() if p.name != ".git"), ["home.yaml"])
        self.assertEqual(self.git("log", "--format=%an %s", cwd=networks),
                         f"nixlab web UI Network files from {self.nets}")

        env = (code / "proxmox" / ".env").read_text()
        keys = self.home / "keys"
        self.assertIn(f"export NIXOS_DEPLOYMENT_PRIVATE_KEY={keys}/deploy\n", env)
        self.assertIn(f"export NIXOS_DEPLOYMENT_PUBLIC_KEY={keys}/deploy.pub\n", env)
        self.assertIn("export PROXMOX_TOKEN_SECRET=test\n", env)
        self.assertEqual((keys / "deploy").read_text(), "deploy\n")
        self.assertEqual((keys / "deploy").stat().st_mode & 0o777, 0o600)
        self.assertEqual((keys / "deploy.pub").stat().st_mode & 0o777, 0o644)
        self.assertEqual((code / "proxmox" / ".env").stat().st_mode & 0o777, 0o600)
        init = code / "secrets" / "home" / "openbao-init.json"
        self.assertEqual(init.read_text(), "{}\n")
        self.assertEqual(init.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("PROXMOX_TOKEN_SECRET=test", result.stdout)

        # A second run: the code moves on; the network repository and the
        # bootstrap set stay as they were, whatever the sources now hold.
        (self.repo / "proxmox" / "vars.yaml").write_text("x: 2\n")
        second = self.commit("second")
        (self.nets / "lab.yaml").write_text("network: {name: lab}\n")
        (self.boot / "proxmox" / ".env").write_text("export PROXMOX_TOKEN_SECRET=other\n")
        (code / "secrets" / "kept").write_text("made on the UI machine\n")
        result = self.install(self.nets, self.boot)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=code), second)
        self.assertEqual((code / "proxmox" / "vars.yaml").read_text(), "x: 2\n")
        self.assertFalse((networks / "lab.yaml").exists())
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=networks), "1")
        self.assertIn("export PROXMOX_TOKEN_SECRET=test\n", (code / "proxmox" / ".env").read_text())
        self.assertTrue((code / "secrets" / "kept").exists())
        self.assertIn("is already a repository; it is never replaced", result.stdout)
        self.assertIn("the bootstrap set is in place; it is never replaced", result.stdout)

    def test_refuses_uncommitted_code(self):
        (self.repo / "requirements.txt").write_text("changed\n")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uncommitted changes to tracked files", result.stdout)
        self.assertFalse((self.home / "nixos").exists())

    def test_nothing_named_nothing_installed(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertTrue((self.home / "nixos" / "requirements.txt").exists())
        self.assertFalse((self.home / "networks").exists())
        self.assertFalse((self.home / "nixos" / "proxmox" / ".env").exists())
        self.assertIn("networks_from is empty", result.stdout)
        self.assertIn("bootstrap_from is empty", result.stdout)

    def network_repository(self):
        """self.nets as a repository of its own: two commits and a release tag."""
        self.git("init", "-q", "-b", "main", cwd=self.nets)
        self.git("add", "home.yaml", cwd=self.nets)
        self.git("commit", "-q", "-m", "First", cwd=self.nets)
        (self.nets / "lab.yaml").write_text("network: {name: lab}\n")
        self.git("add", "lab.yaml", cwd=self.nets)
        self.git("commit", "-q", "-m", "Add lab", cwd=self.nets)
        self.git("tag", "-a", "2026-12-13.1", "-m", "Code name: first_light", cwd=self.nets)
        return self.git("rev-parse", "HEAD", cwd=self.nets)

    def test_a_repository_keeps_its_history(self):
        head = self.network_repository()
        self.git("remote", "add", "origin", "gitea@192.168.1.4:gitadmin/networks.git", cwd=self.nets)
        result = self.install(networks_from=self.nets)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        networks = self.home / "networks"
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=networks), head)
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=networks), "2")
        self.assertEqual(self.git("tag", cwd=networks), "2026-12-13.1")
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=networks), "main")
        self.assertEqual(self.git("remote", "get-url", "origin", cwd=networks),
                         "gitea@192.168.1.4:gitadmin/networks.git")
        self.assertEqual(networks.stat().st_mode & 0o777, 0o700)
        self.assertFalse((self.home / "networks.bundle").exists())
        self.assertEqual(list(self.dir.glob("nixlab-networks-*")), [])
        self.assertIn("nixlab-ui remote gitea", result.stdout)

    def test_a_url_is_cloned_on_the_workstation(self):
        head = self.network_repository()
        bare = self.dir / "remote.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(self.nets), str(bare)], check=True)
        result = self.install(networks_from=f"file://{bare}")
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        networks = self.home / "networks"
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=networks), head)
        self.assertEqual(self.git("tag", cwd=networks), "2026-12-13.1")
        self.assertEqual(self.git("remote", "get-url", "origin", cwd=networks), f"file://{bare}")
        self.assertEqual(list(self.dir.glob("nixlab-networks-*")), [])

    def test_a_repository_without_a_remote(self):
        self.network_repository()
        result = self.install(networks_from=self.nets)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual(self.git("remote", cwd=self.home / "networks"), "")

    def test_refuses_uncommitted_network_files(self):
        self.network_repository()
        (self.nets / "home.yaml").write_text("network: {name: home, changed: true}\n")
        result = self.install(networks_from=self.nets)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uncommitted changes", result.stdout)
        self.assertFalse((self.home / "networks").exists())

    def test_a_folder_inside_a_repository_is_files(self):
        """networks/ inside a code checkout isn't a repository of its own:
        its files become a first commit, as before."""
        inside = self.repo / "networks"
        inside.mkdir()
        (inside / "home.yaml").write_text("network: {name: home}\n")
        self.commit("networks inside")
        result = self.install(networks_from=inside)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        networks = self.home / "networks"
        self.assertEqual(self.git("log", "--format=%s", cwd=networks), f"Network files from {inside}")

    def test_a_backup_as_the_bootstrap_set(self):
        """An unpacked Download backup: proxmox/.env names the UI machine's
        keys/, the key files are in the backup's keys/, and the accounts
        come too."""
        keys = self.home / "keys"
        (self.boot / "proxmox" / ".env").write_text(
            "export PROXMOX_TOKEN_SECRET=test\n" + "".join(
                f"export {var}={keys}/{name}\n" for var, name in (
                    ("NIXOS_INSTALLER_KEY", "installer"), ("NIXOS_INSTALLER_PUBLIC_KEY", "installer.pub"),
                    ("NIXOS_DEPLOYMENT_PUBLIC_KEY", "deploy.pub"), ("NIXOS_DEPLOYMENT_PRIVATE_KEY", "deploy"))))
        (self.boot / "ui").mkdir()
        (self.boot / "ui" / "users.json").write_text('{"users": {}}\n')
        result = self.install(bootstrap_from=self.boot)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual((keys / "deploy").read_text(), "deploy\n")
        self.assertIn(f"export NIXOS_DEPLOYMENT_PRIVATE_KEY={keys}/deploy\n",
                      (self.home / "nixos" / "proxmox" / ".env").read_text())
        users = self.home / "ui" / "users.json"
        self.assertEqual(users.read_text(), '{"users": {}}\n')
        self.assertEqual(users.stat().st_mode & 0o777, 0o600)


TLS = {"url": "https://192.168.1.20:8200", "ca_file": "secrets/home/openbao-tls.crt",
       "issue": "pki-nixlab/issue/ui", "token_file": "secrets/home/openbao-nixlab-ui-pki-token",
       "names": ["nixlab.home.arpa", "192.168.1.2"]}


def render_configuration(out, tls, on_data_disk=False):
    """The files ui-host.yaml installs in /etc/nixos, with the same variables."""
    import jinja2
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.globals["lookup"] = lambda *a, **k: "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDEPLOY deploy"
    values = dict(ui_host_home="/var/lib/nixlab", ui_host_port=8470, ui_host_allow=["192.168.1.0/24"],
                  ui_host_admin_keys=[KEY.strip()], host_name="nixlab", host_ip="192.168.1.2",
                  host_prefix_length=24, host_gateway="192.168.1.1", host_nameserver="192.168.1.1",
                  final={"ip": "192.168.1.2"}, ui_host_tls=tls, ui_host_state_on_data_disk=on_data_disk)
    for src, dst in (("ui-host/configuration.nix.j2", "configuration.nix"), ("modules/common.nix", "common.nix"),
                     ("modules/network.nix.j2", "network.nix")):
        (out / dst).write_text(env.from_string((ROOT / src).read_text()).render(**values))
    for name in ("ssh-trust.nix", "openbao-client.nix", "pki-trust.nix", "app-settings.nix"):
        (out / name).write_text("{ }\n")
    (out / "state-version.nix").write_text('{ system.stateVersion = "26.11"; }\n')
    (out / "hardware-configuration.nix").write_text(
        '{ fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; }; }\n')
    if tls:
        (out / "nixlab-openbao-ca.crt").write_text("-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n")


class TestTls(unittest.TestCase):
    """Where the UI machine's certificate comes from (roadmap S9.2)."""

    def entry(self):
        return [{"mount": "pki-nixlab", "role": "ui", "domains": ["nixlab.home.arpa"], "ip_cidrs": ["192.168.1.2/32"],
                 "token": {"file": "secrets/home/openbao-nixlab-ui-pki-token"}}]

    def test_from_pki_nixlab(self):
        endpoint = {"url": "https://192.168.1.20:8200", "ca_file": "secrets/home/openbao-tls.crt",
                    "init_file": "x", "via_router": ""}
        self.assertEqual(ui_host.ui_host_tls(self.entry(), endpoint), TLS)

    def test_none(self):
        plain = {"url": "http://192.168.1.20:8200", "ca_file": "", "init_file": "x", "via_router": ""}
        self.assertEqual(ui_host.ui_host_tls([], {"url": "https://x", "ca_file": "c"}), {})
        self.assertEqual(ui_host.ui_host_tls(self.entry(), plain), {})
        self.assertEqual(ui_host.ui_host_tls(self.entry(), {}), {})

    def test_configuration_renders(self):
        out = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out)
        render_configuration(out, TLS)
        text = (out / "configuration.nix").read_text()
        for wanted in ('NIXLAB_UI_LISTEN = "192.168.1.2";', 'NIXLAB_UI_PORT = "443";',
                       'NIXLAB_UI_LOCAL_PORT = "8470";', 'NIXLAB_UI_NAMES = "nixlab.home.arpa,192.168.1.2";',
                       'NIXLAB_UI_PKI_TOKEN = "${home}/nixos/secrets/home/openbao-nixlab-ui-pki-token";',
                       "systemd.timers.nixlab-ui-cert", '"CAP_NET_BIND_SERVICE"', "} // tls;",
                       'runsFrom ++ [ "${home}/nixos/ui/server/tlscert.py" ]'):
            self.assertIn(wanted, text)
        render_configuration(out, {})
        text = (out / "configuration.nix").read_text()
        self.assertIn('NIXLAB_UI_PORT = "8470";', text)
        # The daily pin check, with or without a certificate (3.10).
        for wanted in ("systemd.services.nixlab-pin-check", "systemd.timers.nixlab-pin-check",
                       'ExecStart = "${home}/venv/bin/python -m ui.server.pindrafts";',
                       'runsFrom ++ [ "${home}/nixos/ui/server/pindrafts.py" ]',
                       '"d ${home}/pin-drafts 0700 nixlab nixlab -"'):
            self.assertIn(wanted, text)
        self.assertEqual(text.count('NIXLAB_PIN_DRAFTS = "${home}/pin-drafts";'), 2)  # the UI and the check
        # The OpenBao tokens' daily renewal, with or without a certificate.
        for wanted in ("systemd.services.nixlab-openbao-tokens", "systemd.timers.nixlab-openbao-tokens",
                       'runsFrom ++ [ "${home}/nixos/playbooks/openbao-renew-tokens.yaml" ]',
                       "exec ../venv/bin/ansible-playbook playbooks/openbao-renew-tokens.yaml"):
            self.assertIn(wanted, text)
        for unwanted in ("NIXLAB_UI_LISTEN", "systemd.services.nixlab-ui-cert", "CAP_NET_BIND_SERVICE", "// tls", "openbao-ca"):
            self.assertNotIn(unwanted, text)


class TestDataDiskConfiguration(unittest.TestCase):
    """The data disk is mounted only once the state is on it (F2.2, F2.3)."""

    def render(self, tls, on_data_disk):
        out = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out)
        render_configuration(out, tls, on_data_disk)
        return (out / "configuration.nix").read_text()

    def test_mounted_and_required_when_on_the_data_disk(self):
        text = self.render(TLS, True)
        self.assertIn('fileSystems.${home} = {', text)
        self.assertIn('device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_nixlab-data";', text)
        self.assertIn('options = [ "nofail" ];', text)
        # The UI, its certificate renewal, the pin check and the tokens' renewal all require the mount.
        self.assertEqual(text.count("unitConfig.RequiresMountsFor = [ home ];"), 4)

    def test_without_a_certificate_the_ui_the_pin_check_and_the_tokens_renewal_require_it(self):
        self.assertEqual(self.render({}, True).count("unitConfig.RequiresMountsFor = [ home ];"), 3)

    def test_not_mounted_while_the_state_is_on_the_root_disk(self):
        text = self.render(TLS, False)
        self.assertNotIn("fileSystems", text)
        self.assertNotIn("RequiresMountsFor", text)

    def test_state_tasks_parse(self):
        tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "ui-host-state.yml").read_text())
        names = [t["name"] for t in tasks]
        self.assertIn("Stop for a person to look", names)
        fmt = next(t for t in tasks if t["name"].startswith("Format"))
        # Only a disk with no file system is formatted.
        self.assertIn("fstype | length == 0", fmt["when"])

    def test_playbook_passes_the_disk_and_finds_the_state(self):
        text = (ROOT / "playbooks" / "ui-host.yaml").read_text()
        self.assertIn("proxmox_vm_data_disk: \"{{ ui_host | ui_host_data_disk(nixlab_site.disk_storage) }}\"", text)
        configure = (ROOT / "playbooks" / "tasks" / "ui-host-configure.yml").read_text()
        self.assertLess(configure.index("tasks/ui-host-state.yml"), configure.index("Install the UI machine's configuration"))


def _task_names(tasks):
    """Every task's name, inside blocks and rescues too, in order."""
    names = []
    for t in tasks:
        names.append(t.get("name", ""))
        for key in ("block", "rescue", "always"):
            names += _task_names(t.get(key) or [])
    return names


class TestStateMove(unittest.TestCase):
    """The move of /var/lib/nixlab to the data disk, its rollback and the
    removal of the old copy (3.12, F2.5-F2.7)."""

    def tasks(self, name):
        return yaml.safe_load((ROOT / "playbooks" / "tasks" / name).read_text())

    def test_order_in_the_playbook(self):
        configure = (ROOT / "playbooks" / "tasks" / "ui-host-configure.yml").read_text()
        order = [configure.index(x) for x in ("tasks/ui-host-state.yml", "Install the UI machine's configuration",
                                               "tasks_from: switch")]
        self.assertEqual(order, sorted(order))
        text = (ROOT / "playbooks" / "ui-host.yaml").read_text()
        text = text[text.index("- name: Configure the UI machine"):]
        order = [text.index(x) for x in ("tasks/ui-host-configure.yml", "tasks/ui-host-move-state.yml",
                                          "tasks/ui-host-old-state.yml", "tasks/ui-host-install.yml")]
        self.assertEqual(order, sorted(order))
        self.assertIn("when: ui_host_state.action == 'move'", text)

    def test_refuses_while_a_run_holds_a_lock_before_stopping_anything(self):
        names = _task_names(self.tasks("ui-host-move-state.yml"))
        self.assertLess(names.index("Require no run in progress"), names.index("Stop the UI and its timers"))
        self.assertLess(names.index("Require no old copy"), names.index("Stop the UI and its timers"))
        text = (ROOT / "playbooks" / "tasks" / "ui-host-move-state.yml").read_text()
        self.assertIn('flock -n -x "$f" true', text)

    def test_copy_is_checked_by_content(self):
        text = (ROOT / "playbooks" / "tasks" / "ui-host-move-state.yml").read_text()
        self.assertIn("rsync -aHAX --numeric-ids {{ ui_host_home }}/ {{ ui_host_move_staging }}/", text)
        self.assertIn("--dry-run --checksum --itemize-changes", text)

    def test_both_failures_put_things_back(self):
        tasks = self.tasks("ui-host-move-state.yml")
        blocks = [t for t in tasks if "block" in t]
        self.assertEqual(len(blocks), 2)
        copy, switch = blocks
        self.assertIn("Start the UI again", _task_names(copy["rescue"]))
        rescue = _task_names(switch["rescue"])
        for name in ("Unmount the data disk", "Put the old state back", "Install the configuration without the mount",
                     "Switch back to the generation from before the move", "Start the UI again", "Report the rollback"):
            self.assertIn(name, rescue)
        # The rollback goes to the recorded generation, never --rollback.
        text = (ROOT / "playbooks" / "tasks" / "ui-host-move-state.yml").read_text()
        self.assertIn("--switch-generation", text)
        self.assertNotIn("--rollback", text)

    def test_checks_compare_before_and_after(self):
        text = (ROOT / "playbooks" / "tasks" / "ui-host-move-state.yml").read_text()
        self.assertIn("loop: [selected, runs, networks, head]", text)
        self.assertIn("ui_host_move_test_fail", text)
        # As root, git refuses nixlab's repository unless told it's safe; the
        # check would then compare two empty values.
        self.assertNotIn("git -C", text)
        self.assertEqual(text.count("git -c safe.directory='*' -C"), 4)

    def test_old_state_removed_only_from_the_data_disk(self):
        tasks = self.tasks("ui-host-old-state.yml")
        names = _task_names(tasks)
        self.assertLess(names.index("Require the state to be on the data disk"), names.index("Remove the old state"))
        require = next(t for t in tasks if t["name"] == "Require the state to be on the data disk")
        self.assertIn("ui_host_state_found.source == ui_host_state_found.device", require["ansible.builtin.assert"]["that"])

    def test_a_new_clone_keeps_no_old_copy(self):
        tasks = self.tasks("ui-host-move-state.yml")
        remove = next(t for t in tasks if t.get("name") == "Remove the old directory of a new clone")
        self.assertEqual(remove["when"], ["ui_host_new_clone | default(false) | bool",
                                          "ui_host_move_before.installed == 'no'"])
        self.assertIn('ui_host_new_clone: "{{ proxmox_vm_new_clone }}"',
                      (ROOT / "playbooks" / "ui-host.yaml").read_text())

    def test_rsync_is_installed(self):
        self.assertIn("pkgs.rsync", (ROOT / "ui-host" / "configuration.nix.j2").read_text())


@unittest.skipUnless(os.environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to evaluate with Nix")
class TestNixConfiguration(unittest.TestCase):
    """Renders the files ui-host.yaml installs in /etc/nixos, with the same
    variables, and evaluates the system they make, with and without a
    certificate to get."""

    def evaluate(self, tls, on_data_disk=False):
        out = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out)
        render_configuration(out, tls, on_data_disk)
        system = ('(f.inputs.nixpkgs.lib.nixosSystem { system = "x86_64-linux"; '
                  'modules = [ /cfg/configuration.nix ]; }).config')
        expr = (f'let f = builtins.getFlake "path:/repo"; c = {system}; in {{ '
                'drv = c.system.build.toplevel.drvPath; user = c.users.users.nixlab.home; '
                'keys = c.users.users.admin.openssh.authorizedKeys.keys; '
                'exec = c.systemd.services.nixlab-ui.serviceConfig.ExecStart; '
                'env = c.systemd.services.nixlab-ui.environment; '
                'caps = c.systemd.services.nixlab-ui.serviceConfig.AmbientCapabilities or []; '
                'cert = c.systemd.services.nixlab-ui-cert.environment or {}; '
                'certExec = c.systemd.services.nixlab-ui-cert.serviceConfig.ExecStart or ""; '
                'timer = c.systemd.timers.nixlab-ui-cert.wantedBy or []; '
                'ca = builtins.hasAttr "nixlab/openbao-ca.crt" c.environment.etc; '
                'rules = c.networking.firewall.extraInputRules; nixld = c.programs.nix-ld.enable; '
                'mount = c.fileSystems."/var/lib/nixlab".device or ""; '
                'uiRequires = c.systemd.services.nixlab-ui.unitConfig.RequiresMountsFor or []; '
                'certRequires = c.systemd.services.nixlab-ui-cert.unitConfig.RequiresMountsFor or []; '
                'pinExec = c.systemd.services.nixlab-pin-check.serviceConfig.ExecStart; '
                'pinEnv = c.systemd.services.nixlab-pin-check.environment; '
                'pinTimer = c.systemd.timers.nixlab-pin-check.wantedBy; '
                'pinRequires = c.systemd.services.nixlab-pin-check.unitConfig.RequiresMountsFor or []; '
                'tokensExec = c.systemd.services.nixlab-openbao-tokens.serviceConfig.ExecStart; '
                'tokensUser = c.systemd.services.nixlab-openbao-tokens.serviceConfig.User; '
                'tokensTimer = c.systemd.timers.nixlab-openbao-tokens.wantedBy; '
                'tokensRequires = c.systemd.services.nixlab-openbao-tokens.unitConfig.RequiresMountsFor or []; }')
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
        self.assertEqual(got["pinExec"], "/var/lib/nixlab/venv/bin/python -m ui.server.pindrafts")
        self.assertEqual(got["pinEnv"]["NIXLAB_PIN_DRAFTS"], "/var/lib/nixlab/pin-drafts")
        self.assertEqual(got["env"]["NIXLAB_PIN_DRAFTS"], "/var/lib/nixlab/pin-drafts")
        self.assertEqual(got["pinTimer"], ["timers.target"])
        self.assertIn("ansible-playbook playbooks/openbao-renew-tokens.yaml", got["tokensExec"])
        self.assertEqual((got["tokensUser"], got["tokensTimer"]), ("nixlab", ["timers.target"]))
        return got

    def test_evaluates(self):
        got = self.evaluate({})
        self.assertEqual(got["env"]["NIXLAB_UI_PORT"], "8470")
        self.assertNotIn("NIXLAB_UI_LISTEN", got["env"])
        self.assertEqual((got["caps"], got["cert"], got["timer"], got["ca"]), ([], {}, [], False))
        self.assertEqual((got["mount"], got["uiRequires"], got["pinRequires"]), ("", [], []))

    def test_evaluates_with_the_state_on_the_data_disk(self):
        got = self.evaluate(TLS, on_data_disk=True)
        self.assertEqual(got["mount"], "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_nixlab-data")
        self.assertEqual(got["uiRequires"], ["/var/lib/nixlab"])
        self.assertEqual(got["certRequires"], ["/var/lib/nixlab"])
        self.assertEqual(got["pinRequires"], ["/var/lib/nixlab"])
        self.assertEqual(got["tokensRequires"], ["/var/lib/nixlab"])

    def test_evaluates_with_a_certificate(self):
        got = self.evaluate(TLS)
        env = got["env"]
        self.assertEqual((env["NIXLAB_UI_LISTEN"], env["NIXLAB_UI_PORT"], env["NIXLAB_UI_LOCAL_PORT"]),
                         ("192.168.1.2", "443", "8470"))
        self.assertEqual(env["NIXLAB_UI_TLS_CERT"], "/var/lib/nixlab/tls/cert.pem")
        self.assertEqual(got["caps"], ["CAP_NET_BIND_SERVICE"])
        self.assertEqual(got["cert"]["NIXLAB_UI_PKI_ISSUE"], "pki-nixlab/issue/ui")
        self.assertEqual(got["cert"]["NIXLAB_UI_PKI_CA"], "/etc/nixlab/openbao-ca.crt")
        self.assertEqual(got["certExec"], "/var/lib/nixlab/venv/bin/python -m ui.server.tlscert")
        self.assertEqual(got["timer"], ["timers.target"])
        self.assertTrue(got["ca"])


if __name__ == "__main__":
    unittest.main()
