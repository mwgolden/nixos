"""host_deploy passes each host's template to proxmox_vm
(docs/plans/completed/NIXOS-TEMPLATES.md, 3.5, story F6.5). Runs the role's own
expressions in a small play against scratch site files.

    .venv/bin/python -m unittest discover -s tests -p test_host_deploy_template.py
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

from site_fixture import write_site

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
TASKS = yaml.safe_load((ROOT / "roles" / "host_deploy" / "tasks" / "main.yml").read_text())


def task(name_start):
    return next(t for t in TASKS if t.get("name", "").startswith(name_start))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class HostDeployTemplate(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        site = write_site(self.dir / "networks")
        data = yaml.safe_load((site / "templates.yaml").read_text())
        base = data["templates"]["nixos-2605"]
        data["templates"]["nixos-2611"] = dict(base, release="26.11", vm_id=9011, vm_name="nixos-2611",
                                               cpu_type="host",
                                               nixpkgs=dict(base["nixpkgs"], branch="nixos-26.11"))
        (site / "templates.yaml").write_text(yaml.safe_dump(data))
        resolve = task("Resolve the")["ansible.builtin.set_fact"]["host_deploy_template"]
        clone = task("Create or update the")["vars"]
        (self.dir / "play.yaml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [
                {"ansible.builtin.import_tasks": str(ROOT / "playbooks" / "tasks" / "settings.yml")},
                {"ansible.builtin.set_fact": {"host_deploy_template": resolve}},
                {"ansible.builtin.copy": {
                    "dest": str(self.dir / "out.json"),
                    "content": "{{ {'template': proxmox_vm_template, 'cpu': proxmox_vm_cpu_type} | to_json }}"},
                 "vars": {"proxmox_vm_template": clone["proxmox_vm_template"],
                          "proxmox_vm_cpu_type": clone["proxmox_vm_cpu_type"]}},
            ]}]))

    def run_play(self, vm):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(self.dir / "play.yaml"), "-e",
                                 json.dumps({"vm": vm, "network_config_dir": str(self.dir / "networks")})],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        return json.loads((self.dir / "out.json").read_text())

    def test_the_default_and_a_named_template(self):
        out = self.run_play({"template": None, "cpu": ""})
        self.assertEqual((out["template"]["name"], out["template"]["vm_id"], out["template"]["vm_name"]),
                         ("nixos-2605", 110, "nixos-template"))
        self.assertEqual(out["cpu"], "x86-64-v2-AES")  # the site's, through the template
        out = self.run_play({"template": "nixos-2611", "cpu": ""})
        self.assertEqual((out["template"]["name"], out["template"]["vm_id"]), ("nixos-2611", 9011))
        self.assertEqual(out["cpu"], "host")  # the template's own
        out = self.run_play({"template": "nixos-2611", "cpu": "x86-64-v2"})
        self.assertEqual(out["cpu"], "x86-64-v2")  # the host's wins


if __name__ == "__main__":
    unittest.main()
