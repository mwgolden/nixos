"""A template move (docs/plans/completed/NIXOS-TEMPLATES.md, section 4; feature F14):
the preflight's decisions and that it changes nothing.

    .venv/bin/python -m unittest discover -s tests -p test_move.py
"""

import pathlib
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixos_templates as nt  # noqa: E402

PIN_2605 = {"branch": "nixos-26.05", "rev": "c" * 40, "narHash": "sha256-a=", "date": "2026-09-18"}
PIN_2605_NEW = {"branch": "nixos-26.05", "rev": "d" * 40, "narHash": "sha256-b=", "date": "2026-11-30"}
PIN_2611 = {"branch": "nixos-26.11", "rev": "e" * 40, "narHash": "sha256-c=", "date": "2026-12-20"}
T2605 = {"name": "nixos-2605", "release": "26.05", "vm_id": 110, "nixpkgs": PIN_2605}
T2605_NEW = dict(T2605, nixpkgs=PIN_2605_NEW)
T2611 = {"name": "nixos-2611", "release": "26.11", "vm_id": 9011, "nixpkgs": PIN_2611}
T2705 = {"name": "nixos-2705", "release": "27.05", "vm_id": 9012,
         "nixpkgs": dict(PIN_2611, branch="nixos-27.05", rev="f" * 40)}
ON_2605 = nt.nixpkgs_record(T2605)
ON_2611 = nt.nixpkgs_record(T2611)
VERSION_2605 = "26.05.20260918.ccccccc (Yarara)"


class MovePlan(unittest.TestCase):
    """F14.2: what a run does, judged from what the VM records."""

    def plan(self, recorded, wanted, version=VERSION_2605, **kw):
        return nt.move_plan(recorded, wanted, version, **kw)

    def test_a_move_to_the_next_release(self):
        plan = self.plan(ON_2605, T2611)
        self.assertEqual(plan["errors"], [])
        self.assertEqual((plan["kind"], plan["from_template"], plan["from_release"], plan["to_template"],
                          plan["to_release"]), ("move", "nixos-2605", "26.05", "nixos-2611", "26.11"))

    def test_backwards_is_refused(self):
        plan = self.plan(ON_2611, T2605)
        self.assertEqual(plan["kind"], "")
        self.assertIn("Releases only go forward", plan["errors"][0])

    def test_a_skipped_release_is_refused_unless_the_host_allows_it(self):
        plan = self.plan(ON_2605, T2705)
        self.assertEqual(plan["kind"], "")
        self.assertIn("skips a release", plan["errors"][0])
        self.assertIn("skip_release_check: true", plan["errors"][0])
        self.assertEqual(self.plan(ON_2605, T2705, skip_release_check=True)["kind"], "move")

    def test_the_same_release_isnt_a_move(self):
        plan = self.plan(ON_2605, T2605_NEW)
        self.assertEqual(plan["kind"], "")
        self.assertIn("-e nixos_update=true", plan["errors"][0])

    def test_an_update_to_a_newer_pin(self):
        plan = self.plan(ON_2605, T2605_NEW, update=True)
        self.assertEqual((plan["kind"], plan["errors"]), ("update", []))

    def test_an_update_to_the_same_pin_has_nothing_to_do(self):
        plan = self.plan(ON_2605, T2605, update=True)
        self.assertIn("nothing to update", plan["errors"][0])

    def test_an_update_never_goes_back(self):
        plan = self.plan(nt.nixpkgs_record(T2605_NEW), T2605, update=True)
        self.assertIn("never moves back", plan["errors"][0])

    def test_an_update_to_another_release_is_a_move(self):
        plan = self.plan(ON_2605, T2611, update=True)
        self.assertIn("not an update", plan["errors"][0])

    def test_an_adopted_host_is_pinned_on_its_release(self):
        plan = self.plan({}, T2605, update=True)
        self.assertEqual((plan["kind"], plan["from_template"], plan["from_release"]), ("pin", "", "26.05"))

    def test_an_adopted_host_isnt_moved_before_it_is_pinned(self):
        plan = self.plan({}, T2611)
        self.assertIn("Pin it on a 26.05 template first", plan["errors"][0])
        self.assertIn("Pin it on a 26.05 template first", self.plan({}, T2611, update=True)["errors"][0])

    def test_an_adopted_host_needs_nixos_update_to_be_pinned(self):
        self.assertIn("-e nixos_update=true", self.plan({}, T2605)["errors"][0])

    def test_an_unreadable_release_is_refused(self):
        self.assertIn("can't be read", self.plan({}, T2611, version="")["errors"][0])


STORAGE = [{"storage": "local-lvm", "type": "lvmthin", "avail": 100 * 2 ** 30},
           {"storage": "local", "type": "dir", "avail": 50 * 2 ** 30},
           {"storage": "tank", "type": "zfspool", "avail": 30 * 2 ** 30}]
CONFIG = {"scsi0": "local-lvm:vm-118-disk-0,size=20G",
          "scsi1": "local-lvm:vm-118-disk-1,serial=nats-data,size=20G",
          "ide0": "local-lvm:vm-118-cloudinit,media=cdrom,size=4M",
          "ide2": "none,media=cdrom", "net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0", "scsihw": "virtio-scsi-single"}


class Disks(unittest.TestCase):
    """F14.2: every disk can be snapshotted, with room for it."""

    def test_disks_leave_out_cdroms_and_cloud_init(self):
        disks = nt.vm_disks(CONFIG)
        self.assertEqual([(d["key"], d["storage"], d["size_gb"]) for d in disks],
                         [("scsi0", "local-lvm", 20.0), ("scsi1", "local-lvm", 20.0)])

    def test_sizes_in_other_units(self):
        disks = nt.vm_disks({"virtio0": "tank:vm-1-disk-0,size=512M", "sata0": "tank:vm-1-disk-1,size=1T",
                             "efidisk0": "tank:vm-1-disk-2,size=4M"})
        self.assertEqual({d["key"]: d["size_gb"] for d in disks},
                         {"virtio0": 0.5, "sata0": 1024.0, "efidisk0": 4 / 1024})

    def test_lvm_thin_with_room_passes(self):
        self.assertEqual(nt.move_disk_problems(CONFIG, STORAGE), [])

    def test_directory_storage_is_refused(self):
        config = dict(CONFIG, scsi1="local:118/vm-118-disk-1.raw,size=20G")
        problems = nt.move_disk_problems(config, STORAGE)
        self.assertEqual(len(problems), 1)
        self.assertIn("scsi1", problems[0])
        self.assertIn("can't snapshot", problems[0])
        self.assertIn("vzdump", problems[0])

    def test_too_little_room_is_refused(self):
        config = {"scsi0": "tank:vm-1-disk-0,size=20G", "scsi1": "tank:vm-1-disk-1,size=20G"}
        problems = nt.move_disk_problems(config, STORAGE)
        self.assertEqual(len(problems), 1)
        self.assertIn("tank has 30.0 GiB free", problems[0])
        self.assertIn("40 GiB", problems[0])

    def test_unknown_storage_is_refused(self):
        problems = nt.move_disk_problems({"scsi0": "gone:vm-1-disk-0,size=20G"}, STORAGE)
        self.assertIn("doesn't list", problems[0])

    def test_a_vm_without_disks_is_refused(self):
        self.assertIn("no disks", nt.move_disk_problems({"ide2": "none,media=cdrom"}, STORAGE)[0])


class Preflight(unittest.TestCase):
    """F14.2: the preflight reads and refuses; it never writes."""

    WRITES = {"ansible.builtin.copy", "ansible.builtin.template", "ansible.builtin.file",
              "ansible.builtin.shell", "ansible.builtin.lineinfile", "ansible.builtin.systemd_service",
              "community.proxmox.proxmox_kvm", "community.proxmox.proxmox_snap", "community.proxmox.proxmox_nic"}

    def tasks(self, path):
        def walk(tasks):
            for task in tasks:
                yield task
                yield from walk(task.get("block", []))
        return list(walk(yaml.safe_load((ROOT / path).read_text())))

    def test_nothing_writes(self):
        for task in self.tasks("playbooks/tasks/move-preflight.yml"):
            with self.subTest(task=task.get("name")):
                self.assertFalse(self.WRITES & set(task), task.get("name"))
                if "ansible.builtin.command" in task:
                    self.assertEqual(task.get("changed_when"), False)
                if "ansible.builtin.uri" in task:
                    self.assertEqual(task["ansible.builtin.uri"].get("method", "GET"), "GET")

    def test_mac_check_has_nothing_that_writes(self):
        for task in self.tasks("roles/nixos_base/tasks/mac-check.yml"):
            self.assertFalse(self.WRITES & set(task), task.get("name"))

    def test_every_refusal_says_nothing_changed(self):
        for task in self.tasks("playbooks/tasks/move-preflight.yml"):
            if "ansible.builtin.assert" in task:
                with self.subTest(task=task["name"]):
                    self.assertIn("Nothing was changed", str(task["ansible.builtin.assert"]["fail_msg"]))

    def test_the_order(self):
        names = [t.get("name") for t in self.tasks("playbooks/tasks/move-preflight.yml")]
        mac = names.index("Make sure this is VM {{ vm.vm_id }}")
        # Nothing is read on the VM before it is known to be the right one.
        self.assertLess(mac, names.index("Read what {{ vm.name }} records it runs"))
        self.assertLess(names.index("Require the {{ vm.name }} VM"), names.index("Find the {{ vm.name }} VM"))

    def test_identity_still_checks_the_mac_first(self):
        names = [t.get("name") for t in self.tasks("roles/nixos_base/tasks/identity.yml")]
        self.assertEqual(names[0], "Make sure this is VM {{ vm_id }}")


class Build(unittest.TestCase):
    """F14.3: step 2 builds what will be switched to, and puts /etc/nixos
    back when that fails."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-build.yml").read_text())
        self.names = [t.get("name") for t in self.tasks]
        self.block = self.tasks[self.names.index("Build what {{ vm.name }} will run, without switching")]
        self.steps = {t["name"]: t for t in self.block["block"]}

    def test_an_unfinished_move_stops_the_preflight_before_the_record_is_read(self):
        # That move may have written the target's nixpkgs.json already.
        tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-preflight.yml").read_text())
        names = [t.get("name") for t in tasks]
        guard = tasks[names.index("Require no unfinished move on {{ vm.name }}")]
        self.assertIn("Nothing was changed", guard["ansible.builtin.assert"]["fail_msg"])
        self.assertLess(names.index("Require no unfinished move on {{ vm.name }}"),
                        names.index("Read what {{ vm.name }} records it runs"))
        self.assertGreater(names.index("Read whether a move of {{ vm.name }} stopped partway"),
                           names.index("Make sure this is VM {{ vm.vm_id }}"))

    def test_the_order_inside(self):
        names = [t["name"] for t in self.block["block"]]
        self.assertEqual(names, ["Copy /etc/nixos aside", "Pin /etc/nixos to {{ move_template.name }}",
                                 "Deploy {{ vm.name }} up to the build", "Configure {{ vm.name }} up to the build"])
        self.assertEqual(self.steps["Configure {{ vm.name }} up to the build"]["when"], "move_deploy_tasks is defined")
        copy = self.steps["Copy /etc/nixos aside"]["ansible.builtin.command"]
        self.assertEqual((copy["argv"], copy["creates"]),
                         (["cp", "-a", "/etc/nixos", "/etc/nixos.pre-move"], "/etc/nixos.pre-move"))
        pin = self.steps["Pin /etc/nixos to {{ move_template.name }}"]["ansible.builtin.copy"]
        self.assertEqual(pin["dest"], "/etc/nixos/nixpkgs.json")
        self.assertIn("move_template | nixpkgs_record", pin["content"])

    def test_the_deploy_only_builds(self):
        deploy = self.steps["Deploy {{ vm.name }} up to the build"]
        self.assertEqual(deploy["ansible.builtin.include_role"]["name"], "host_deploy")
        self.assertIs(deploy["vars"]["nixos_base_build_only"], True)
        self.assertEqual(deploy["vars"]["nixos_base_template_wanted"], "{{ move_template }}")

    def test_a_failure_puts_etc_nixos_back(self):
        rescue = self.block["rescue"]
        self.assertEqual(rescue[0]["ansible.builtin.include_tasks"], "move-restore-etc.yml")
        restore = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-restore-etc.yml").read_text())
        restore = restore[0]["ansible.builtin.shell"]["cmd"]
        self.assertIn("mv /etc/nixos.pre-move /etc/nixos", restore)
        self.assertIn("rm -f /nix/var/nix/gcroots/nixlab-move", restore)
        self.assertIn("ansible.builtin.fail", rescue[-1])
        self.assertIn("not touched", rescue[-1]["ansible.builtin.fail"]["msg"])

    def run_generation(self, link):
        import subprocess
        import tempfile
        cmd = self.tasks[self.names.index("Record the generation {{ vm.name }} runs")]["ansible.builtin.shell"]["cmd"]
        with tempfile.TemporaryDirectory() as tmp:
            profiles = pathlib.Path(tmp) / "profiles"
            profiles.mkdir()
            (profiles / "system").symlink_to(link)
            (pathlib.Path(tmp) / "current").symlink_to(tmp)
            cmd = cmd.replace("/nix/var/nix/profiles/system", str(profiles / "system"))
            cmd = cmd.replace("/run/current-system", str(pathlib.Path(tmp) / "current"))
            got = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
            return got.returncode, got.stdout.split(), tmp

    def test_the_generation_number(self):
        rc, out, tmp = self.run_generation("system-11-link")
        self.assertEqual((rc, out[0]), (0, "11"))
        self.assertTrue(out[1].endswith(pathlib.Path(tmp).name))

    def test_a_profile_that_isnt_a_generation_is_refused(self):
        rc, _, _ = self.run_generation("/nix/store/" + "a" * 32 + "-nixos-system-x")
        self.assertEqual(rc, 1)

    def test_the_playbook_runs_it_after_the_preflight(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "move-template.yaml").read_text())
        includes = [t.get("ansible.builtin.include_tasks") for t in plays[1]["tasks"]]
        self.assertEqual(includes[-2:], ["tasks/move-preflight.yml", "tasks/move-build.yml"])


class Snapshot(unittest.TestCase):
    """F14.4: step 3, the snapshot, with the role's services stopped for it."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-snapshot.yml").read_text())
        self.names = [t.get("name") for t in self.tasks]
        self.block = self.tasks[self.names.index("Snapshot {{ vm.name }}")]

    def test_names(self):
        self.assertEqual(nt.move_snapshot_name("nixos-2611", "202612221030"), "nixlab-pre-nixos-2611-202612221030")
        long = nt.move_snapshot_name("nixos-2611-with-a-very-long-name", "202612221030")
        self.assertLessEqual(len(long), 40)
        self.assertTrue(long.startswith("nixlab-pre-nixos-2611-with") and long.endswith("-202612221030"))
        self.assertNotIn("--", nt.move_snapshot_name("abcdefghijklmno-qrs", "202612221030"))
        with self.assertRaises(nt.TemplateError):
            nt.move_snapshot_name("nixos-2611", "2026-12-22")

    def test_quiesce_lists(self):
        for role, services in {"postgres": ["postgresql"], "gitea": ["gitea"], "garage": ["garage"],
                               "nats": ["nats"]}.items():
            defaults = yaml.safe_load((ROOT / "roles" / role / "defaults" / "main.yml").read_text())
            self.assertEqual(defaults[f"{role}_move_quiesce"], services, role)
        for role in ("webserver", "openbao", "router"):
            defaults = yaml.safe_load((ROOT / "roles" / role / "defaults" / "main.yml").read_text()) or {}
            self.assertNotIn(f"{role}_move_quiesce", defaults, role)

    def test_the_build_comes_first(self):
        self.assertEqual(self.names[0], "Require what {{ vm.name }}'s build made")

    def test_stop_then_sync_then_a_disk_only_snapshot(self):
        steps = self.block["block"]
        self.assertEqual([t["name"] for t in steps],
                         ["Stop {{ vm.name }}'s services for the snapshot", "Write {{ vm.name }}'s disks out",
                          "Take the snapshot {{ move_snapshot }}"])
        snap = steps[2]["community.proxmox.proxmox_snap"]
        self.assertIs(snap["vmstate"], False)
        self.assertEqual((snap["snapname"], snap["state"]), ("{{ move_snapshot }}", "present"))
        for word in ("move.from_template", "move.to_template", "move_generation", "move_run"):
            self.assertIn(word, snap["description"])

    def test_services_start_again_either_way(self):
        rescue = self.block["rescue"]
        self.assertEqual(rescue[0]["ansible.builtin.systemd_service"]["state"], "started")
        self.assertEqual(rescue[1]["ansible.builtin.include_tasks"], "move-restore-etc.yml")
        self.assertIn("ansible.builtin.fail", rescue[2])
        after = self.tasks[self.names.index("Snapshot {{ vm.name }}") + 1]
        self.assertEqual(after["ansible.builtin.systemd_service"]["state"], "started")
        self.assertEqual(after["loop"], "{{ move_quiesce }}")

    def test_the_restore_is_shared(self):
        build = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-build.yml").read_text())
        rescue = next(t for t in build if "rescue" in t)["rescue"]
        self.assertEqual(rescue[0]["ansible.builtin.include_tasks"], "move-restore-etc.yml")
        restore = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-restore-etc.yml").read_text())
        self.assertIn("mv /etc/nixos.pre-move /etc/nixos", restore[0]["ansible.builtin.shell"]["cmd"])

    def test_its_own_play_after_the_build(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "move-template.yaml").read_text())
        self.assertEqual(plays[2]["tasks"][-1]["ansible.builtin.include_tasks"], "tasks/move-snapshot.yml")


class Switch(unittest.TestCase):
    """F14.5: step 4 switches to the build, without the deploy's own
    health rollback or record, then reboots and runs after-reboot.yml."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-switch.yml").read_text())
        self.names = [t.get("name") for t in self.tasks]
        self.switch = {t.get("name"): t for t in yaml.safe_load(
            (ROOT / "roles" / "nixos_base" / "tasks" / "switch.yml").read_text())}

    def test_the_deploy_switches_to_the_build(self):
        deploy = self.tasks[0]
        self.assertEqual(deploy["ansible.builtin.include_role"]["name"], "host_deploy")
        self.assertEqual(deploy["vars"]["nixos_base_switch_result"], "{{ nixos_base_build_result }}")

    def test_no_health_rollback_and_no_record_during_a_move(self):
        health = self.switch["Check the service with its new application settings"]["when"]
        self.assertIn("nixos_base_switch_result | length == 0", health)
        record = self.switch["Record what the VM runs"]["when"]
        self.assertIn("nixos_base_switch_result | length == 0", record)

    def test_reboot_then_check_then_after_reboot(self):
        self.assertEqual(self.names, [
            "Switch {{ vm.name }} to what was built", "Configure {{ vm.name }} and switch it to what was built",
            "Reboot {{ vm.name }}", "Read what {{ vm.name }} booted",
            "Require {{ vm.name }} to run what was built", "Look for {{ vm.type }}'s after-reboot steps",
            "Run {{ vm.type }}'s after-reboot steps"])
        self.assertEqual(self.tasks[1]["vars"]["nixos_base_switch_result"], "{{ nixos_base_build_result }}")
        self.assertEqual(self.tasks[1]["when"], "move_deploy_tasks is defined")
        reboot = self.tasks[2]["ansible.builtin.reboot"]
        self.assertIn("/run/current-system/sw/bin", reboot["search_paths"])
        need = self.tasks[4]["ansible.builtin.assert"]["that"]
        self.assertIn("[nixos_base_build_result, nixos_base_build_result]", need)
        after = self.tasks[6]
        self.assertEqual(after["ansible.builtin.include_role"]["tasks_from"], "after-reboot")
        self.assertEqual(after["when"], "move_after_reboot.stat.exists")

    def test_its_own_play_after_the_snapshot(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "move-template.yaml").read_text())
        block = next(t for t in plays[3]["tasks"] if "block" in t)
        includes = [t.get("ansible.builtin.include_tasks") for t in block["block"]]
        self.assertEqual([i for i in includes if i], ["tasks/move-switch.yml", "tasks/move-verify.yml"])


ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class Verify(unittest.TestCase):
    """F14.7: step 5's list of problems, from what the VM reported. Runs
    move-verify.yml's own set_fact in a small play."""

    REV = "1fbe61b5b2777efca71359c92e61e1a638760997"
    GOOD = {
        "move_running": {"rc": 0, "stdout": "running"},
        "move_failed_units": {"stdout": "", "stdout_lines": []},
        "move_version": {"stdout_lines": ["26.11.20261220.1fbe61b (Zokor)", REV]},
        "move_state_version": {"results": [{"content": "eyBzeXN0ZW0uc3RhdGVWZXJzaW9uID0gIjI2LjA1IjsgfQo="},
                                           {"content": "eyBzeXN0ZW0uc3RhdGVWZXJzaW9uID0gIjI2LjA1IjsgfQo="}]},
        "move_listening": {"stdout": "LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 128 0.0.0.0:80 0.0.0.0:*"},
        "verify_expected_ports": [80],
        "move_role_problem": "",
        "move_role_files": {"results": [{"stat": {"exists": True}}, {"stat": {"exists": True}}]},
        "move_verify_release": "26.11",
        "move_verify_rev": REV,
    }

    def problems(self, **changes):
        import json
        import os
        import shutil
        import subprocess
        import tempfile
        tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-verify.yml").read_text())
        note = next(t for t in tasks if t.get("name") == "Note what failed on {{ vm.name }}")
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        facts = dict(self.GOOD, vm={"name": "test-web", "type": "webserver"}, **changes)
        (tmp / "play.yaml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [{"ansible.builtin.set_fact": facts}, note,
                      {"ansible.builtin.copy": {"dest": str(tmp / "out.json"),
                                                "content": "{{ move_problems | to_json }}"}}]}]))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        got = subprocess.run([str(ANSIBLE_PLAYBOOK), str(tmp / "play.yaml")], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=300)
        self.assertEqual(got.returncode, 0, got.stdout[-3000:])
        return json.loads((tmp / "out.json").read_text())

    def test_all_good(self):
        self.assertEqual(self.problems(), [])

    def test_each_problem(self):
        import base64
        other = base64.b64encode(b'{ system.stateVersion = "26.11"; }\n').decode()
        got = self.problems(
            move_running={"rc": 1, "stdout": "degraded"},
            move_failed_units={"stdout": "nginx.service loaded failed failed x",
                               "stdout_lines": ["nginx.service loaded failed failed x"]},
            move_version={"stdout_lines": ["26.05.20260918.cf9d2fb (Yarara)", "c" * 40]},
            move_state_version={"results": [{"content": other}, self.GOOD["move_state_version"]["results"][1]]},
            move_listening={"stdout": "LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 128 0.0.0.0:8080 0.0.0.0:*"},
            move_role_problem="webserver's checks failed")
        text = " | ".join(got)
        self.assertEqual(len(got), 6, got)
        for part in ("failed units: nginx.service.", "not 26.11.", "not 1fbe61b.",
                     'stateVersion changed: "26.05" before, "26.11" now.', "listening on 0.0.0.0:8080",
                     "webserver's checks failed"):
            self.assertIn(part, text)

    def test_a_system_still_starting(self):
        got = self.problems(move_running={"rc": 1, "stdout": "starting"})
        self.assertEqual(got, ["the system is starting after 5 minutes."])

    def test_no_copy_before_the_move_means_no_state_version_check(self):
        got = self.problems(move_state_version={"results": [self.GOOD["move_state_version"]["results"][0], {}]})
        self.assertEqual(got, [])


class Finish(unittest.TestCase):
    """F14.7: step 6 records the move only after the checks pass."""

    def test_the_order(self):
        tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-finish.yml").read_text())
        names = [t["name"] for t in tasks]
        self.assertEqual(names[0], "Record what {{ vm.name }} runs")
        clear = tasks[names.index("Clear the move's way back on {{ vm.name }}")]
        self.assertEqual(clear["loop"], ["/etc/nixos.pre-move", "/nix/var/nix/gcroots/nixlab-move"])
        say = tasks[-1]["ansible.builtin.debug"]["msg"]
        self.assertIn("qm delsnapshot", say)
        # Nothing removes the snapshot.
        self.assertNotIn("proxmox_snap", yaml.safe_dump(tasks))

    def test_record_move(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("nc_move", ROOT / "plugins" / "filter" / "network_config.py")
        nc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nc)
        notes = nc.record_move("nixlab-address: 10.9.0.11 on vmbr2", "nixos-2605", "nixos-2611", "2026-12-22", "s1")
        self.assertEqual(notes.splitlines()[-1],
                         "nixlab-moved: from=nixos-2605 to=nixos-2611 date=2026-12-22 snapshot=s1")
        again = nc.record_move(notes, "", "nixos-2611", "2026-12-23", "s2")
        self.assertEqual(again.count("nixlab-moved:"), 1)
        self.assertEqual(nc.recorded_move(again), {"from": "channel", "to": "nixos-2611", "date": "2026-12-23",
                                                   "snapshot": "s2"})
        self.assertTrue(again.startswith("nixlab-address: 10.9.0.11 on vmbr2\n"))


class Rollback(unittest.TestCase):
    """F14.8: step 7, back to exactly the recorded generation."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-rollback.yml").read_text())
        self.by_name = {t["name"]: t for t in self.tasks}
        self.play = yaml.safe_load((ROOT / "playbooks" / "move-template.yaml").read_text())[3]

    def test_the_rescue_covers_switch_and_checks_but_not_the_record(self):
        tasks = self.play["tasks"]
        block = next(t for t in tasks if "block" in t)
        self.assertEqual(block["rescue"][0]["ansible.builtin.include_tasks"], "tasks/move-rollback.yml")
        names = [t["name"] for t in block["block"]]
        self.assertEqual(names, ["Fail before the switch, for testing", "Switch",
                                 "Fail after the switch, for testing", "Check",
                                 "Stop if {{ vm.name }} doesn't pass its checks"])
        self.assertEqual(tasks[-1]["ansible.builtin.include_tasks"], "tasks/move-finish.yml")
        self.assertLess(tasks.index(block), len(tasks) - 1)

    def test_never_rebuild_rollback(self):
        text = (ROOT / "playbooks" / "tasks" / "move-rollback.yml").read_text()
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("--rollback", code)
        self.assertNotIn("nixos-rebuild", code)

    def test_switch_back_to_the_generation_recorded(self):
        task = self.by_name["Switch {{ vm.name }} back to generation {{ move_generation }}"]
        cmd = task["ansible.builtin.shell"]["cmd"]
        self.assertIn('nix-env -p "$profile" --switch-generation "$GEN"', cmd)
        self.assertIn('"$old/bin/switch-to-configuration" switch', cmd)
        self.assertEqual(task["environment"], {"GEN": "{{ move_generation }}", "FROM": "{{ move_from_system }}"})
        self.assertEqual(task["failed_when"], "move_switch_back.rc not in [0, 4]")

    def run_switch_back(self, profile_link, generations, from_system):
        """The switch-back script against a fake profile; nix-env and the
        generations' switch-to-configuration write what they're asked."""
        import os
        import subprocess
        import tempfile
        cmd = self.by_name["Switch {{ vm.name }} back to generation {{ move_generation }}"]["ansible.builtin.shell"]["cmd"]
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, tmp)
        profiles, bin_dir, log = tmp / "profiles", tmp / "bin", tmp / "log"
        profiles.mkdir()
        bin_dir.mkdir()
        for n in generations:
            system = tmp / f"system{n}"
            (system / "bin").mkdir(parents=True)
            (system / "bin" / "switch-to-configuration").write_text(f"#!/bin/sh\necho switch {n} $1 >> {log}\n")
            (system / "bin" / "switch-to-configuration").chmod(0o755)
            (profiles / f"system-{n}-link").symlink_to(system)
        (profiles / "system").symlink_to(profile_link)
        (bin_dir / "nix-env").write_text(f"#!/bin/sh\necho nix-env \"$@\" >> {log}\n")
        (bin_dir / "nix-env").chmod(0o755)
        cmd = cmd.replace("/nix/var/nix/profiles/system", str(profiles / "system"))
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", GEN="2",
                   FROM=str(tmp / f"system{from_system}"))
        got = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env)
        lines = log.read_text().splitlines() if log.exists() else []
        return got.returncode, [l.replace(str(profiles / "system"), "PROFILE") for l in lines]

    def test_after_the_switch_the_profile_goes_back(self):
        rc, log = self.run_switch_back("system-3-link", [2, 3], 2)
        self.assertEqual(rc, 0)
        self.assertEqual(log, ["nix-env -p PROFILE --switch-generation 2", "switch 2 switch"])

    def test_before_the_switch_it_stays_on_the_generation(self):
        # The profile never moved: no generation is skipped, and generation
        # 1 is never touched.
        rc, log = self.run_switch_back("system-2-link", [1, 2], 2)
        self.assertEqual(rc, 0)
        self.assertEqual(log, ["switch 2 switch"])

    def test_a_generation_that_isnt_the_one_recorded_stops_it(self):
        rc, log = self.run_switch_back("system-3-link", [2, 3], 3)
        self.assertEqual(rc, 3)
        self.assertEqual(log, [])

    def test_reboot_only_off_the_new_system(self):
        reboot = self.by_name["Reboot {{ vm.name }} into generation {{ move_generation }}"]
        self.assertEqual(reboot["when"], "move_booted_back.stdout | trim != move_from_system")
        after = self.by_name["Run {{ vm.type }}'s after-reboot steps"]
        self.assertIn("move_rebooted_back is not skipped", after["when"])

    def test_checked_against_what_it_ran_before_and_always_fails(self):
        check = self.by_name["Check {{ vm.name }} after the rollback"]
        self.assertEqual(check["vars"], {"move_verify_release": "{{ move.from_release }}",
                                         "move_verify_rev": "{{ move.from_rev }}"})
        self.assertIn("ansible.builtin.fail", self.tasks[-1])
        msg = self.tasks[-1]["ansible.builtin.fail"]["msg"]
        self.assertIn("move_rollback_command ~ move_snapshot", msg)
        preflight = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-preflight.yml").read_text())
        self.assertIn("-e rollback_snapshot=", preflight[0]["ansible.builtin.set_fact"]["move_rollback_command"])
        self.assertIn("qm delsnapshot", msg)
        names = [t["name"] for t in self.tasks]
        self.assertLess(names.index("Put {{ vm.name }}'s /etc/nixos back"),
                        names.index("Reboot {{ vm.name }} into generation {{ move_generation }}"))

    def test_from_rev(self):
        self.assertEqual(nt.move_plan(ON_2605, T2611, VERSION_2605)["from_rev"], "c" * 40)
        self.assertEqual(nt.move_plan({}, T2605, VERSION_2605, update=True)["from_rev"], "")


class SnapshotRollback(unittest.TestCase):
    """F14.9: -e rollback_snapshot=<name>, then the files and the record put right."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-snapshot-rollback.yml").read_text())
        self.names = [t["name"] for t in self.tasks]
        self.plays = yaml.safe_load((ROOT / "playbooks" / "move-template.yaml").read_text())

    def test_only_one_path_runs(self):
        for play in self.plays[1:4]:
            stop = next(t for t in play["tasks"] if t.get("ansible.builtin.meta") == "end_play")
            self.assertEqual(stop["when"], "rollback_snapshot is defined", play["name"])
        last = self.plays[-1]
        self.assertEqual(last["tasks"][0]["when"], "rollback_snapshot is not defined")
        self.assertEqual(last["tasks"][-1]["ansible.builtin.include_tasks"], "tasks/move-snapshot-rollback.yml")

    def test_only_a_move_snapshot_that_exists(self):
        read = self.tasks[0]["block"]
        need = next(t for t in read if t["name"].startswith("Require {{ rollback_snapshot }}"))
        that = need["ansible.builtin.assert"]["that"]
        self.assertIn("rollback_snapshot is match('^nixlab-pre-')", that)
        self.assertIn("rollback_snapshot in rollback_names", that)
        names = [t["name"] for t in read]
        self.assertLess(names.index(need["name"]), names.index("Roll {{ vm.name }} back to {{ rollback_snapshot }}"))
        roll = next(t for t in read if "community.proxmox.proxmox_snap" in t)["community.proxmox.proxmox_snap"]
        self.assertEqual(roll["state"], "rollback")

    def test_files_then_record_then_checks(self):
        order = ["Make sure this is VM {{ vm.vm_id }}", "Put {{ vm.name }}'s /etc/nixos back",
                 "Read what {{ vm.name }} records it runs", "Rewrite {{ vm.name }}'s record",
                 "Drop the undone move from {{ vm.name }}'s notes", "Run {{ vm.type }}'s after-reboot steps",
                 "Check {{ vm.name }} after the rollback"]
        self.assertEqual([n for n in self.names if n in order], order)
        check = self.tasks[self.names.index("Check {{ vm.name }} after the rollback")]
        self.assertIs(check["vars"]["move_verify_role"], False)
        record = self.tasks[self.names.index("Rewrite {{ vm.name }}'s record")]
        self.assertEqual(record["vars"]["nixos_base_template"], "{{ rollback_runs }}")

    def test_the_snapshot_is_kept(self):
        snaps = [t for t in self.tasks[0]["block"] if "community.proxmox.proxmox_snap" in t]
        self.assertEqual([t["community.proxmox.proxmox_snap"]["state"] for t in snaps], ["rollback"])

    def test_role_checks_are_optional(self):
        verify = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-verify.yml").read_text())
        role = next(t for t in verify if t.get("name") == "Run {{ vm.type }}'s own checks")
        self.assertIn("move_verify_role | default(true) | bool", role["when"])

    def test_clear_move(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("nc_rb", ROOT / "plugins" / "filter" / "network_config.py")
        nc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nc)
        notes = nc.record_move("nixlab-address: x on vmbr2", "nixos-2605", "nixos-2611", "2026-12-22", "s1")
        self.assertEqual(nc.clear_move(notes, "s1"), "nixlab-address: x on vmbr2")
        self.assertEqual(nc.clear_move(notes, "s0"), notes)
        self.assertEqual(nc.clear_move("", "s1"), "")


class UpdateAll(unittest.TestCase):
    """F14.11: -e host=all -e nixos_update=true: which hosts, in what
    order, and the run stopping at the first failure."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("nc_all", ROOT / "plugins" / "filter" / "network_config.py")
        self.nc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.nc)
        fixtures = ROOT / "tests" / "fixtures" / "networks"
        self.inventory = self.nc.network_config_inventory(
            {p.stem: yaml.safe_load(p.read_text()) for p in fixtures.glob("*.yaml")})
        self.settings = {"templates": {"default": "nixos-2605",
                                       "templates": {"nixos-2605": dict(T2605_NEW, name=None),
                                                     "nixos-2611": dict(T2611, name=None)}},
                         "values": {}}
        for t in self.settings["templates"]["templates"].values():
            t.pop("name")

    def vm(self, vmid, template="nixos-2605", release="26.05", rev="c" * 40):
        line = f"nixpkgs: template={template} release={release} rev={rev}" if template else ""
        return {"vmid": vmid, "config": {"description": "nixlab-address: x on vmbr0\n" + line}}

    def test_the_order_is_the_deploy_order_reversed(self):
        self.assertEqual(self.nc.network_config_move_order(self.inventory, "lab"), ["lab.postgres", "lab.router"])
        self.assertEqual(self.nc.network_config_move_order(self.inventory, "home"),
                         list(reversed(self.nc.network_config_deploy_order(self.inventory, "home"))))

    def test_only_hosts_behind_their_pin(self):
        vms = [self.vm(113), self.vm(112, rev="d" * 40)]  # postgres already on the new pin
        plan = self.nc.move_update_plan(self.inventory, "lab", vms, self.settings)
        self.assertEqual((plan["hosts"], plan["current"], plan["refused"]), (["router"], ["postgres"], []))

    def test_a_host_on_its_channel_is_pinned(self):
        vms = [self.vm(113, rev="channel:" + "c" * 40), self.vm(112, rev="d" * 40)]
        plan = self.nc.move_update_plan(self.inventory, "lab", vms, self.settings)
        self.assertEqual(plan["hosts"], ["router"])

    def test_a_release_move_refuses_the_run(self):
        vms = [self.vm(113, template="nixos-2611", release="26.11", rev="e" * 40), self.vm(112)]
        plan = self.nc.move_update_plan(self.inventory, "lab", vms, self.settings)
        self.assertEqual(len(plan["refused"]), 1)
        self.assertIn("router runs 26.11", plan["refused"][0])

    def test_only_one_templates_hosts(self):
        # F15.5: -e update_template=: a host on another template is left
        # alone, and its release move doesn't refuse this template's run.
        import copy
        inventory = copy.deepcopy(self.inventory)
        inventory["hosts"]["lab.router"]["template"] = "nixos-2611"
        vms = [self.vm(113), self.vm(112)]
        plan = self.nc.move_update_plan(inventory, "lab", vms, self.settings, "nixos-2605")
        self.assertEqual((plan["hosts"], plan["others"], plan["refused"]), (["postgres"], ["router"], []))
        plan = self.nc.move_update_plan(inventory, "lab", vms, self.settings)
        self.assertEqual(len(plan["refused"]), 1)
        plan = self.nc.move_update_plan(inventory, "lab", vms, self.settings, "nixos-2611")
        self.assertEqual((plan["hosts"], plan["others"], len(plan["refused"])), ([], ["postgres"], 1))

    def test_missing_and_unrecorded_vms_are_left_out(self):
        plan = self.nc.move_update_plan(self.inventory, "lab", [self.vm(112, template=None)], self.settings)
        self.assertEqual(plan["hosts"], [])
        self.assertEqual(len(plan["skipped"]), 2)
        self.assertIn("doesn't exist yet", " ".join(plan["skipped"]))
        self.assertIn("don't say what it runs", " ".join(plan["skipped"]))

    def test_the_playbook(self):
        all_tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-all.yml").read_text())
        names = [t["name"] for t in all_tasks]
        self.assertEqual(names[0], "Require -e nixos_update=true with -e host=all")
        self.assertLess(names.index("Refuse a release move for a whole network"), names.index("Update each host"))
        self.assertEqual(all_tasks[-1]["ansible.builtin.meta"], "end_play")
        host = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-all-host.yml").read_text())[0]
        # Once a host fails, the rest aren't tried.
        self.assertEqual(host["when"], "move_all_failed is not defined")
        argv = host["block"][0]["ansible.builtin.command"]["argv"]
        for part in ("'host=' ~ move_all_host", "'nixos_update=true'", "'nixlab_lock=false'"):
            self.assertIn(part, argv)
        first = yaml.safe_load((ROOT / "playbooks" / "move-template.yaml").read_text())[0]["tasks"]
        include = next(t for t in first if t.get("ansible.builtin.include_tasks") == "tasks/move-all.yml")
        self.assertEqual(include["when"], "host == 'all'")
        names = [t.get("name") for t in first]
        self.assertLess(names.index("Update every host on the network"), names.index("Add the host to the inventory"))


class UIMachine(unittest.TestCase):
    """F14.12: ui-host.yaml -e nixos_update=true / -e template_move=true."""

    def setUp(self):
        self.plays = yaml.safe_load((ROOT / "playbooks" / "ui-host.yaml").read_text())
        self.text = (ROOT / "playbooks" / "ui-host.yaml").read_text()

    def test_plays(self):
        names = [p["name"] for p in self.plays]
        self.assertEqual(names[-2:], ["Snapshot the UI machine", "Switch the UI machine, reboot and check it"])
        for play in self.plays[-2:]:
            self.assertEqual(play["tasks"][0]["when"], "not (ui_host_moving | default(false) | bool)")
        last = self.plays[-1]["tasks"]
        block = next(t for t in last if "block" in t)
        self.assertEqual(block["rescue"][0]["ansible.builtin.include_tasks"], "tasks/move-rollback.yml")
        self.assertEqual([t.get("ansible.builtin.include_tasks") or t.get("ansible.builtin.import_tasks")
                          for t in last[-2:]], ["tasks/move-finish.yml", "tasks/ui-host-install.yml"])

    def test_the_configure_play_branches(self):
        configure = next(p for p in self.plays if p["name"] == "Configure the UI machine")
        by = {t.get("name"): t for t in configure["tasks"]}
        self.assertEqual(by["Configure the UI machine and switch to it"]["when"], "not (ui_host_moving | bool)")
        self.assertEqual(by["Check the UI machine can move"]["ansible.builtin.include_tasks"],
                         "tasks/ui-host-move-prepare.yml")
        self.assertEqual(by["Build what the UI machine will run"]["ansible.builtin.include_tasks"],
                         "tasks/move-build.yml")

    def test_what_the_machine_brings_to_the_move(self):
        for line in ('move_deploy_tasks: "{{ playbook_dir }}/tasks/ui-host-configure.yml"',
                     "move_quiesce_services: [nixlab-ui]",
                     'move_verify_more: "{{ playbook_dir }}/tasks/ui-host-verify.yml"',
                     "vm: \"{{ ui_host_place.vm | combine({'type': 'ui-host'}) }}\""):
            self.assertIn(line, self.text)

    def test_one_flag_at_a_time_and_only_for_the_machine_that_exists(self):
        self.assertIn("not ((nixos_update | default(false) | bool) and (template_move | default(false) | bool))",
                      self.text)
        self.assertIn("- ui_host_exists | bool", self.text)

    def test_the_kind_must_match_the_flag(self):
        prepare = yaml.safe_load((ROOT / "playbooks" / "tasks" / "ui-host-move-prepare.yml").read_text())
        need = next(t for t in prepare if t["name"] == "Require a move the UI machine can make")
        self.assertIn("(move.kind == 'move') == (template_move | default(false) | bool)",
                      need["ansible.builtin.assert"]["that"])
        names = [t["name"] for t in prepare]
        self.assertLess(names.index("Make sure this is VM {{ vm_id }}"), names.index("Read what the UI machine records it runs"))
        self.assertLess(names.index("Require no unfinished move on the UI machine"),
                        names.index("Read what the UI machine records it runs"))

    def test_the_uis_checks(self):
        verify = yaml.safe_load((ROOT / "playbooks" / "tasks" / "ui-host-verify.yml").read_text())
        names = [t["name"] for t in verify]
        self.assertEqual(names[-1], "Note what failed on the UI machine")
        self.assertIn("move_more_problems", verify[-1]["ansible.builtin.set_fact"])
        for t in verify[:-1]:
            if "ansible.builtin.shell" in t or "ansible.builtin.command" in t:
                self.assertIs(t.get("changed_when"), False, t["name"])

    def test_the_venv_follows_the_systems_python(self):
        # Made by python3.13 from /run/current-system/sw/bin, so a move
        # changes its Python with the system's (F14.12, live).
        text = (ROOT / "playbooks" / "tasks" / "ui-host-install.yml").read_text()
        self.assertIn('"PATH=/run/current-system/sw/bin"', text)
        self.assertIn("python3.13 -m venv", text)


class PostgresAfterReboot(unittest.TestCase):
    """F14.13: postgres reindexes databases made with another glibc's
    collation after a move's reboot."""

    def test_finds_then_reindexes_and_refreshes(self):
        tasks = yaml.safe_load((ROOT / "roles" / "postgres" / "tasks" / "after-reboot.yml").read_text())
        names = [t["name"] for t in tasks]
        self.assertEqual(names[:3], ["Wait for PostgreSQL", "Find databases made with another collation version",
                                     "Reindex them and record the system's collation version"])
        find = " ".join(tasks[1]["ansible.builtin.command"]["argv"])
        self.assertIn("datcollversion IS DISTINCT FROM pg_database_collation_actual_version(oid)", find)
        self.assertIn("datallowconn", find)
        fix = tasks[2]["ansible.builtin.command"]["argv"]
        self.assertIn('REINDEX DATABASE "{{ item }}"', fix)
        self.assertIn('ALTER DATABASE "{{ item }}" REFRESH COLLATION VERSION', fix)
        self.assertLess(fix.index('REINDEX DATABASE "{{ item }}"'),
                        fix.index('ALTER DATABASE "{{ item }}" REFRESH COLLATION VERSION'))
        self.assertIn("ON_ERROR_STOP=1", fix)


class RemoveSnapshots(unittest.TestCase):
    """F15.4: what remove-snapshots.yaml chooses (nixos_templates.move_snapshots)."""

    LISTINGS = [
        {"vmid": 301, "host": "web", "snapshots": [
            {"name": "nixlab-pre-nixos-2611-202612010000", "snaptime": 1000, "description": "a move\n"},
            {"name": "mine", "snaptime": 500}]},
        {"vmid": 302, "host": "db", "snapshots": [{"name": "nixlab-pre-nixos-2611-202612200000", "snaptime": 900000}]},
    ]
    NOW = 1000 + 20 * 86400

    def test_only_move_snapshots_oldest_first(self):
        from nixos_templates import move_snapshots
        found = move_snapshots(self.LISTINGS, self.NOW)
        self.assertEqual([(s["host"], s["name"]) for s in found],
                         [("web", "nixlab-pre-nixos-2611-202612010000"), ("db", "nixlab-pre-nixos-2611-202612200000")])
        self.assertEqual((found[0]["age_days"], found[0]["old"], found[0]["description"]), (20.0, True, "a move"))
        self.assertFalse(found[1]["old"])

    def test_by_name_age_and_host(self):
        from nixos_templates import move_snapshots
        self.assertEqual([s["host"] for s in move_snapshots(self.LISTINGS, self.NOW, older_than_days=14)], ["web"])
        self.assertEqual(move_snapshots(self.LISTINGS, self.NOW, snapshot="mine"), [])
        self.assertEqual([s["host"] for s in move_snapshots(self.LISTINGS, self.NOW, host="db")], ["db"])

    def test_only_hosts_whose_vm_has_their_id_and_name(self):
        from nixos_templates import move_snapshot_hosts
        hosts = [{"name": "web", "vm_id": 301}, {"name": "db", "vm_id": 302}, {"name": "new", "vm_id": 303}]
        # 302 and 301 swapped names: neither is the host the file means.
        vms = [{"vmid": 301, "name": "db"}, {"vmid": 302, "name": "web"}, {"vmid": 304, "name": "new"}]
        self.assertEqual(move_snapshot_hosts(hosts, vms), [])
        vms = [{"vmid": 301, "name": "web"}, {"vmid": "302", "name": "db"}]
        self.assertEqual([h["name"] for h in move_snapshot_hosts(hosts, vms)], ["web", "db"])
        self.assertEqual([h["name"] for h in move_snapshot_hosts(hosts, vms, "db")], ["db"])

    def test_listings_from_the_uri_loop(self):
        from nixos_templates import move_snapshot_listings
        results = [{"item": {"name": "web", "vm_id": 301}, "json": {"data": [{"name": "current"}]}}]
        self.assertEqual(move_snapshot_listings(results), [{"vmid": 301, "host": "web", "snapshots": [{"name": "current"}]}])

    def test_the_playbook_removes_only_what_it_chose(self):
        text = (ROOT / "playbooks" / "remove-snapshots.yaml").read_text()
        self.assertIn('loop: "{{ remove_chosen }}"', text)
        self.assertEqual(text.count("state: absent"), 1)
        self.assertIn("when: not remove_dry_run", text)


class TemplateEdits(unittest.TestCase):
    """F15.7: a template's build settings against its VM, and its release."""

    # VM 110's config, as Proxmox gives it (read 2026-12-22).
    CONFIG = {"cores": 2, "memory": "4096", "cpu": "x86-64-v2-AES", "scsi0": "local-lvm:base-110-disk-0,size=20G",
              "ide0": "local-lvm:vm-110-cloudinit,media=cdrom,size=4M", "ide2": "none,media=cdrom", "template": 1}
    TEMPLATE = {"name": "nixos-2605", "release": "26.05", "vm_id": 110, "cores": 2, "memory_mb": 4096,
                "cpu_type": "x86-64-v2-AES", "disk_size_gb": 20, "disk_storage": "local-lvm",
                "cloudinit_storage": "local-lvm"}

    def test_read_from_the_vm(self):
        self.assertEqual(nt.template_build_settings(self.CONFIG),
                         {"cores": 2, "memory_mb": 4096, "cpu_type": "x86-64-v2-AES", "disk_size_gb": 20,
                          "disk_storage": "local-lvm", "cloudinit_storage": "local-lvm"})
        self.assertEqual(nt.template_build_settings({"scsi0": "zfs:base-1-disk-0,size=512M"})["disk_size_gb"], 0.5)
        self.assertEqual(nt.template_build_settings({})["cores"], None)

    def test_drift(self):
        self.assertEqual(nt.template_build_drift(self.TEMPLATE, self.CONFIG), [])
        changed = dict(self.TEMPLATE, cores=4, disk_storage="fast")
        self.assertEqual(nt.template_build_drift(changed, self.CONFIG),
                         [{"key": "cores", "file": 4, "vm": 2}, {"key": "disk_storage", "file": "fast", "vm": "local-lvm"}])
        # What the VM's config doesn't show isn't a difference.
        self.assertEqual(nt.template_build_drift(changed, {"cores": 4}), [])

    def test_release_cant_change(self):
        built = nt.record_template_build("", {"name": "nixos-2605", "release": "26.05", "nixpkgs": {"rev": "a" * 40}},
                                         "2026-12-21T10:00", "r", "x.iso")
        vms = [{"vmid": 110, "config": {"description": built}}]
        same = {"templates": {"nixos-2605": {"release": "26.05", "vm_id": 110}}}
        self.assertEqual(nt.template_release_errors(same, vms), [])
        moved = {"templates": {"nixos-2605": {"release": "26.11", "vm_id": 110}}}
        [error] = nt.template_release_errors(moved, vms)
        self.assertIn("release can't change", error)
        self.assertIn("built with 26.05", error)
        # A VM built for another template, or without a record, says nothing.
        self.assertEqual(nt.template_release_errors({"templates": {"other": {"release": "26.11", "vm_id": 110}}}, vms), [])
        self.assertEqual(nt.template_release_errors(moved, [{"vmid": 110, "config": {}}]), [])

    def test_in_the_validators_proxmox_checks(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("nc_edit", ROOT / "plugins" / "filter" / "network_config.py")
        nc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nc)
        built = nt.record_template_build("", {"name": "nixos-2605", "release": "26.05", "nixpkgs": {"rev": "a" * 40}},
                                         "2026-12-21T10:00", "r", "x.iso")
        vms = [{"vmid": 110, "name": "nixos-template", "template": 1,
                "config": {"description": built, "template": 1, "ide0": "local-lvm:cloudinit"}}]
        moved = {"default": "nixos-2605", "templates": {"nixos-2605": {"release": "26.11", "vm_id": 110}}}
        errors = nc.template_proxmox_errors({}, vms, moved)
        self.assertTrue(any("release can't change" in e for e in errors), errors)


class FreshnessRules(unittest.TestCase):
    """F15.9: section 3.10's attention rules for given dates and comparison results."""

    import datetime as _dt
    TODAY = _dt.date(2026, 9, 1)
    T = {"name": "nixos-2605", "release": "26.05",
         "nixpkgs": {"branch": "nixos-26.05", "rev": "a" * 40, "date": "2026-08-01"}}

    def fresh(self, compare=None, hosts=(), today=None, newer=None, **over):
        return nt.template_freshness(dict(self.T, **over), today or self.TODAY, compare, hosts, newer)

    def test_pin_age(self):
        got = self.fresh()
        self.assertEqual((got["pin_age_days"], got["attention"], got["ahead_by"]), (31, False, None))
        self.assertEqual((got["eol"], got["eol_days"]), ("2026-12-31", 121))

    def test_behind_for_more_than_14_days(self):
        self.assertFalse(self.fresh({"ahead_by": 0})["attention"])
        self.assertFalse(self.fresh({"ahead_by": 40, "behind_since": "2026-08-18"})["attention"])  # 14 days
        got = self.fresh({"ahead_by": 40, "behind_since": "2026-08-17", "url": "u"})
        self.assertTrue(got["attention"])
        self.assertEqual((got["days_behind"], got["compare_url"]), (15, "u"))
        self.assertIn("40 commits on nixos-26.05", got["reasons"][0])
        # Without the oldest commit's date, from the pin's.
        self.assertEqual(self.fresh({"ahead_by": 1})["days_behind"], 31)

    def test_end_of_life(self):
        got = self.fresh(today=self._dt.date(2026, 11, 1), newer="nixos-2611")
        self.assertTrue(got["attention"])
        self.assertIn("expected to end on 2026-12-31, in 60 days; move its hosts to nixos-2611", got["reasons"][0])
        self.assertFalse(self.fresh(today=self._dt.date(2026, 10, 31))["attention"])  # 61 days
        past = self.fresh(today=self._dt.date(2027, 1, 5))
        self.assertIn("ended 5 days ago", past["reasons"][0])
        self.assertIn("declare a template for the next release", past["reasons"][0])
        self.assertEqual(self.fresh(eol="2026-09-30")["eol_days"], 29)  # an eol: override

    def test_hosts_not_on_the_pin(self):
        hosts = [{"name": "lab.web", "rev": "a" * 40}, {"name": "lab.db", "rev": "b" * 40},
                 {"name": "home.nats", "rev": "channel:" + "a" * 40}, {"name": "home.x", "rev": None}]
        got = self.fresh(hosts=hosts)
        self.assertEqual(got["hosts_behind"], ["home.nats", "home.x", "lab.db"])
        self.assertTrue(got["attention"])

    def test_github_error_is_kept(self):
        got = self.fresh({"ahead_by": 3, "behind_since": "2026-08-02", "error": "GitHub couldn't be read: down"})
        self.assertEqual(got["error"], "GitHub couldn't be read: down")
        self.assertTrue(got["attention"])  # from the last result


if __name__ == "__main__":
    unittest.main()
