"""Tests for data disks (docs/plans/DATA-DISK.md): the data_disk and
data_disks forms, their mounts and defaults, slots and serials, and the
checks in section 3.7.

    .venv/bin/python -m unittest discover -s tests -p test_data_disk.py
"""

import unittest

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 20, "storage": "local-lvm"}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def add(self, kind="workstation", name="disky", vm_id=966, ip="10.1.0.66", **extra):
        entry = {"name": name, "type": kind, "vm_id": vm_id, "ip": ip, **extra}
        self.configs["lab"]["hosts"].append(entry)
        return entry

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def assertError(self, text):
        found = self.errors()
        self.assertTrue(any("host disky (" in e and text in e for e in found), f"no error with {text!r} in {found}")

    def assertNoErrors(self):
        found = [e for e in self.errors() if "host disky (" in e]
        self.assertEqual(found, [])

    def assertWarning(self, text):
        found = self.warnings()
        self.assertTrue(any("host disky (" in w and text in w for w in found), f"no warning with {text!r} in {found}")

    def assertNoWarning(self, text):
        found = self.warnings()
        self.assertFalse(any("host disky (" in w and text in w for w in found), f"a warning with {text!r} in {found}")


class Tables(unittest.TestCase):
    def test_every_required_type_has_a_default_mount(self):
        self.assertLessEqual(set(nc.DATA_DISK_TYPES), set(nc.DATA_DISK_MOUNTS))
        self.assertEqual(set(nc.DATA_DISK_MOUNTS) - set(nc.DATA_DISK_TYPES), {"gitea_runner"})
        self.assertLessEqual(set(nc.DATA_DISK_MOUNTS), set(nc.HOST_TYPES))

    def test_serials_fit_proxmox(self):
        for kind in set(nc.HOST_TYPES) - {nc.TRANSIT_GATEWAY}:  # which has no disks
            self.assertLessEqual(len(f"{kind}-data{nc.DATA_DISKS_MAX}"), 20, kind)


class Resolve(unittest.TestCase):
    def test_short_form_on_a_type_that_uses_the_disk(self):
        disks = nc.resolve_data_disks({"type": "postgres", "data_disk": dict(DISK)})
        self.assertEqual(disks, [{"slot": "scsi1", "serial": "postgres-data", "size_gb": 20, "storage": "local-lvm",
                                  "mount": "/var/lib/postgresql", "service_path": "/var/lib/postgresql",
                                  "remove": False}])

    def test_list_form_slots_serials_and_mounts(self):
        disks = nc.resolve_data_disks({"type": "postgres", "data_disks": [
            {**DISK, "mount": "/srv/pg"}, {"size_gb": 500, "storage": "bulk", "mount": "/srv/backups"},
            {**DISK, "mount": "/scratch", "remove": True}]})
        self.assertEqual([(d["slot"], d["serial"], d["mount"], d["service_path"], d["remove"]) for d in disks], [
            ("scsi1", "postgres-data", "/srv/pg", "/var/lib/postgresql", False),
            ("scsi2", "postgres-data2", "/srv/backups", "", False),
            ("scsi3", "postgres-data3", "/scratch", "", True)])

    def test_type_without_a_service_path(self):
        disks = nc.resolve_data_disks({"type": "workstation", "data_disk": dict(DISK)})
        self.assertEqual((disks[0]["mount"], disks[0]["service_path"]), ("/data", ""))

    def test_optional_disk_type(self):
        disks = nc.resolve_data_disks({"type": "gitea_runner", "data_disk": dict(DISK)})
        self.assertEqual((disks[0]["mount"], disks[0]["service_path"]), ("/var/lib/docker", "/var/lib/docker"))
        self.assertEqual(nc.resolve_data_disks({"type": "gitea_runner"}), [])

    def test_inventory_has_both(self):
        files = load_networks()
        lab = next(f["config"] for f in files if f["file"] == "lab")
        lab["hosts"].append({"name": "disky", "type": "workstation", "vm_id": 966, "ip": "10.1.0.66",
                             "data_disks": [dict(DISK), {**DISK, "mount": "/archive", "remove": True}]})
        lab["hosts"].append({"name": "gone", "type": "workstation", "vm_id": 967, "ip": "10.1.0.67",
                             "data_disks": [{**DISK, "remove": True}]})
        hosts = nc.network_config_inventory({f["file"]: f["config"] for f in files})["hosts"]
        vm = hosts["lab.disky"]
        self.assertEqual([d["serial"] for d in vm["data_disks"]], ["workstation-data", "workstation-data2"])
        self.assertEqual(vm["data_disk"], vm["data_disks"][0])
        self.assertEqual(hosts["lab.gone"]["data_disk"], {})


class Checks(Base):
    def test_short_and_list_forms_are_valid(self):
        self.add(data_disk=dict(DISK))
        self.add(name="disky2", vm_id=967, ip="10.1.0.67",
                 data_disks=[dict(DISK), {**DISK, "mount": "/archive"}])
        self.assertNoErrors()
        self.assertEqual([e for e in self.errors() if "disky2" in e], [])

    def test_both_forms(self):
        self.add(data_disk=dict(DISK), data_disks=[dict(DISK)])
        self.assertError("has both data_disk and data_disks")

    def test_list_shape(self):
        self.add(data_disks=[])
        self.assertError("data_disks must be a list of 1 to 8")

    def test_too_many(self):
        self.add(data_disks=[dict(DISK)] + [{**DISK, "mount": f"/d{i}"} for i in range(8)])
        self.assertError("data_disks must be a list of 1 to 8")

    def test_entry_not_a_mapping(self):
        self.add(data_disks=["big"])
        self.assertError("data_disks[0] must be a mapping")

    def test_unknown_key(self):
        self.add(data_disk={**DISK, "fs": "xfs"})
        self.assertError("data_disk has keys it doesn't use: fs")

    def test_size_and_storage(self):
        self.add(data_disks=[{"size_gb": 0, "storage": 3}])
        self.assertError("data_disks[0].size_gb must be a whole number")
        self.assertError("data_disks[0].storage must name a Proxmox storage")

    def test_short_form_keeps_its_messages(self):
        self.add(data_disk={"size_gb": "big", "storage": "local-lvm"})
        self.assertError("data_disk.size_gb must be a whole number")

    def test_required_type_still_needs_one(self):
        self.add(kind="kafka")
        self.assertError("a kafka host needs a data_disk")

    def test_later_disk_needs_a_mount(self):
        self.add(data_disks=[dict(DISK), dict(DISK)])
        self.assertError("data_disks[1] needs a mount")

    def test_later_removed_disk_needs_no_mount(self):
        self.add(data_disks=[dict(DISK), {**DISK, "remove": True}])
        self.assertNoErrors()

    def test_remove_must_be_true(self):
        self.add(data_disks=[dict(DISK), {**DISK, "mount": "/a", "remove": "yes"}])
        self.assertError("data_disks[1].remove must be true")

    def test_service_disk_cant_be_removed(self):
        self.add(kind="postgres", data_disk={**DISK, "remove": True})
        self.assertError("can grow but can't be removed")

    def test_optional_service_disk_cant_be_removed(self):
        self.add(kind="gitea_runner", data_disk={**DISK, "remove": True})
        self.assertError("can grow but can't be removed")

    def test_generic_first_disk_can_be_removed(self):
        self.add(data_disk={**DISK, "remove": True})
        self.assertNoErrors()

    def test_later_service_type_disk_can_be_removed(self):
        self.add(kind="postgres", data_disks=[dict(DISK), {**DISK, "mount": "/srv/backups", "remove": True}])
        self.assertNoErrors()

    def test_service_disk_can_grow(self):
        self.add(kind="postgres", data_disk={"size_gb": 500, "storage": "local-lvm"})
        self.assertNoErrors()

    def test_custom_service_mount(self):
        self.add(kind="postgres", data_disk={**DISK, "mount": "/srv/pg"})
        self.assertNoErrors()

    def test_service_mount_equal_to_default(self):
        self.add(kind="postgres", data_disk={**DISK, "mount": "/var/lib/postgresql"})
        self.assertNoErrors()

    def test_service_mount_inside_its_path(self):
        self.add(kind="postgres", data_disk={**DISK, "mount": "/var/lib/postgresql/disk"})
        self.assertError("bind-mounted into itself")

    def test_service_mount_elsewhere_and_over_var_lib(self):
        self.add(kind="garage", data_disk={**DISK, "mount": "/srv"})
        self.add(kind="garage", name="disky2", vm_id=967, ip="10.1.0.67", data_disk={**DISK, "mount": "/var/lib"})
        self.assertNoErrors()
        self.assertTrue(any("disky2" in e and "/var/lib would hide" in e for e in self.errors()))

    def test_same_mount_twice(self):
        self.add(data_disks=[dict(DISK), {**DISK, "mount": "/data"}])
        self.assertError("are mounted at the same path")

    def test_nested_mounts(self):
        self.add(data_disks=[dict(DISK), {**DISK, "mount": "/data/fast"}])
        self.assertError("can't be mounted inside each other")

    def test_later_disk_inside_service_path(self):
        self.add(kind="postgres", data_disks=[{**DISK, "mount": "/srv/pg"},
                                              {**DISK, "mount": "/var/lib/postgresql/wal"}])
        self.assertError("data folder (/var/lib/postgresql)")

    def test_removed_disk_doesnt_conflict(self):
        self.add(data_disks=[dict(DISK), {**DISK, "mount": "/data", "remove": True}])
        self.assertNoErrors()

    def test_warning_for_a_disk_nothing_uses(self):
        self.add(data_disk=dict(DISK))
        self.assertWarning("is mounted at /data; nothing on a workstation uses it")

    def test_no_warning_with_a_mount(self):
        self.add(data_disk={**DISK, "mount": "/projects"})
        self.assertNoWarning("nothing on a workstation uses it")

    def test_no_warning_on_a_service_type(self):
        self.add(kind="postgres", data_disk=dict(DISK))
        self.assertNoWarning("nothing on a")


class Mounts(unittest.TestCase):
    def problem(self, path, users=("admin",)):
        return nc.data_disk_mount_problem(path, users)

    def test_good(self):
        for path in ("/data", "/data/projects", "/srv/pg", "/var/lib/thing", "/home/dev/scratch", "/a.b_c-d"):
            self.assertEqual(self.problem(path, ("admin", "dev")), "", path)

    def test_shape(self):
        for path in (3, None):
            self.assertIn("must be a path", self.problem(path))
        self.assertIn("can't be /", self.problem("/"))
        for path in ("data", "/data/", "//data", "/data//x", "/data/./x", "/data/../etc", "/da ta", "/dä"):
            self.assertIn("must be an absolute path", self.problem(path), path)

    def test_system_trees(self):
        for path in ("/nix", "/nix/store", "/boot", "/etc/foo", "/usr", "/proc", "/sys", "/dev", "/run/x", "/tmp",
                     "/bin", "/sbin", "/lib", "/lib64"):
            self.assertIn("belongs to the system", self.problem(path), path)
        self.assertEqual(self.problem("/nixos"), "")

    def test_hiding(self):
        for path in ("/var", "/var/lib", "/root", "/home", "/home/admin"):
            self.assertIn("would hide the files", self.problem(path), path)
        self.assertIn("would hide the files", self.problem("/home/dev", ("admin", "dev")))
        self.assertEqual(self.problem("/home/other"), "")

    def test_workstation_user_home(self):
        files = load_networks()
        lab = next(f["config"] for f in files if f["file"] == "lab")
        lab["hosts"].append({"name": "disky", "type": "workstation", "vm_id": 966, "ip": "10.1.0.66",
                             "settings": {"user": "sam"}, "data_disk": {**DISK, "mount": "/home/sam"}})
        found = nc.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP)
        self.assertTrue(any("disky" in e and "/home/sam would hide" in e for e in found), found)


if __name__ == "__main__":
    unittest.main()
