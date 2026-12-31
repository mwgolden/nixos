"""discard=on on each VM's disks (docs/plans/completed/DISCARD.md): the filters that
work out which drives to change and report the change as waiting for a stop
and start."""

import os
import unittest

import yaml

from test_network_config import network_config as nc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def tasks(path):
    with open(os.path.join(ROOT, path)) as f:
        return yaml.safe_load(f)


def named(task_list, start):
    """The first task whose name starts with start."""
    return next(t for t in task_list if str(t.get("name", "")).startswith(start))

OS = "local-lvm:base-9011-disk-0/vm-902-disk-0,size=20G"
DATA = "local-lvm:vm-902-disk-1,serial=test-ws-data,size=10G"
CLOUDINIT = "local-lvm:vm-902-cloudinit,media=cdrom"


def pending(**drives):
    """A /pending list from slot=value, or slot=(value, pending)."""
    out = []
    for key, value in drives.items():
        if isinstance(value, tuple):
            out.append({"key": key, "value": value[0], "pending": value[1]})
        else:
            out.append({"key": key, "value": value})
    return out


class Changes(unittest.TestCase):
    def changes(self, entries, slots=("scsi0", "scsi1")):
        return nc.proxmox_disk_discard_changes(entries, list(slots))

    def test_adds_discard_and_keeps_the_rest(self):
        result = self.changes(pending(scsi0=OS, scsi1=DATA, ide0=CLOUDINIT))
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["changes"], {
            "scsi0": "local-lvm:base-9011-disk-0/vm-902-disk-0,discard=on,size=20G",
            "scsi1": "local-lvm:vm-902-disk-1,discard=on,serial=test-ws-data,size=10G",
        })

    def test_discard_ignore_is_replaced(self):
        result = self.changes(pending(scsi0="local-lvm:vm-1-disk-0,discard=ignore,size=20G"), ["scsi0"])
        self.assertEqual(result["changes"], {"scsi0": "local-lvm:vm-1-disk-0,discard=on,size=20G"})

    def test_already_on_is_left_out(self):
        self.assertEqual(self.changes(pending(scsi0=OS.replace(",size", ",discard=on,size")), ["scsi0"]),
                         {"changes": {}, "problems": []})

    def test_already_on_next_is_left_out(self):
        on = OS.replace(",size", ",discard=on,size")
        self.assertEqual(self.changes(pending(scsi0=(OS, on)), ["scsi0"])["changes"], {})

    def test_only_the_slots_given(self):
        result = self.changes(pending(scsi0=OS, scsi1=DATA, scsi2="local-lvm:vm-902-disk-2,size=5G"))
        self.assertEqual(sorted(result["changes"]), ["scsi0", "scsi1"])

    def test_cloudinit_cdrom_and_unused_left_alone(self):
        entries = pending(scsi0=OS, ide0=CLOUDINIT, ide2="none,media=cdrom", unused0="local-lvm:vm-902-disk-3")
        result = self.changes(entries, ["scsi0", "ide0", "ide2", "unused0"])
        self.assertEqual(sorted(result["changes"]), ["scsi0"])
        self.assertEqual(result["problems"], [])

    def test_a_cloudinit_drive_on_a_scsi_slot_is_left_alone(self):
        self.assertEqual(self.changes(pending(scsi1="local-lvm:vm-902-cloudinit,media=cdrom"))["changes"], {})

    def test_empty_and_deleted_slots_left_alone(self):
        entries = [{"key": "scsi0", "value": OS}, {"key": "scsi1", "value": DATA, "delete": 1}]
        self.assertEqual(sorted(self.changes(entries)["changes"]), ["scsi0"])
        self.assertEqual(self.changes([], ["scsi0"]), {"changes": {}, "problems": []})

    def test_a_drive_with_no_volume_stops_everything(self):
        # Sent back, local-lvm:20 would make a new 20 GB disk.
        result = self.changes(pending(scsi0=OS, scsi1="local-lvm:20,serial=x"))
        self.assertEqual(result["changes"], {})
        self.assertIn("scsi1 is 'local-lvm:20,serial=x', which names no volume", result["problems"][0])
        self.assertTrue(self.changes(pending(scsi0="none"), ["scsi0"])["problems"])

    def test_a_template_is_refused(self):
        entries = pending(scsi0=OS) + [{"key": "template", "value": 1}]
        result = self.changes(entries, ["scsi0"])
        self.assertEqual(result["changes"], {})
        self.assertIn("template", result["problems"][0])


class Volumes(unittest.TestCase):
    def test_the_next_volume(self):
        entries = pending(scsi0=(OS, OS.replace(",size", ",discard=on,size")), scsi1=DATA)
        self.assertEqual(nc.proxmox_disk_volumes(entries, ["scsi0", "scsi1", "scsi2"]),
                         {"scsi0": "local-lvm:base-9011-disk-0/vm-902-disk-0", "scsi1": "local-lvm:vm-902-disk-1"})

    def test_a_changed_volume_shows(self):
        entries = pending(scsi1=(DATA, "local-lvm:vm-902-disk-9,discard=on,size=10G"))
        self.assertEqual(nc.proxmox_disk_volumes(entries, ["scsi1"]), {"scsi1": "local-lvm:vm-902-disk-9"})


class State(unittest.TestCase):
    def test_a_waiting_discard_is_a_waiting_change(self):
        on = OS.replace(",size", ",discard=on,size")
        state = nc.proxmox_hardware_state(pending(scsi0=(OS, on), scsi1=DATA, cores=2), disks=["scsi0", "scsi1"])
        self.assertTrue(state["pending"])
        self.assertEqual(state["changes"], ["scsi0 discard ignore -> on"])
        self.assertEqual(state["options"]["scsi0.discard"], {"current": "ignore", "next": "on", "pending": True})
        self.assertFalse(state["options"]["scsi1.discard"]["pending"])

    def test_applied_is_not_waiting(self):
        on = OS.replace(",size", ",discard=on,size")
        state = nc.proxmox_hardware_state(pending(scsi0=on), disks=["scsi0"])
        self.assertFalse(state["pending"])
        self.assertEqual(state["options"]["scsi0.discard"]["current"], "on")

    def test_a_disk_not_running_yet_isnt_counted(self):
        entries = [{"key": "scsi1", "pending": DATA}, {"key": "scsi2", "value": DATA, "delete": 1}]
        state = nc.proxmox_hardware_state(entries, disks=["scsi1", "scsi2", "scsi3"])
        self.assertEqual(state["changes"], [])
        self.assertNotIn("scsi1.discard", state["options"])

    def test_without_disks_as_before(self):
        state = nc.proxmox_hardware_state(pending(scsi0=(OS, OS + ",discard=on"), cores=2))
        self.assertFalse(state["pending"])
        self.assertEqual(sorted(state["options"]), ["cores", "cpu", "memory"])

    def test_changes_ignore_the_disk_options(self):
        # proxmox_hardware_changes only compares the keys a deploy wants.
        state = nc.proxmox_hardware_state(pending(scsi0=(OS, OS + ",discard=on"), cores=2), disks=["scsi0"])
        self.assertEqual(nc.proxmox_hardware_changes(state, {"cores": "2"}), {})


class Wiring(unittest.TestCase):
    def test_main_passes_scsi0_and_the_data_disks_in_use(self):
        block = named(tasks("roles/proxmox_vm/tasks/main.yml"), "Create or update VM")["block"]
        include = named(block, "Set the CPU type, cores, memory and disk options")
        self.assertEqual(include["ansible.builtin.include_tasks"], "hardware.yml")
        self.assertNotIn("when", include)  # scsi0 is always there to check
        disks = include["vars"]["proxmox_vm_hardware_disks"]
        self.assertIn("['scsi0']", disks)
        self.assertIn("rejectattr('remove', 'true')", disks)

    def test_hardware_sends_the_disk_changes_and_checks_them(self):
        hw = tasks("roles/proxmox_vm/tasks/hardware.yml")
        note = named(hw, "Note the hardware of VM")["ansible.builtin.set_fact"]
        self.assertIn("disks=proxmox_vm_hardware_disks", note["proxmox_vm_hardware"])
        self.assertIn("proxmox_disk_discard_changes", note["proxmox_vm_disk_discard"])
        check = named(hw, "Check the disk options of VM")
        self.assertIn("proxmox_vm_disk_discard.problems | length == 0", check["ansible.builtin.assert"]["that"])
        send = named(hw, "Note what to send")["ansible.builtin.set_fact"]["proxmox_vm_hardware_send"]
        self.assertIn("combine(proxmox_vm_disk_discard.changes)", send)
        names = [t["name"] for t in hw]
        self.assertLess(names.index(check["name"]), names.index(next(n for n in names if n.startswith("Set "))))
        after = named(hw, "Check VM {{ proxmox_vm_id }}'s disks kept their volumes")
        self.assertIn("proxmox_vm_disk_volumes_before", " ".join(after["ansible.builtin.assert"]["that"]))
        refusal = named(hw, "Require the change to be accepted")["ansible.builtin.assert"]["fail_msg"]
        self.assertIn("VM.Config.Disk", refusal)

    def test_new_data_disks_have_discard(self):
        add = named(tasks("roles/proxmox_vm/tasks/data-disk.yml"), "Add data disk")
        self.assertEqual(add["community.proxmox.proxmox_disk"]["discard"], "on")

    def test_the_template_disk_has_discard(self):
        play = tasks("proxmox/scripts/create-template.yaml")
        create = next(t for p in play for t in p.get("tasks", []) if t.get("name") == "Create NixOS VM")
        self.assertTrue(create["community.proxmox.proxmox_kvm"]["scsi"]["scsi0"].endswith(",discard=on"))


if __name__ == "__main__":
    unittest.main()
