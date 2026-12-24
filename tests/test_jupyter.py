"""Tests for jupyter hosts in network files (docs/plans/JUPYTER.md, story 1.1).

    .venv/bin/python -m unittest discover -s tests -p test_jupyter.py
"""

import unittest

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 50, "storage": "local-lvm"}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def hub(self, network="home", **extra):
        ip = {"home": "192.168.1.40", "lab": "10.1.0.40"}[network]
        entry = {"name": "jupyter", "type": "jupyter", "vm_id": 940, "ip": ip, "data_disk": dict(DISK),
                 "proxy": [{"name": "notebooks", "port": 8000}], **extra}
        self.configs[network]["hosts"].append(entry)
        if not any(h["type"] == "proxy" for h in self.configs[network]["hosts"]):
            proxy_ip = {"home": "192.168.1.41", "lab": "10.1.0.41"}[network]
            self.configs[network]["hosts"].append({"name": "proxy", "type": "proxy", "vm_id": 941, "ip": proxy_ip})
        return entry

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def assertError(self, text):
        found = self.errors()
        self.assertTrue(any(text in e for e in found), f"no error with {text!r} in {found}")

    def assertWarning(self, text):
        found = self.warnings()
        self.assertTrue(any(text in w for w in found), f"no warning with {text!r} in {found}")


class Validation(Base):
    def test_defaults(self):
        self.hub()
        self.assertEqual(self.errors(), [])
        self.assertFalse([w for w in self.warnings() if "jupyter" in w])

    def test_kernels(self):
        self.hub(settings={"kernels": [{"name": "python", "packages": ["pandas"]},
                                       {"name": "data-2", "display_name": "Data", "packages": []}]})
        self.assertEqual(self.errors(), [])

    def test_kernel_names(self):
        self.hub(settings={"kernels": [{"name": "Python", "packages": []}]})
        self.assertError("settings.kernels[0].name must be lowercase letters")

    def test_kernel_names_are_unique(self):
        self.hub(settings={"kernels": [{"name": "python", "packages": []}, {"name": "python", "packages": []}]})
        self.assertError("settings.kernels[1].name python is used by another kernel")

    def test_a_kernel_needs_packages(self):
        self.hub(settings={"kernels": [{"name": "python"}]})
        self.assertError("settings.kernels[0].packages must be a list")

    def test_package_names(self):
        self.hub(settings={"kernels": [{"name": "python", "packages": ["pandas", "rm -rf /"]}]})
        self.assertError("'rm -rf /' isn't a python3Packages name")

    def test_no_kernels(self):
        self.hub(settings={"kernels": []})
        self.assertError("settings.kernels must be a list of kernels")

    def test_never_exposed(self):
        self.hub(network="lab", expose=[{"port": 8000}])
        self.assertError("expose: port 8000 is the hub's plain HTTP")

    def test_without_a_route(self):
        self.hub(proxy=[])
        self.assertWarning("it has no proxy: route")

    def test_pyspark(self):
        self.hub(settings={"kernels": [{"name": "python", "packages": ["pyspark"]}]})
        self.assertWarning("packages has pyspark")

    def test_registered(self):
        for names in (nc.HOST_TYPES, nc.DATA_DISK_TYPES, nc.SECRET_TYPES):
            self.assertIn("jupyter", names)


if __name__ == "__main__":
    unittest.main()
