"""Tests for deploying a network's hosts in parallel
(docs/plans/PARALLEL-DEPLOY.md).

    .venv/bin/python -m unittest discover -s tests
"""

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent


def tasks_in(path):
    """Every task in a tasks file, blocks opened up."""
    out = []

    def walk(items):
        for t in items or []:
            if not isinstance(t, dict):
                continue
            out.append(t)
            for key in ("block", "rescue", "always"):
                walk(t.get(key))

    walk(yaml.safe_load(path.read_text()))
    return out


class KnownHostsTasks(unittest.TestCase):
    """Hosts deployed together run each task at the same time. The
    known_hosts module rewrites the whole file, so two at once can undo
    each other's removals: every one in a deploy must run one host at a
    time."""

    DEPLOY_ROLES = ("nixos_base", "host_deploy", "proxmox_vm", "host_secrets")

    def test_known_hosts_tasks_are_throttled(self):
        found = []
        for role in self.DEPLOY_ROLES:
            for path in sorted((ROOT / "roles" / role / "tasks").glob("*.yml")):
                for t in tasks_in(path):
                    if "ansible.builtin.known_hosts" in t or "known_hosts" in t:
                        found.append((path.relative_to(ROOT), t.get("name"), t.get("throttle")))
        self.assertGreaterEqual(len(found), 3)
        for path, name, throttle in found:
            with self.subTest(task=f"{path}: {name}"):
                self.assertEqual(throttle, 1)


if __name__ == "__main__":
    unittest.main()
