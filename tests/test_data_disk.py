"""Tests for data disks (docs/plans/completed/DATA-DISK.md): the data_disk and
data_disks forms, their mounts and defaults, slots and serials, and the
checks in section 3.7.

    .venv/bin/python -m unittest discover -s tests -p test_data_disk.py
"""

import unittest

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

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


def disks(kind, *entries):
    return nc.resolve_data_disks({"type": kind, "data_disks": list(entries)})


class Slots(unittest.TestCase):
    """proxmox_data_disk_slots (3.3)."""

    def check(self, config, wanted, host="db"):
        return nc.proxmox_data_disk_slots(config, wanted, host)

    PG = "local-lvm:vm-114-disk-1,serial=postgres-data,size=20G"
    PG2 = "bulk:vm-114-disk-2,serial=postgres-data2,size=500G"

    def test_new_vm(self):
        self.assertEqual(self.check({"scsi0": "local-lvm:base-110-disk-0/vm-114-disk-0,size=8G"},
                                    disks("postgres", DISK, {**DISK, "mount": "/b"})), [])

    def test_disks_in_place_and_one_appended(self):
        config = {"scsi1": self.PG}
        self.assertEqual(self.check(config, disks("postgres", DISK, {**DISK, "mount": "/b"})), [])
        self.assertEqual(self.check({**config, "scsi2": self.PG2}, disks("postgres", DISK, {**DISK, "mount": "/b"})), [])

    def test_never_reads_scsi0(self):
        self.assertEqual(self.check({"scsi0": "local-lvm:vm-114-disk-0,serial=postgres-data,size=8G"}, []), [])

    def test_slot_taken_by_the_template(self):
        found = self.check({"scsi1": "local-lvm:vm-114-disk-1,size=4G"}, disks("postgres", DISK))
        self.assertEqual(len(found), 1)
        self.assertIn("scsi1 already holds a disk with no serial", found[0])
        found = self.check({"scsi2": "local-lvm:vm-114-cloudinit,media=cdrom"},
                           disks("postgres", DISK, {**DISK, "mount": "/b"}))
        self.assertIn("scsi2 already holds a disk with no serial (local-lvm:vm-114-cloudinit)", found[0])

    def test_other_serial(self):
        found = self.check({"scsi1": "local-lvm:vm-114-disk-1,serial=gitea-data,size=4G"}, disks("postgres", DISK))
        self.assertIn("already holds the disk gitea-data", found[0])

    def test_entry_deleted_while_attached(self):
        found = self.check({"scsi1": self.PG, "scsi2": self.PG2}, disks("postgres", DISK))
        self.assertEqual(len(found), 1)
        self.assertIn("scsi2 holds the data disk postgres-data2, which the network file no longer lists", found[0])
        self.assertIn("remove-data-disk.yaml -e host=db", found[0])

    def test_unknown_disk_past_the_list_is_left_alone(self):
        self.assertEqual(self.check({"scsi1": self.PG, "scsi3": "local-lvm:vm-114-disk-9,size=1G"},
                                    disks("postgres", DISK)), [])

    def test_marked_remove_while_attached(self):
        found = self.check({"scsi1": self.PG, "scsi2": self.PG2},
                           disks("postgres", DISK, {**DISK, "mount": "/b", "remove": True}))
        self.assertEqual(len(found), 1)
        self.assertIn("scsi2 (postgres-data2) is marked remove: true but is still attached", found[0])

    def test_placeholder_with_an_empty_slot(self):
        self.assertEqual(self.check({"scsi1": self.PG, "scsi3": "bulk:vm-114-disk-3,serial=postgres-data3,size=9G"},
                                    disks("postgres", DISK, {**DISK, "remove": True}, {**DISK, "mount": "/c"})), [])

    def test_reordered_list_passes(self):
        # Serials follow position, so a swap isn't visible here; the mount
        # check before proxmox_vm catches it (3.6).
        config = {"scsi1": self.PG, "scsi2": self.PG2, "scsi3": "bulk:vm-114-disk-3,serial=postgres-data3,size=9G"}
        self.assertEqual(self.check(config, disks("postgres", DISK, {"size_gb": 9, "storage": "bulk", "mount": "/c"},
                                                  {"size_gb": 500, "storage": "bulk", "mount": "/b"})), [])


class ProxmoxVmTasks(unittest.TestCase):
    """roles/proxmox_vm: the list of disks, and the single form the UI host
    passes."""

    def setUp(self):
        import jinja2
        import yaml
        tasks = yaml.safe_load((ROOT / "roles" / "proxmox_vm" / "tasks" / "main.yml").read_text())

        def find(items):
            for item in items:
                if item.get("name") == "Note the data disks":
                    return item
                found = find(item.get("block") or [])
                if found:
                    return found
        self.task = find(tasks)
        self.env = jinja2.Environment()
        self.env.filters["combine"] = lambda a, b: {**a, **b}
        self.env.globals["inventory_hostname"] = "lab.db"
        self.loop = next(t for t in self.walk(tasks) if t.get("name") == "Add or grow the data disks")

    def walk(self, items):
        for item in items:
            yield item
            yield from self.walk(item.get("block") or [])

    def render(self, text, **values):
        import ast
        return ast.literal_eval(self.env.from_string(text).render(**values).strip())

    def test_list(self):
        wanted = disks("postgres", DISK, {**DISK, "mount": "/b", "remove": True})
        found = self.render(self.task["ansible.builtin.set_fact"]["proxmox_vm_disks"],
                            proxmox_vm_data_disks=wanted, proxmox_vm_data_disk={})
        self.assertEqual(found, wanted)
        looped = self.render(self.loop["loop"], proxmox_vm_disks=found)
        self.assertEqual([d["slot"] for d in looped], ["scsi1"])

    def test_single_disk_of_the_ui_host(self):
        single = {"size_gb": 60, "storage": "local-lvm", "serial": "nixlab-ui-data", "setting": "x"}
        found = self.render(self.task["ansible.builtin.set_fact"]["proxmox_vm_disks"],
                            proxmox_vm_data_disks=[], proxmox_vm_data_disk=single)
        self.assertEqual(found, [{**single, "slot": "scsi1", "remove": False}])
        self.assertEqual(self.render(self.loop["loop"], proxmox_vm_disks=found), [{**found[0], "for_host": "lab.db"}])

    def test_none(self):
        self.assertEqual(self.render(self.task["ansible.builtin.set_fact"]["proxmox_vm_disks"],
                                     proxmox_vm_data_disks=[], proxmox_vm_data_disk={}), [])

    def test_host_deploy_passes_the_list(self):
        text = (ROOT / "roles" / "host_deploy" / "tasks" / "main.yml").read_text()
        self.assertIn('proxmox_vm_data_disks: "{{ vm.data_disks }}"', text)
        self.assertNotIn("proxmox_vm_data_disk:", text)


def render_data_disk_nix(**values):
    import jinja2
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=False)
    env.filters["data_disk_mounts"] = nc.data_disk_mounts
    return env.from_string((ROOT / "modules" / "data-disk.nix.j2").read_text()).render(**values)


class DataDiskNix(unittest.TestCase):
    """modules/data-disk.nix.j2 and data_disk_mounts (3.4)."""

    def vm(self, kind, *entries):
        return {"type": kind, "data_disks": disks(kind, *entries)}

    def body(self, text):
        return "\n".join(l for l in text.splitlines() if not l.startswith("#")).strip()

    def test_no_disks(self):
        self.assertEqual(self.body(render_data_disk_nix(vm={"type": "webserver", "data_disks": []})), "{ }")

    def test_no_vm_the_ui_host(self):
        self.assertEqual(self.body(render_data_disk_nix()), "{ }")

    def test_default_path_sets_what_the_role_set(self):
        text = render_data_disk_nix(vm=self.vm("postgres", DISK))
        self.assertIn('''  fileSystems."/var/lib/postgresql" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_postgres-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };''', text)
        self.assertTrue(self.body(text).startswith("{ ... }:\n{"))
        self.assertTrue(self.body(text).endswith("}"))

    def test_every_service_type(self):
        for kind, path in nc.DATA_DISK_MOUNTS.items():
            with self.subTest(kind=kind):
                text = render_data_disk_nix(vm=self.vm(kind, DISK))
                self.assertIn(f'fileSystems."{path}" = {{', text)
                self.assertIn(f"scsi-0QEMU_QEMU_HARDDISK_{kind}-data\"", text)

    def test_custom_service_mount_is_bound_onto_the_service_path(self):
        text = render_data_disk_nix(vm=self.vm("postgres", {**DISK, "mount": "/srv/pg"}))
        self.assertIn('''  fileSystems."/srv/pg" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_postgres-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };''', text)
        self.assertIn('''  fileSystems."/var/lib/postgresql" = {
    device = "/srv/pg";
    fsType = "none";
    options = [ "bind" "nofail" "x-systemd.requires-mounts-for=/srv/pg" ];
  };''', text)

    def test_bind_checked_against_the_disk(self):
        mounts = nc.data_disk_mounts(disks("garage", {**DISK, "mount": "/srv/garage"}))
        self.assertEqual([(m["mount"], m["source"]) for m in mounts], [
            ("/srv/garage", "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_garage-data"),
            ("/var/lib/garage", "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_garage-data")])
        self.assertEqual(mounts[1]["description"], "scsi1 (garage-data) bound from /srv/garage onto /var/lib/garage")

    def test_mount_equal_to_the_default_has_no_bind(self):
        mounts = nc.data_disk_mounts(disks("postgres", {**DISK, "mount": "/var/lib/postgresql"}))
        self.assertEqual([m["mount"] for m in mounts], ["/var/lib/postgresql"])

    def test_eval_has_custom_and_extra_mounts(self):
        import yaml
        hosts = yaml.safe_load((ROOT / "scripts" / "check-eval" / "eval.yaml").read_text())["hosts"]
        pg = next(h for h in hosts if h["type"] == "postgres")
        self.assertEqual([d["mount"] for d in pg["data_disks"]], ["/srv/pg", "/srv/backups"])
        ws = next(h for h in hosts if h["type"] == "workstation")
        self.assertEqual(len(ws["data_disks"]), 2)

    def test_disks_no_service_uses(self):
        text = render_data_disk_nix(vm=self.vm("workstation", DISK, {**DISK, "mount": "/archive"}))
        for serial, path in (("workstation-data", "/data"), ("workstation-data2", "/archive")):
            self.assertIn(f'''  fileSystems."{path}" = {{
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_{serial}";
    fsType = "ext4";
    options = [ "nofail" ];
  }};''', text)
        self.assertNotIn("data-disk-owner", text)

    def test_later_disk_of_a_service_type(self):
        mounts = nc.data_disk_mounts(disks("postgres", DISK, {**DISK, "mount": "/srv/backups"}), "dev")
        self.assertEqual([(m["mount"], m["owner"]) for m in mounts],
                         [("/var/lib/postgresql", ""), ("/srv/backups", "dev")])

    def test_workstation_owner(self):
        text = render_data_disk_nix(vm=self.vm("workstation", DISK, {**DISK, "mount": "/archive"}),
                                    nixos_base_data_disk_owner="dev")
        self.assertIn('''  systemd.services."data-disk-owner-scsi2" = {
    description = "Give dev the data disk at /archive";
    wantedBy = [ "multi-user.target" ];
    unitConfig.RequiresMountsFor = [ "/archive" ];''', text)
        self.assertIn("      chown dev:users /archive\n", text)
        self.assertIn('systemd.services."data-disk-owner-scsi1"', text)

    def test_service_disk_never_given_an_owner(self):
        text = render_data_disk_nix(vm=self.vm("gitea_runner", DISK), nixos_base_data_disk_owner="dev")
        self.assertNotIn("data-disk-owner", text)

    def test_workstation_passes_its_user(self):
        text = (ROOT / "roles" / "workstation" / "tasks" / "configure.yml").read_text()
        self.assertIn('nixos_base_data_disk_owner: "{{ workstation_user }}"', text)

    def test_removed_disk_left_out(self):
        mounts = nc.data_disk_mounts(disks("workstation", {**DISK, "remove": True}))
        self.assertEqual(mounts, [])

    def test_mounts_for_the_check(self):
        self.assertEqual(nc.data_disk_mounts(disks("postgres", DISK)), [{
            "slot": "scsi1", "owner": "", "mount": "/var/lib/postgresql", "device": "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_postgres-data",
            "fs_type": "ext4", "options": ["nofail"],
            "source": "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_postgres-data",
            "description": "scsi1 (postgres-data) at /var/lib/postgresql"}])


class Roles(unittest.TestCase):
    """The roles no longer mount their disk or pass its serial (D1.3)."""

    def test_no_role_mounts_its_disk(self):
        for kind in nc.DATA_DISK_MOUNTS:
            files = list((ROOT / "roles" / kind).rglob("*.nix")) + list((ROOT / "roles" / kind).rglob("*.nix.j2"))
            for path in files:
                with self.subTest(path=str(path.relative_to(ROOT))):
                    self.assertNotIn("QEMU_HARDDISK", path.read_text())

    def test_no_role_passes_the_serial(self):
        for path in (ROOT / "roles").rglob("*.yml"):
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertNotIn("nixos_base_data_disk_serial", path.read_text())

    def test_common_imports_it_and_every_writer_writes_it(self):
        self.assertIn("./data-disk.nix", (ROOT / "modules" / "common.nix").read_text())
        for path in ("roles/nixos_base/tasks/main.yml", "playbooks/tasks/ui-host-configure.yml",
                     "proxmox/scripts/install-nix.yaml", "playbooks/check-eval.yaml", "playbooks/check-template.yaml"):
            with self.subTest(path=path):
                self.assertIn("data-disk.nix", (ROOT / path).read_text())

    def test_nixos_base_formats_every_disk(self):
        import yaml
        tasks = yaml.safe_load((ROOT / "roles" / "nixos_base" / "tasks" / "main.yml").read_text())
        by_name = {t.get("name"): t for t in tasks}
        self.assertIn("rejectattr('remove')", by_name["Note the data disks"]["ansible.builtin.set_fact"]["nixos_base_data_disks"])
        self.assertEqual(by_name["Format data disks"]["loop"], "{{ nixos_base_data_disks }}")
        self.assertFalse(by_name["Format data disks"]["community.general.filesystem"].get("force"))


class MountChanges(unittest.TestCase):
    """The record in the notes and the move check (3.6)."""

    PG = "local-lvm:vm-114-disk-1,serial=postgres-data,size=20G"

    def test_record_and_read_back(self):
        wanted = disks("postgres", DISK, {**DISK, "mount": "/srv/b"}, {**DISK, "mount": "/c", "remove": True})
        notes = nc.record_data_disks("nixlab-address: 10.1.0.12 on vmbr1", wanted)
        self.assertEqual(notes, "nixlab-address: 10.1.0.12 on vmbr1\nnixlab-data-disks: scsi1=/var/lib/postgresql scsi2=/srv/b")
        self.assertEqual(nc.recorded_data_disk_mounts(notes, {}, wanted),
                         {"scsi1": "/var/lib/postgresql", "scsi2": "/srv/b"})
        again = nc.record_data_disks(notes, disks("postgres", {**DISK, "mount": "/srv/pg"}))
        self.assertEqual(again.count("nixlab-data-disks"), 1)
        self.assertIn("nixlab-data-disks: scsi1=/srv/pg", again)

    def test_no_disks_takes_the_line_out(self):
        notes = nc.record_data_disks("a\nnixlab-data-disks: scsi1=/data", [])
        self.assertEqual(notes, "a")
        self.assertEqual(nc.record_data_disks("a", []), "a")

    def test_host_from_before_the_record(self):
        wanted = disks("postgres", {**DISK, "mount": "/srv/pg"})
        self.assertEqual(nc.recorded_data_disk_mounts("nixlab-address: x on y", {"scsi1": self.PG}, wanted),
                         {"scsi1": "/var/lib/postgresql"})
        self.assertEqual(nc.data_disk_mount_changes({"scsi1": "/var/lib/postgresql"}, wanted),
                         [{"slot": "scsi1", "serial": "postgres-data", "old": "/var/lib/postgresql", "new": "/srv/pg"}])

    def test_unmounted_disk_from_before_the_record(self):
        wanted = disks("workstation", {**DISK, "mount": "/projects"})
        config = {"scsi1": "local-lvm:vm-120-disk-1,serial=workstation-data,size=20G"}
        self.assertEqual(nc.recorded_data_disk_mounts("", config, wanted), {})

    def test_new_vm_or_new_disk(self):
        self.assertEqual(nc.recorded_data_disk_mounts("", {}, disks("postgres", DISK)), {})
        wanted = disks("postgres", DISK, {**DISK, "mount": "/srv/b"})
        self.assertEqual(nc.data_disk_mount_changes({"scsi1": "/var/lib/postgresql"}, wanted), [])

    def test_one_changed_among_several(self):
        wanted = disks("workstation", DISK, {**DISK, "mount": "/b2"}, {**DISK, "mount": "/c"})
        recorded = {"scsi1": "/data", "scsi2": "/b", "scsi3": "/c"}
        self.assertEqual([(c["slot"], c["old"], c["new"]) for c in nc.data_disk_mount_changes(recorded, wanted)],
                         [("scsi2", "/b", "/b2")])

    def test_swapped_disks(self):
        wanted = disks("workstation", DISK, {**DISK, "mount": "/c"}, {**DISK, "mount": "/b"})
        recorded = {"scsi1": "/data", "scsi2": "/b", "scsi3": "/c"}
        self.assertEqual([(c["slot"], c["old"], c["new"]) for c in nc.data_disk_mount_changes(recorded, wanted)],
                         [("scsi2", "/b", "/c"), ("scsi3", "/c", "/b")])

    def test_marked_remove_isnt_a_change(self):
        wanted = disks("workstation", DISK, {**DISK, "mount": "/b", "remove": True})
        self.assertEqual(nc.data_disk_mount_changes({"scsi1": "/data", "scsi2": "/elsewhere"}, wanted), [])


class MoveTasks(unittest.TestCase):
    """The move check comes before any disk changes; the flag switches at
    boot and restarts the VM; the record follows the check."""

    def tasks(self, path):
        import yaml

        def walk(items):
            for item in items:
                yield item
                yield from walk(item.get("block") or [])
        return list(walk(yaml.safe_load((ROOT / path).read_text())))

    def test_check_before_any_disk_changes(self):
        names = [t.get("name") for t in self.tasks("roles/proxmox_vm/tasks/main.yml")]
        compare = names.index("Compare the data disks' mounts with the last deploy's")
        refuse = names.index("Refuse to move a data disk's mount without the flag")
        self.assertLess(names.index("Check the data disk slots"), names.index("Add or grow the data disks"))
        self.assertLess(compare, refuse)
        self.assertLess(refuse, names.index("Add or grow the data disks"))
        task = next(t for t in self.tasks("roles/proxmox_vm/tasks/main.yml")
                    if t.get("name") == "Refuse to move a data disk's mount without the flag")
        self.assertIn("not (nixos_base_data_disk_move | default(false) | bool)", task["when"])
        self.assertIn("put the entries back in their old order", task["ansible.builtin.fail"]["msg"])
        # proxmox_vm_info returns the notes in the VM's config, not beside
        # it. Read from beside it, every deploy compared with the fallback
        # for a VM with no record (seen in D5.1).
        compare_task = next(t for t in self.tasks("roles/proxmox_vm/tasks/main.yml")
                            if t.get("name") == "Compare the data disks' mounts with the last deploy's")
        expr = compare_task["ansible.builtin.set_fact"]["proxmox_vm_data_disk_changes"]
        self.assertIn("proxmox_vm_existing.config.description", expr)

    def test_boot_and_restart_with_the_flag(self):
        tasks = self.tasks("roles/nixos_base/tasks/switch.yml")
        names = [t.get("name") for t in tasks]
        switch = next(t for t in tasks if t.get("name") == "Switch to NixOS configuration")
        self.assertIn("'boot' if nixos_base_data_disk_moving | bool else 'switch'", switch["ansible.builtin.command"]["argv"])
        restart = names.index("Restart {{ vm.name }} onto its new data disk mounts")
        self.assertEqual(restart, names.index("Switch to NixOS configuration") + 1)
        # NixOS has no /sbin/shutdown (seen in D5.1).
        self.assertEqual(tasks[restart]["ansible.builtin.reboot"]["search_paths"], ["/run/current-system/sw/bin"])
        self.assertLess(restart, names.index("Check the data disks' mounts"))
        self.assertLess(names.index("Check the data disks' mounts"),
                        names.index("Record the VM's address and DNS name in its Proxmox notes"))
        check = [t.get("name") for t in self.tasks("roles/nixos_base/tasks/data-disk-check.yml")]
        self.assertEqual(check, ["Look at the data disks' mounts", "Check the data disks are mounted"])
        record = tasks[names.index("Record the VM's address and DNS name in its Proxmox notes")]
        self.assertIn("record_data_disks", record["vars"]["notes_new"])


class MarkedForRemoval(unittest.TestCase):
    """remove: true end to end (D2.2): checked, kept in its slot, never
    attached, formatted, mounted or recorded, and the deploy stops while
    its disk is still attached."""

    def setUp(self):
        self.disks = disks("workstation", DISK, {**DISK, "mount": "/scratch", "remove": True},
                           {**DISK, "mount": "/archive"})

    def test_keeps_its_slot(self):
        self.assertEqual([(d["slot"], d["remove"]) for d in self.disks],
                         [("scsi1", False), ("scsi2", True), ("scsi3", False)])

    def test_not_mounted_or_recorded(self):
        self.assertEqual([m["mount"] for m in nc.data_disk_mounts(self.disks)], ["/data", "/archive"])
        self.assertEqual(nc.record_data_disks("", self.disks), "nixlab-data-disks: scsi1=/data scsi3=/archive")
        self.assertNotIn("/scratch", render_data_disk_nix(vm={"type": "workstation", "data_disks": self.disks}))

    def test_deploy_stops_while_attached(self):
        config = {"scsi1": "l:vm-1-disk-1,serial=workstation-data,size=20G",
                  "scsi2": "l:vm-1-disk-2,serial=workstation-data2,size=20G",
                  "scsi3": "l:vm-1-disk-3,serial=workstation-data3,size=20G"}
        found = nc.proxmox_data_disk_slots(config, self.disks, "ws")
        self.assertEqual(len(found), 1)
        self.assertIn("scsi2 (workstation-data2) is marked remove: true but is still attached", found[0])
        del config["scsi2"]
        self.assertEqual(nc.proxmox_data_disk_slots(config, self.disks, "ws"), [])

    def test_not_attached_by_proxmox_vm(self):
        import jinja2
        import yaml
        text = (ROOT / "roles" / "proxmox_vm" / "tasks" / "main.yml").read_text()
        self.assertIn("proxmox_vm_disks | rejectattr('remove', 'true')", text)
        env = jinja2.Environment()
        env.filters["combine"] = lambda a, b: {**a, **b}
        loop = env.from_string("{{ proxmox_vm_disks | rejectattr('remove', 'true') | map('combine', {'for_host': 'h'}) | list }}")
        import ast
        self.assertEqual([d["slot"] for d in ast.literal_eval(loop.render(proxmox_vm_disks=self.disks))], ["scsi1", "scsi3"])


class Removable(unittest.TestCase):
    """proxmox_data_disk_removable (3.10), against Proxmox config fixtures."""

    TAGS = ["nixlab", "net-lab", "type-workstation"]
    REQUIRED = ["nixlab", "net-lab"]

    def check(self, config, wanted, tags=None):
        return nc.proxmox_data_disk_removable(config, wanted, self.TAGS if tags is None else tags, self.REQUIRED)

    def ws(self):
        return disks("workstation", DISK, {**DISK, "mount": "/scratch", "remove": True})

    def full_clone(self):
        return {"scsi0": "local-lvm:vm-120-disk-0,size=8G",
                "scsi1": "local-lvm:vm-120-disk-1,serial=workstation-data,size=20G",
                "scsi2": "bulk:vm-120-disk-2,serial=workstation-data2,size=20G",
                "ide2": "local-lvm:vm-120-cloudinit,media=cdrom", "tags": "nixlab;net-lab"}

    def test_later_disk_on_a_full_clone(self):
        found = self.check(self.full_clone(), self.ws())
        self.assertEqual(found["problems"], [])
        self.assertEqual([(d["slot"], d["volume"]) for d in found["disks"]], [("scsi2", "bulk:vm-120-disk-2")])

    def test_later_disk_on_a_linked_clone(self):
        config = {**self.full_clone(), "scsi0": "local-lvm:base-110-disk-0/vm-120-disk-0,size=8G"}
        self.assertEqual([d["slot"] for d in self.check(config, self.ws())["disks"]], ["scsi2"])

    def test_first_generic_disk(self):
        wanted = disks("workstation", {**DISK, "remove": True})
        self.assertEqual([d["slot"] for d in self.check(self.full_clone(), wanted)["disks"]], ["scsi1"])

    def test_never_scsi0(self):
        wanted = [{**self.ws()[1], "slot": "scsi0", "serial": "workstation-data"}]
        found = self.check({"scsi0": "local-lvm:vm-120-disk-0,serial=workstation-data,size=8G"}, wanted)
        self.assertEqual(found["disks"], [])
        self.assertIn("scsi0 isn't a data disk slot", found["problems"][0])

    def test_cloud_init_drive(self):
        config = {**self.full_clone(), "scsi2": "local-lvm:vm-120-cloudinit,media=cdrom"}
        found = self.check(config, self.ws())
        self.assertEqual(found["disks"], [])
        self.assertIn("scsi2 is the cloud-init drive", found["problems"][0])

    def test_base_image(self):
        for volume in ("local-lvm:base-110-disk-1", "local-lvm:base-110-disk-1/vm-120-disk-2"):
            with self.subTest(volume=volume):
                config = {**self.full_clone(), "scsi2": f"{volume},serial=workstation-data2,size=20G"}
                found = self.check(config, self.ws())
                self.assertEqual(found["disks"], [])
                self.assertIn("template's base image", found["problems"][0])

    def test_serial_doesnt_match(self):
        config = {**self.full_clone(), "scsi2": "bulk:vm-120-disk-2,serial=other-data,size=20G"}
        found = self.check(config, self.ws())
        self.assertEqual(found["disks"], [])
        self.assertIn("holds the disk other-data", found["problems"][0])

    def test_service_disk(self):
        # The network file's checks refuse it first; the playbook checks again.
        wanted = [{**disks("postgres", DISK)[0], "remove": True}]
        found = self.check({"scsi1": "local-lvm:vm-114-disk-1,serial=postgres-data,size=20G"}, wanted)
        self.assertEqual(found["disks"], [])
        self.assertIn("can grow but can't be removed", found["problems"][0])

    def test_template_vm(self):
        found = self.check({**self.full_clone(), "template": 1}, self.ws())
        self.assertEqual(found["disks"], [])
        self.assertIn("the VM is a template", found["problems"][0])

    def test_untagged_vm(self):
        found = self.check(self.full_clone(), self.ws(), tags=["nixlab"])
        self.assertEqual(found["disks"], [])
        self.assertIn("doesn't have the tags net-lab", found["problems"][0])

    def test_already_removed(self):
        config = self.full_clone()
        del config["scsi2"]
        self.assertEqual(self.check(config, self.ws()), {"problems": [], "disks": []})


class RemovePlaybook(unittest.TestCase):
    """playbooks/remove-data-disk.yaml: nothing changes before the checks
    and the confirmation; each play only after the one before it."""

    def setUp(self):
        import yaml
        self.plays = yaml.safe_load((ROOT / "playbooks" / "remove-data-disk.yaml").read_text())

    def names(self, play):
        return [t.get("name") for t in play["tasks"]]

    def task(self, play, name):
        return next(t for t in play["tasks"] if t.get("name") == name)

    def test_plays_in_order(self):
        self.assertEqual([p["name"] for p in self.plays], [
            "Check what to remove", "Set the system without the disks for the next boot", "Detach the disks",
            "Check the {{ host }} VM", "Record what is left"])
        self.assertEqual([p["hosts"] for p in self.plays],
                         ["localhost", "{{ network }}.{{ host }}", "localhost", "{{ network }}.{{ host }}", "localhost"])

    def test_checks_and_confirmation_before_anything_changes(self):
        names = self.names(self.plays[0])
        for earlier in ("Load the network files", "Refuse what can't be removed", "Ask for the host name"):
            self.assertLess(names.index(earlier), names.index("Check the confirmation"))
        confirm = self.task(self.plays[0], "Check the confirmation")["ansible.builtin.assert"]["that"][0]
        self.assertIn("confirm_remove", confirm)
        self.assertIn("== host", confirm)
        self.assertIn("proxmox_data_disk_removable", self.task(self.plays[0], "Note what may be removed")["ansible.builtin.set_fact"]["remove_check"])

    def test_boot_not_switch(self):
        argv = self.task(self.plays[1], "Set the system for the next boot")["ansible.builtin.command"]["argv"]
        self.assertIn("'nixos-rebuild', 'boot'", argv)
        self.assertIn("nixos_base_nixpkgs_args", argv)
        self.assertNotIn("switch", str(self.plays[1]))

    def test_detach_only_after_the_boot_and_a_clean_shutdown(self):
        play = self.plays[2]
        names = self.names(play)
        self.assertEqual(names[0], "Stop unless the VM is set to boot without the disks")
        self.assertIn("remove_boot_set", play["tasks"][0]["when"])
        shutdown = self.task(play, "Shut down the {{ host }} VM")["community.proxmox.proxmox_kvm"]
        self.assertFalse(shutdown["force"])
        self.assertLess(names.index("Require the {{ host }} VM to shut down"), names.index("Detach and delete the disks"))
        detach = self.task(play, "Detach and delete the disks")
        self.assertEqual(detach["loop"], "{{ remove_check.disks }}")
        self.assertEqual(detach["community.proxmox.proxmox_disk"]["state"],
                         "{{ 'detached' if keep_volume | default(false) | bool else 'absent' }}")

    def test_check_and_record_only_after_detach(self):
        self.assertIn("remove_detached", self.plays[3]["tasks"][0]["when"])
        self.assertIn("remove_checked", self.plays[4]["tasks"][0]["when"])
        names = self.names(self.plays[3])
        self.assertLess(names.index("Check the other disks' mounts"), names.index("Note that the VM was checked"))
        record = self.task(self.plays[4], "Record the data disks' mounts in the VM's notes")
        self.assertIn("record_data_disks", record["vars"]["proxmox_vm_api_config"]["description"])


if __name__ == "__main__":
    unittest.main()
