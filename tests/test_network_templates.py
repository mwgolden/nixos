"""Tests for template: in the network files (docs/plans/completed/NIXOS-TEMPLATES.md,
3.3 and 3.7): the validator's checks and the inventory's vm.template.

    .venv/bin/python -m unittest discover -s tests -p test_network_templates.py
"""

import copy
import importlib.util
import pathlib
import unittest

import yaml

from site_fixture import BUILD_ADDRESS, TEMPLATES

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
spec = importlib.util.spec_from_file_location("network_config", ROOT / "plugins" / "filter" / "network_config.py")
nc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nc)
nt_spec = importlib.util.spec_from_file_location("nixos_templates", ROOT / "plugins" / "filter" / "nixos_templates.py")
nt = importlib.util.module_from_spec(nt_spec)
nt_spec.loader.exec_module(nt)


def two_templates():
    """The fixture's templates plus nixos-2611 at VM 9011."""
    templates = copy.deepcopy(TEMPLATES)
    templates["templates"]["nixos-2611"] = {
        "release": "26.11", "vm_id": 9011, "vm_name": "nixos-2611",
        "nixpkgs": {"branch": "nixos-26.11", "rev": "a" * 40,
                    "narHash": "sha256-" + "A" * 43 + "=", "date": "2026-12-15"}}
    return templates


class TemplateKey(unittest.TestCase):
    def setUp(self):
        self.files = [{"file": p.stem, "config": yaml.safe_load(p.read_text())}
                      for p in sorted(FIXTURES.glob("*.yaml"))]
        self.templates = two_templates()

    def network(self, name):
        return next(f["config"] for f in self.files if f["file"] == name)

    def host(self, network, name):
        return next(h for h in self.network(network)["hosts"] if h["name"] == name)

    def errors(self, templates="declared"):
        templates = self.templates if templates == "declared" else templates
        return nc.network_config_errors(self.files, templates, BUILD_ADDRESS)

    def test_fixtures_are_valid_with_templates(self):
        self.assertEqual(self.errors(), [])

    def test_a_declared_template_on_a_host_and_a_network(self):
        self.network("lab")["network"]["template"] = "nixos-2611"
        self.host("lab", "postgres")["template"] = "nixos-2605"
        self.assertEqual(self.errors(), [])

    def test_an_unknown_template_lists_the_declared_ones(self):
        self.host("lab", "postgres")["template"] = "nixos-2511"
        found = self.errors()
        self.assertEqual(len(found), 1, found)
        self.assertIn("host postgres (network lab)", found[0])
        self.assertIn("'nixos-2511' isn't a template in site/templates.yaml", found[0])
        self.assertIn("Declared: nixos-2605, nixos-2611.", found[0])

    def test_an_unknown_template_on_a_network(self):
        self.network("lab")["network"]["template"] = "nope"
        found = self.errors()
        self.assertEqual(len(found), 1, found)
        self.assertIn("networks/lab.yaml: network.template 'nope'", found[0])

    def test_a_template_name_must_be_a_name(self):
        for value in (26.05, "Nixos", "", None, ["nixos-2605"]):
            with self.subTest(value=value):
                self.host("lab", "postgres")["template"] = value
                found = self.errors()
                self.assertEqual(len(found), 1, found)
                self.assertIn("template must be a template's name", found[0])

    def test_without_declared_templates_only_the_form_is_checked(self):
        # Callers that pass only VM IDs (as before templates had names).
        self.host("lab", "postgres")["template"] = "anything"
        self.assertEqual(self.errors(templates=[110]), [])
        self.host("lab", "postgres")["template"] = "Bad Name"
        self.assertEqual(len(self.errors(templates=[110])), 1)

    def test_every_template_id_is_refused_as_a_host_id(self):
        self.host("lab", "postgres")["vm_id"] = 9011
        found = self.errors()
        self.assertEqual(len(found), 1, found)
        self.assertIn("vm_id 9011 is the template's ID", found[0])

    def test_a_scratch_id_is_refused_as_a_host_id(self):
        scratch = {"template_build_vm_id": 998, "template_check_vm_id": 999}
        self.assertEqual(nc.network_config_errors(self.files, self.templates, BUILD_ADDRESS, None, scratch), [])
        for vm_id, key in ((998, "template_build_vm_id"), (999, "template_check_vm_id")):
            with self.subTest(vm_id=vm_id):
                self.host("lab", "postgres")["vm_id"] = vm_id
                found = nc.network_config_errors(self.files, self.templates, BUILD_ADDRESS, None, scratch)
                self.assertEqual(len(found), 1, found)
                self.assertIn(f"vm_id {vm_id} is {key} in the site's settings", found[0])

    def test_a_host_cant_have_a_templates_vm_name(self):
        self.host("lab", "postgres")["name"] = "nixos-template"
        found = [e for e in self.errors() if "VM name" in e]
        self.assertEqual(len(found), 1, found)
        self.assertIn("'nixos-template' is template nixos-2605's VM name in Proxmox", found[0])

    def test_warnings_take_the_templates_too(self):
        self.host("lab", "postgres")["template"] = "nixos-2611"
        nc.network_config_warnings(self.files, self.templates, BUILD_ADDRESS)


class Warnings(unittest.TestCase):
    """F6.3: a template no host uses, and changes that move hosts."""

    def setUp(self):
        self.configs = {p.stem: yaml.safe_load(p.read_text()) for p in sorted(FIXTURES.glob("*.yaml"))}

    def files(self, configs=None):
        return [{"file": k, "config": v} for k, v in (configs or self.configs).items()]

    def unused(self, templates):
        return [w for w in nc.network_config_warnings(self.files(), templates, BUILD_ADDRESS)
                if "has no hosts" in w]

    def test_a_template_with_no_hosts(self):
        found = self.unused(two_templates())
        self.assertEqual(len(found), 1, found)
        self.assertIn("site/templates.yaml: template nixos-2611 has no hosts", found[0])
        self.assertEqual(self.unused(TEMPLATES), [])

    def test_a_template_used_by_one_host_or_a_network(self):
        lab = self.configs["lab"]
        lab["hosts"][0]["template"] = "nixos-2611"
        self.assertEqual(self.unused(two_templates()), [])
        del lab["hosts"][0]["template"]
        lab["network"]["template"] = "nixos-2611"
        # Now nothing on lab takes the default, but home does.
        self.assertEqual(self.unused(two_templates()), [])

    def test_the_default_unused(self):
        for config in self.configs.values():
            config["network"]["template"] = "nixos-2611"
        found = self.unused(two_templates())
        self.assertEqual(len(found), 1, found)
        self.assertIn("template nixos-2605 has no hosts", found[0])

    def test_changing_the_default_counts_the_hosts_it_moves(self):
        new = copy.deepcopy(two_templates())
        new["default"] = "nixos-2611"
        new_configs = copy.deepcopy(self.configs)
        kept = new_configs["lab"]["hosts"][0]
        kept["template"] = "nixos-2605"  # pins its current one
        changes = nc.template_changes(self.configs, new_configs, two_templates(), new)
        hosts = {f"{n}.{h['name']}" for n, c in self.configs.items() for h in c["hosts"]}
        self.assertEqual({c["host"] for c in changes}, hosts - {f"lab.{kept['name']}"})
        self.assertTrue(all((c["old"], c["new"]) == ("nixos-2605", "nixos-2611") for c in changes))
        warnings = nc.template_change_warnings(self.configs, new_configs, two_templates(), new, limit=2)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn(f"changing the default from nixos-2605 to nixos-2611 changes the template of "
                      f"{len(changes)} hosts", warnings[0])
        self.assertIn(f"and {len(changes) - 2} more", warnings[0])

    def test_a_host_or_network_change(self):
        new_configs = copy.deepcopy(self.configs)
        new_configs["lab"]["hosts"][0]["template"] = "nixos-2611"
        name = new_configs["lab"]["hosts"][0]["name"]
        warnings = nc.template_change_warnings(self.configs, new_configs, two_templates(), two_templates())
        self.assertEqual(warnings, [f"host lab.{name}: its template changes from nixos-2605 to nixos-2611. "
                                    "It needs a move (move-template.yaml) before its next deploy."])

    def test_new_and_removed_hosts_arent_changes(self):
        new_configs = copy.deepcopy(self.configs)
        new_configs["lab"]["hosts"].pop()
        new_configs["home"]["hosts"].append(dict(new_configs["home"]["hosts"][0], name="fresh",
                                                 template="nixos-2611"))
        self.assertEqual(nc.template_changes(self.configs, new_configs, two_templates(), two_templates()), [])

    def test_no_change_no_warning(self):
        self.assertEqual(nc.template_change_warnings(self.configs, self.configs, TEMPLATES, TEMPLATES), [])


TEMPLATE_CONFIG = {"template": 1, "ide2": "local-lvm:vm-110-cloudinit,media=cdrom", "tags": "nixlab-template"}


def notes(release, template="nixos-2605", rev="c" * 40):
    return f"nixlab-address: 10.0.0.5 on vmbr1\nnixpkgs: template={template} release={release} rev={rev}"


class ProxmoxChecks(unittest.TestCase):
    """F6.4: the template checks that need what Proxmox has."""

    def setUp(self):
        self.configs = {p.stem: yaml.safe_load(p.read_text()) for p in sorted(FIXTURES.glob("*.yaml"))}
        self.hosts = {f"{n}.{h['name']}": h for n, c in self.configs.items() for h in c["hosts"]}
        self.templates = two_templates()
        self.templates["templates"]["nixos-2705"] = dict(self.templates["templates"]["nixos-2611"],
                                                         release="27.05", vm_id=9012, vm_name="nixos-2705")

    def vms(self, missing=(), runs=None, template_vms=(110, 9011, 9012), states=None):
        """Every host's VM (but missing ones), each noted as running runs
        ({host ID: release}), and the template VMs, each checked unless
        states ({VM ID: unrecorded, built or stale}) says otherwise."""
        runs = runs or {}
        states = states or {}
        by_vm_id = {t["vm_id"]: dict(t, name=n) for n, t in self.templates["templates"].items()}
        out = []
        for vm_id in template_vms:
            config = dict(TEMPLATE_CONFIG)
            state = states.get(vm_id, "checked")
            if state != "unrecorded":
                template = copy.deepcopy(by_vm_id[vm_id])
                if state == "stale":
                    template["nixpkgs"]["rev"] = "0" * 40
                built = nt.record_template_build("", template, "2026-12-01", "", "")
                config["description"] = (nt.record_template_check(built, "2026-12-02", "")
                                         if state != "built" else built)
            out.append({"vmid": vm_id, "name": f"t{vm_id}", "template": 1, "config": config})
        for hid, h in self.hosts.items():
            if hid in missing:
                continue
            config = {"description": notes(runs[hid])} if hid in runs else {}
            out.append({"vmid": h["vm_id"], "name": h["name"], "config": config})
        return out

    def check(self, vms):
        return nc.template_proxmox_errors(self.configs, vms, self.templates)

    def test_all_there(self):
        self.assertEqual(self.check(self.vms()), [])

    def test_recorded_nixpkgs(self):
        self.assertEqual(nc.recorded_nixpkgs(notes("26.05", rev="b" * 40)),
                         {"template": "nixos-2605", "release": "26.05", "rev": "b" * 40, "pinned": True})
        self.assertEqual(nc.recorded_nixpkgs(notes("26.05", rev="channel:" + "b" * 40))["pinned"], False)
        self.assertEqual(nc.recorded_nixpkgs("nixlab-address: 1.2.3.4 on vmbr0"), {})
        self.assertEqual(nc.recorded_nixpkgs(None), {})

    def test_a_template_for_new_hosts_must_exist(self):
        new = next(iter(self.hosts))
        self.hosts[new]["template"] = "nixos-2611"
        found = self.check(self.vms(missing={new}, template_vms=(110,)))
        self.assertEqual(len(found), 1, found)
        self.assertIn(f"template nixos-2611: VM 9011 does not exist, and new hosts ({new}) are cloned from it", found[0])
        self.assertIn("./bootstrap.sh --template nixos-2611", found[0])

    def test_a_template_used_only_by_existing_hosts_may_be_missing(self):
        # Retiring a template (section 6): its hosts run on.
        self.assertEqual(self.check(self.vms(template_vms=())), [])

    def test_a_template_for_new_hosts_must_be_a_template_with_cloud_init(self):
        new = next(iter(self.hosts))
        vms = self.vms(missing={new})
        plain = next(vm for vm in vms if vm["vmid"] == 110)
        plain.pop("template")
        plain["config"].pop("template")
        self.assertIn("VM 110 (t110) isn't a Proxmox template", self.check(vms)[0])
        plain["config"]["template"] = 1
        plain["config"].pop("ide2")
        self.assertIn("VM 110 has no cloud-init drive", self.check(vms)[0])

    def test_releases_only_go_forward(self):
        hid = next(iter(self.hosts))
        found = self.check(self.vms(runs={hid: "26.11"}))
        self.assertEqual(len(found), 1, found)
        self.assertIn(f"host {hid}: its template nixos-2605 is release 26.05, but its VM runs 26.11", found[0])

    def test_one_release_forward_is_a_move_not_an_error(self):
        hid = next(iter(self.hosts))
        self.hosts[hid]["template"] = "nixos-2611"
        self.assertEqual(self.check(self.vms(runs={hid: "26.05"})), [])

    def test_skipping_a_release(self):
        hid = next(iter(self.hosts))
        self.hosts[hid]["template"] = "nixos-2705"
        found = self.check(self.vms(runs={hid: "26.05"}))
        self.assertEqual(len(found), 1, found)
        self.assertIn("moving from 26.05 to 27.05 skips a release", found[0])
        self.hosts[hid]["skip_release_check"] = True
        self.assertEqual(self.check(self.vms(runs={hid: "26.05"})), [])

    def test_through_network_config_proxmox_errors(self):
        hid = next(iter(self.hosts))
        found = nc.network_config_proxmox_errors(self.configs, self.vms(runs={hid: "26.11"}), [
            {"iface": "vmbr0", "type": "bridge"}, {"iface": "vmbr1", "type": "bridge"}], self.templates, "com")
        self.assertTrue(any("Releases only go forward" in e for e in found), found)

    def test_a_new_host_needs_a_checked_template(self):
        # F10.5, decision 13.
        new = next(iter(self.hosts))
        for state in ("unrecorded", "built"):
            found = self.check(self.vms(missing={new}, states={110: state}))
            self.assertEqual(len(found), 1, found)
            self.assertIn(f"template nixos-2605: it is {state}, not checked, and new hosts ({new}) are cloned "
                          "from it. Only a checked template can be used.", found[0])
            self.assertIn("-e template_unchecked=true", found[0])
        self.assertEqual(self.check(self.vms(missing={new}, states={110: "stale"})), [])

    def test_a_move_target_must_be_checked(self):
        hid = next(iter(self.hosts))
        self.hosts[hid]["template"] = "nixos-2611"
        found = self.check(self.vms(runs={hid: "26.05"}, states={9011: "built"}))
        self.assertEqual(len(found), 1, found)
        self.assertIn(f"template nixos-2611: it is built, not checked, and hosts ({hid}) would move to it", found[0])

    def test_existing_hosts_may_stay_on_an_unchecked_template(self):
        # Neither a clone nor a move: nothing is asked of their template.
        hid = next(iter(self.hosts))
        self.assertEqual(self.check(self.vms(runs={hid: "26.05"}, states={110: "unrecorded"})), [])
        # A VM with no record yet is adopted, not moved.
        self.hosts[hid]["template"] = "nixos-2611"
        self.assertEqual(self.check(self.vms(states={9011: "unrecorded"})), [])

    def test_template_unchecked_allows_it(self):
        new = next(iter(self.hosts))
        vms = self.vms(missing={new}, states={110: "built"})
        self.assertEqual(nc.template_proxmox_errors(self.configs, vms, self.templates, True), [])
        ifaces = [{"iface": "vmbr0", "type": "bridge"}, {"iface": "vmbr1", "type": "bridge"}]
        self.assertTrue(any("not checked" in e for e in
                            nc.network_config_proxmox_errors(self.configs, vms, ifaces, self.templates, "com")))
        self.assertFalse(any("not checked" in e for e in
                             nc.network_config_proxmox_errors(self.configs, vms, ifaces, self.templates, "com", True)))

    def test_skip_release_check_is_a_boolean(self):
        files = [{"file": k, "config": v} for k, v in self.configs.items()]
        next(iter(self.hosts.values()))["skip_release_check"] = "yes"
        found = nc.network_config_errors(files, self.templates, BUILD_ADDRESS)
        self.assertEqual(len(found), 1, found)
        self.assertIn("skip_release_check must be true or false", found[0])


class Notes(unittest.TestCase):
    """F8.4: the nixpkgs: line in a VM's notes, written and read back."""

    def test_written_and_read_back_keeping_other_lines(self):
        notes = nc.record_address("My notes\nmore", "10.1.0.12", "vmbr1", "postgres.lab.home.arpa")
        notes = nc.record_nixpkgs(notes, "nixos-2605", "26.05", "c" * 40, pinned=False)
        self.assertIn("My notes\nmore", notes)
        self.assertEqual(nc.recorded_address(notes), {"ip": "10.1.0.12", "bridge": "vmbr1"})
        self.assertEqual(nc.recorded_dns_name(notes), "postgres.lab.home.arpa")
        self.assertEqual(nc.recorded_nixpkgs(notes), {"template": "nixos-2605", "release": "26.05",
                                                      "rev": "c" * 40, "pinned": False})
        self.assertIn(f"rev=channel:{'c' * 40}", notes)

    def test_replaced_not_repeated(self):
        notes = nc.record_nixpkgs("", "nixos-2605", "26.05", "c" * 40, pinned=False)
        notes = nc.record_nixpkgs(notes, "nixos-2611", "26.11", "d" * 40)
        self.assertEqual(notes, f"nixpkgs: template=nixos-2611 release=26.11 rev={'d' * 40}")
        # The address line written afterwards keeps it.
        notes = nc.record_address(notes, "1.2.3.4", "vmbr0")
        self.assertEqual(nc.recorded_nixpkgs(notes)["template"], "nixos-2611")
        self.assertEqual(notes.count("nixpkgs:"), 1)


class Inventory(unittest.TestCase):
    def configs(self):
        return {p.stem: yaml.safe_load(p.read_text()) for p in sorted(FIXTURES.glob("*.yaml"))}

    def test_host_then_network_then_default(self):
        configs = self.configs()
        configs["lab"]["network"]["template"] = "nixos-2611"
        web = next(h for h in configs["lab"]["hosts"] if h["name"] == "postgres")
        web["template"] = "nixos-2605"
        hosts = nc.network_config_inventory(configs)["hosts"]
        self.assertEqual(hosts["lab.postgres"]["template"], "nixos-2605")
        others = [h for i, h in hosts.items() if i.startswith("lab.") and i != "lab.postgres"]
        self.assertTrue(others)
        self.assertEqual({h["template"] for h in others}, {"nixos-2611"})
        self.assertEqual({h["template"] for i, h in hosts.items() if i.startswith("home.")}, {None})


if __name__ == "__main__":
    unittest.main()
