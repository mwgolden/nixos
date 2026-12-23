"""Tests for the ownership functions in plugins/filter/network_config.py:
tags, orphans, and what destroying a network deletes.

    .venv/bin/python -m unittest discover -s tests
"""

import importlib.util
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
spec = importlib.util.spec_from_file_location(
    "network_config", ROOT / "plugins" / "filter" / "network_config.py")
nc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nc)


def inventory():
    configs = {p.stem: yaml.safe_load(p.read_text()) for p in FIXTURES.glob("*.yaml")}
    return nc.network_config_inventory(configs)


def vm(vmid, name, tags="", description="", **config):
    return {"vmid": vmid, "name": name, "config": dict(tags=tags, description=description, **config)}


class Tags(unittest.TestCase):
    def test_tags_for_a_host(self):
        self.assertEqual(nc.nixlab_tags(inventory()["hosts"]["lab.postgres"]),
                         ["nixlab", "net-lab", "type-postgres"])

    def test_merge_keeps_other_tags_and_replaces_ours(self):
        merged = nc.proxmox_tags_merge("backup;nixlab;net-home;type-postgres",
                                       ["nixlab", "net-lab", "type-postgres"])
        self.assertEqual(merged, "backup;nixlab;net-lab;type-postgres")

    def test_merge_untagged(self):
        self.assertEqual(nc.proxmox_tags_merge(None, ["nixlab", "net-lab", "type-router"]),
                         "nixlab;net-lab;type-router")

    def test_order_does_not_matter(self):
        # Proxmox stores tags sorted: a VM tagged by an earlier deploy
        # must not be tagged again on every deploy.
        stored = "net-home;nixlab;type-nats"
        merged = nc.proxmox_tags_merge(stored, ["nixlab", "net-home", "type-nats"])
        self.assertTrue(nc.proxmox_tags_same(merged, stored))
        self.assertFalse(nc.proxmox_tags_same(merged, "net-lab;nixlab;type-nats"))
        self.assertFalse(nc.proxmox_tags_same(merged, ""))


class ClonedFromATemplate(unittest.TestCase):
    """F13.7: a clone copies its template's tags and notes. The template's
    own record comes off it, so the host isn't taken for a template."""

    TEMPLATE_NOTES = ("nixlab-template: nixos-2611 release=26.11 rev=1fbe61b built=2026-12-21 "
                      "run=terminal iso=nixos-installer-nixos-2611-ggkff4xvkx1l.iso\n"
                      "nixlab-template-checked: 2026-12-21 run=terminal")

    def test_a_fresh_clone_loses_the_tag_and_the_notes(self):
        self.assertEqual(nc.proxmox_template_record_cleared(
            {"tags": "nixlab-template;tpl-nixos-2611", "description": self.TEMPLATE_NOTES}),
            {"tags": "tpl-nixos-2611", "delete": "description"})

    def test_other_tags_and_lines_are_kept(self):
        notes = "backup nightly\n" + self.TEMPLATE_NOTES + "\nnixlab-address: 10.9.0.11 on vmbr2"
        got = nc.proxmox_template_record_cleared(
            {"tags": "backup;nixlab-template;tpl-nixos-2611", "description": notes})
        self.assertEqual(got, {"tags": "backup;tpl-nixos-2611",
                               "description": "backup nightly\nnixlab-address: 10.9.0.11 on vmbr2"})

    def test_only_template_tags_removes_the_tags(self):
        self.assertEqual(nc.proxmox_template_record_cleared({"tags": "nixlab-template"}), {"delete": "tags"})

    def test_a_template_without_a_record_changes_nothing(self):
        self.assertEqual(nc.proxmox_template_record_cleared({"tags": "", "description": ""}), {})
        self.assertEqual(nc.proxmox_template_record_cleared({}), {})

    def test_a_host_record_is_left_alone(self):
        notes = "nixlab-address: 192.168.1.18 on vmbr0\nnixpkgs: template=nixos-2605 release=26.05 rev=channel:cf9d2fb"
        self.assertEqual(nc.template_notes_cleared(notes), notes)
        self.assertTrue(nc.proxmox_tags_same(nc.template_tags_cleared("net-home;nixlab;tpl-nixos-2605;type-nats"),
                                             "net-home;nixlab;tpl-nixos-2605;type-nats"))

    def test_the_record_after_a_switch(self):
        # template-record.yml: cleared, then the host's own record.
        tags = nc.proxmox_tags_merge(nc.template_tags_cleared("net-test;nixlab;nixlab-template;tpl-nixos-2611;type-web"),
                                     ["tpl-nixos-2611"])
        self.assertTrue(nc.proxmox_tags_same(tags, "net-test;nixlab;tpl-nixos-2611;type-web"))
        self.assertFalse(nc._vm_summary({"vmid": 902, "name": "test-web", "config": {"tags": tags}}).get("template_vm"))


class TemplateTags(unittest.TestCase):
    """F8.3: tpl- is a project kind (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4)."""

    def test_the_pre_switch_tags_keep_the_template_tag(self):
        merged = nc.proxmox_tags_merge("backup;nixlab;net-home;tpl-nixos-2605;type-nats",
                                       nc.nixlab_tags(inventory()["hosts"]["lab.postgres"]))
        self.assertTrue(nc.proxmox_tags_same(merged, "backup;nixlab;net-lab;tpl-nixos-2605;type-postgres"))

    def test_one_template_tag_at_a_time_and_other_tags_kept(self):
        stored = "backup;nixlab;net-home;tpl-nixos-2605;tpl-stray;type-nats"
        merged = nc.proxmox_tags_merge(stored, [nc.template_tag("nixos-2611")])
        self.assertTrue(nc.proxmox_tags_same(merged, "backup;nixlab;net-home;tpl-nixos-2611;type-nats"), merged)

    def test_the_template_tag_alone_on_an_untagged_vm(self):
        self.assertEqual(nc.proxmox_tags_merge("", ["tpl-nixos-2605"]), "tpl-nixos-2605")

    def test_summary_reads_it(self):
        vm = {"vmid": 118, "name": "nats", "config": {"tags": "nixlab;net-home;tpl-nixos-2605;type-nats"}}
        self.assertEqual(nc._vm_summary(vm)["template"], "nixos-2605")
        self.assertEqual(nc._vm_summary({"vmid": 1, "name": "x"})["template"], "")

    def test_it_is_a_project_tag(self):
        self.assertTrue(nc._is_managed_tag("tpl-nixos-2605"))
        self.assertFalse(nc._is_managed_tag("template"))


class TemplateVmsAreNeverHosts(unittest.TestCase):
    """F10.6: a template's VM, its build or its check VM is never pruned or
    destroyed with a network, whatever else it is tagged."""

    def test_not_an_orphan_or_destroyed(self):
        vms = [{"vmid": 990, "name": "stray", "config": {"tags": "nixlab;net-lab;nixlab-template;tpl-x"}},
               {"vmid": 999, "name": "check-x", "config": {"tags": "nixlab;net-lab;nixlab-template-check"}},
               {"vmid": 991, "name": "gone", "config": {"tags": "nixlab;net-lab;type-webserver"}}]
        found = nc.network_config_ownership(inventory(), "lab", vms)
        self.assertEqual([v["vmid"] for v in found["orphans"]], [991])
        self.assertEqual([v["vmid"] for v in nc.network_config_destroy_order(inventory(), "lab", vms)], [991])
        self.assertTrue(nc._vm_summary(vms[0])["template_vm"])


class Ownership(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()

    def check(self, network, vms):
        return nc.network_config_ownership(self.inv, network, vms)

    def test_declared_and_tagged_is_fine(self):
        r = self.check("lab", [vm(112, "postgres", "nixlab;net-lab;type-postgres"),
                               vm(113, "router", "nixlab;net-lab;type-router")])
        self.assertEqual(r, {"orphans": [], "moved": [], "untagged": [], "conflicts": []})

    def test_removed_from_file_is_an_orphan(self):
        r = self.check("lab", [vm(120, "oldapp", "nixlab;net-lab;type-webserver",
                                  "nixlab-address: 10.1.0.20 on vmbr1")])
        self.assertEqual([(o["vmid"], o["type"], o["address"]["ip"]) for o in r["orphans"]],
                         [(120, "webserver", "10.1.0.20")])
        self.assertEqual(r["conflicts"], [])

    def test_orphan_holding_a_declared_address(self):
        r = self.check("lab", [vm(120, "oldpg", "nixlab;net-lab;type-postgres",
                                  "nixlab-address: 10.1.0.12 on vmbr1")])
        self.assertEqual([(c["name"], c["used_by"]) for c in r["conflicts"]], [("oldpg", "lab.postgres")])

    def test_moved_to_another_file_is_not_an_orphan(self):
        # gitea is declared in home.yaml but still tagged for lab.
        r = self.check("lab", [vm(114, "gitea", "nixlab;net-lab;type-gitea")])
        self.assertEqual(r["orphans"], [])
        self.assertEqual([(m["name"], m["declared_in"]) for m in r["moved"]], [("gitea", "home")])

    def test_untagged_declared_host(self):
        r = self.check("lab", [vm(112, "postgres")])
        self.assertEqual([u["name"] for u in r["untagged"]], ["postgres"])
        self.assertEqual(r["orphans"], [])

    def test_untagged_unknown_vm_is_ignored(self):
        r = self.check("lab", [vm(300, "someone-elses", "backup")])
        self.assertEqual(r, {"orphans": [], "moved": [], "untagged": [], "conflicts": []})

    def test_other_networks_tags_are_ignored(self):
        r = self.check("lab", [vm(120, "oldapp", "nixlab;net-home;type-webserver")])
        self.assertEqual(r["orphans"], [])

    def test_same_name_other_id_is_an_orphan(self):
        r = self.check("lab", [vm(212, "postgres", "nixlab;net-lab;type-postgres")])
        self.assertEqual([o["vmid"] for o in r["orphans"]], [212])


class DestroyOrder(unittest.TestCase):
    def test_tagged_only_routers_last_skip_moved(self):
        vms = [vm(113, "router", "nixlab;net-lab;type-router"),
               vm(112, "postgres", "nixlab;net-lab;type-postgres"),
               vm(120, "oldapp", "nixlab;net-lab;type-webserver"),
               vm(114, "gitea", "nixlab;net-lab;type-gitea"),     # moved to home
               vm(130, "unmanaged"),
               vm(111, "webserver", "nixlab;net-home;type-webserver")]
        order = nc.network_config_destroy_order(inventory(), "lab", vms)
        self.assertEqual([v["name"] for v in order], ["postgres", "oldapp", "router"])


class BridgeUsers(unittest.TestCase):
    def test_finds_cards_on_the_bridge(self):
        vms = [vm(113, "router", net0="virtio=AA,bridge=vmbr0", net1="virtio=BB,bridge=vmbr1"),
               vm(112, "postgres", net0="virtio=CC,bridge=vmbr1,firewall=1"),
               vm(111, "webserver", net0="virtio=DD,bridge=vmbr10")]
        self.assertEqual(nc.proxmox_bridge_users(vms, "vmbr1"), ["router", "postgres"])


if __name__ == "__main__":
    unittest.main()
