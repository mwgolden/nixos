"""Tests for swap (docs/plans/SWAP.md): the swap: key's checks, vm.swap in
the model, and how the diagram shows it.

    .venv/bin/python -m unittest discover -s tests -p test_swap.py
"""

import importlib.util
import unittest

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

spec = importlib.util.spec_from_file_location("network_diagram", ROOT / "plugins" / "filter" / "network_diagram.py")
nd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nd)


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def add(self, kind="workstation", name="swappy", vm_id=966, ip="10.1.0.66", **extra):
        entry = {"name": name, "type": kind, "vm_id": vm_id, "ip": ip, **extra}
        if kind in nc.DATA_DISK_TYPES:
            entry.setdefault("data_disk", {"size_gb": 10, "storage": "local-lvm"})
        self.configs["lab"]["hosts"].append(entry)
        return entry

    def errors(self):
        return [e for e in nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP) if "host swappy (" in e]

    def warnings(self):
        return [w for w in nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)
                if "host swappy (" in w]

    def assertError(self, text):
        found = self.errors()
        self.assertTrue(any(text in e for e in found), f"no error with {text!r} in {found}")

    def inventory(self):
        return nc.network_config_inventory(self.configs)


class Checks(Base):
    def test_a_file_is_valid(self):
        self.add(swap={"size_mb": 2048})
        self.assertEqual(self.errors(), [])

    def test_every_key_is_valid(self):
        self.add(swap={"size_mb": 1024, "kind": "zram", "swappiness": 100}, memory_mb=4096)
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.warnings(), [])

    def test_on_a_service_type(self):
        self.add(kind="postgres", swap={"size_mb": 2048, "swappiness": 10})
        self.assertEqual(self.errors(), [])

    def test_must_be_a_mapping(self):
        self.add(swap=2048)
        self.assertError("swap must be a mapping")

    def test_needs_a_size(self):
        self.add(swap={"kind": "zram"})
        self.assertError("swap needs size_mb")

    def test_size_range(self):
        for size in (255, 65537, "2048", True, 1.5):
            with self.subTest(size=size):
                self.setUp()
                self.add(swap={"size_mb": size})
                self.assertError("swap.size_mb must be a whole number from 256 to 65536")
        for size in (256, 65536):
            with self.subTest(size=size):
                self.setUp()
                self.add(swap={"size_mb": size})
                self.assertEqual(self.errors(), [])

    def test_swappiness_range(self):
        for value in (-1, 201, "10", False):
            with self.subTest(value=value):
                self.setUp()
                self.add(swap={"size_mb": 1024, "swappiness": value})
                self.assertError("swap.swappiness must be a whole number from 0 to 200")
        self.setUp()
        self.add(swap={"size_mb": 1024, "swappiness": 0})
        self.assertEqual(self.errors(), [])

    def test_kind(self):
        self.add(swap={"size_mb": 1024, "kind": "partition"})
        self.assertError("swap.kind must be file or zram, not 'partition'")

    def test_unknown_keys(self):
        self.add(swap={"size_mb": 1024, "path": "/data/swap"})
        self.assertError("swap has keys it doesn't use: path")

    def test_refused_on_k3s(self):
        for kind in ("k3s_server", "k3s_agent"):
            with self.subTest(kind=kind):
                self.setUp()
                self.add(kind=kind, swap={"size_mb": 1024})
                self.assertError(f"a {kind} host can't have swap: kubelet won't start with swap on")

    def test_zram_larger_than_memory_warns(self):
        self.add(swap={"size_mb": 8192, "kind": "zram"}, memory_mb=4096)
        self.assertTrue(any("can't usefully be larger" in w for w in self.warnings()), self.warnings())

    def test_a_file_larger_than_memory_doesnt_warn(self):
        self.add(swap={"size_mb": 8192}, memory_mb=4096)
        self.assertEqual(self.warnings(), [])

    def test_refusals_name_every_refused_type(self):
        self.assertEqual(set(nc.SWAP_REFUSED_TYPES), {"k3s_server", "k3s_agent", nc.TRANSIT_GATEWAY})
        self.assertLessEqual(set(nc.SWAP_REFUSED_TYPES), set(nc.HOST_TYPES))


class Model(Base):
    def test_resolve(self):
        self.assertEqual(nc.resolve_swap({"type": "workstation"}), {})
        self.assertEqual(nc.resolve_swap({"swap": {"size_mb": 2048}}),
                         {"kind": "file", "size_mb": 2048, "swappiness": None, "path": "/swapfile"})
        self.assertEqual(nc.resolve_swap({"swap": {"size_mb": 512, "kind": "zram", "swappiness": 0}}),
                         {"kind": "zram", "size_mb": 512, "swappiness": 0, "path": ""})

    def test_inventory(self):
        self.add(swap={"size_mb": 2048, "swappiness": 10})
        hosts = self.inventory()["hosts"]
        self.assertEqual(hosts["lab.swappy"]["swap"],
                         {"kind": "file", "size_mb": 2048, "swappiness": 10, "path": "/swapfile"})
        self.assertTrue(all(h["swap"] == {} for k, h in hosts.items() if k != "lab.swappy"))


class Diagram(Base):
    def test_label(self):
        self.assertEqual(nd.swap_label({}), "")
        self.assertEqual(nd.swap_label({"kind": "file", "size_mb": 2048, "swappiness": None}), "2 GB file")
        self.assertEqual(nd.swap_label({"kind": "zram", "size_mb": 1536, "swappiness": 10}),
                         "1536 MB zram, swappiness 10")

    def test_hardware_and_doc(self):
        self.add(swap={"size_mb": 2048})
        inv = self.inventory()
        deployed = nd.network_diagram_deployed(inv)
        model = nd.network_diagram_model(inv, "lab", deployed)
        node = next(n for n in model["nodes"] if n.get("name") == "swappy")
        self.assertEqual(node["hardware"]["swap"]["size_mb"], 2048)
        others = [n for n in model["nodes"] if n.get("hardware") and n.get("name") != "swappy"]
        self.assertTrue(others and all(n["hardware"]["swap"] is None for n in others))
        doc = nd.network_diagram(inv, "lab", deployed)
        self.assertIn("| Swap |", doc)
        self.assertIn("2 GB file", doc)

    def test_no_column_without_swap(self):
        inv = self.inventory()
        self.assertNotIn("Swap", nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv)))


def render_swap_nix(**values):
    import jinja2
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=False)
    return env.from_string((ROOT / "modules" / "swap.nix.j2").read_text()).render(**values)


class SwapNix(unittest.TestCase):
    """modules/swap.nix.j2 (3.2)."""

    def body(self, swap):
        text = render_swap_nix(vm={"swap": nc.resolve_swap({"swap": swap}) if swap else {}})
        return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))

    def test_no_swap(self):
        self.assertEqual(self.body(None).strip(), "{ }")
        self.assertEqual("\n".join(l for l in render_swap_nix().splitlines() if not l.startswith("#")).strip(), "{ }")

    def test_a_file(self):
        body = self.body({"size_mb": 2048})
        self.assertIn('swapDevices = [ { device = "/swapfile"; size = 2048; } ];', body)
        self.assertNotIn("zramSwap", body)
        self.assertNotIn("swappiness", body)

    def test_swappiness(self):
        self.assertIn('boot.kernel.sysctl."vm.swappiness" = 0;', self.body({"size_mb": 2048, "swappiness": 0}))

    def test_zram(self):
        body = self.body({"size_mb": 1024, "kind": "zram"})
        self.assertIn("enable = true;", body)
        self.assertIn("memoryPercent = 100;", body)
        self.assertIn(f"memoryMax = {1024 * 1048576};", body)
        self.assertNotIn("swapDevices", body)

    def test_braces_balance(self):
        for swap in (None, {"size_mb": 512}, {"size_mb": 512, "kind": "zram", "swappiness": 5}):
            with self.subTest(swap=swap):
                body = self.body(swap)
                self.assertEqual(body.count("{"), body.count("}"))

    def test_common_imports_it_and_every_writer_writes_it(self):
        self.assertIn("./swap.nix", (ROOT / "modules" / "common.nix").read_text())
        for path in ("roles/nixos_base/tasks/main.yml", "playbooks/tasks/ui-host-configure.yml",
                     "proxmox/scripts/install-nix.yaml", "playbooks/check-eval.yaml", "playbooks/check-template.yaml"):
            with self.subTest(path=path):
                self.assertIn("swap.nix", (ROOT / path).read_text())


class Move(unittest.TestCase):
    def test_a_move_keeps_swap(self):
        import sys
        sys.path.insert(0, str(ROOT / "plugins" / "filter"))
        import network_move
        self.assertIn("swap", network_move.KEPT_KEYS)


if __name__ == "__main__":
    unittest.main()
