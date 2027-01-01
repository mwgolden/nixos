"""Tests for plugins/filter/network_diagram.py.

    .venv/bin/python -m unittest discover -s tests

The full output for the fixture networks is compared with the files in
tests/fixtures/diagrams/. After changing the diagrams on purpose, rewrite
them with:

    UPDATE_DIAGRAMS=1 .venv/bin/python -m unittest discover -s tests -p test_diagram.py
"""

import importlib.util
import os
import re
import unittest

from test_derived import KEY, add_vpn, host, inventory
from test_dmz import add_dmz
from test_network_config import ROOT

spec = importlib.util.spec_from_file_location("network_diagram", ROOT / "plugins" / "filter" / "network_diagram.py")
nd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nd)

GOLDEN = ROOT / "tests" / "fixtures" / "diagrams"


def full(configs):
    """lab with a DMZ, an external proxy route, a reach: rule and a VPN."""
    add_dmz(configs)
    add_vpn(configs)
    host(configs, "lab", "proxy")["reach"] = [{"host": "postgres", "port": 5432}]
    configs["lab"]["hosts"].append(WORKSTATION)


WORKSTATION = {"name": "ws", "type": "workstation", "vm_id": 120, "ip": "10.1.0.20",
               "settings": {"user": "dev", "packages": ["uv", "nodejs_22"],
                            "tools": [{"npm": "@anthropic-ai/claude-code"},
                                      {"uv": "ruff", "version": "0.6.9"},
                                      {"curl": "https://example.com/install.sh",
                                       "creates": "~/.local/bin/thing"}]}}


def with_pki(configs):
    """full, plus a home OpenBao that is the TLS root for home and lab
    (docs/plans/completed/INTERNAL-CA.md)."""
    full(configs)
    configs["home"]["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 121, "ip": "192.168.1.20",
                                     "data_disk": {"size_gb": 10, "storage": "local-lvm"},
                                     "settings": {"tls": "pki", "pki": True}})
    for name in ("home", "lab"):
        configs[name]["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}


def mermaid(text):
    return text.split("```mermaid\n", 1)[1].split("```", 1)[0]


class Golden(unittest.TestCase):
    def check(self, name, text):
        path = GOLDEN / name
        if os.environ.get("UPDATE_DIAGRAMS"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.assertEqual(text, path.read_text())

    def test_lab(self):
        inv = inventory(full)
        self.check("lab.md", nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv)))

    def test_home(self):
        inv = inventory()
        self.check("home.md", nd.network_diagram(inv, "home", nd.network_diagram_deployed(inv)))

    def test_index(self):
        inv = inventory(full)
        self.check("README.md", nd.network_diagram_index(inv, ["home", "lab"], nd.network_diagram_deployed(inv)))

    def test_lab_with_pki(self):
        inv = inventory(with_pki)
        self.check("lab-pki.md", nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv)))

    def test_home_with_pki(self):
        inv = inventory(with_pki)
        self.check("home-pki.md", nd.network_diagram(inv, "home", nd.network_diagram_deployed(inv)))

    def test_index_with_pki(self):
        inv = inventory(with_pki)
        self.check("README-pki.md",
                   nd.network_diagram_index(inv, ["home", "lab"], nd.network_diagram_deployed(inv)))


class Pki(unittest.TestCase):
    """The TLS root, where a network uses one."""

    def setUp(self):
        self.inv = inventory(with_pki)
        self.all = nd.network_diagram_deployed(self.inv)

    def test_validates(self):
        from test_network_config import network_config
        configs = {}
        def keep(c):
            with_pki(c)
            configs.update(c)
        inventory(keep)
        self.assertEqual(network_config.network_config_errors(
            [{"file": k, "config": v} for k, v in configs.items()], 110, "192.168.1.10"), [])

    def test_isolated_network_draws_its_root(self):
        chart = mermaid(nd.network_diagram(self.inv, "lab", self.all))
        self.assertIn('ca(["TLS root home.openbao<br/>intermediate pki-lab, lab.home.arpa"])', chart)
        self.assertIn('ca -.->|"certificates, issued at deploy"| lan', chart)
        self.assertIn('ca -.->|"certificates, issued at deploy"| dmz', chart)

    def test_root_not_deployed(self):
        chart = mermaid(nd.network_diagram(self.inv, "lab", [h for h in self.all if h != "home.openbao"]))
        self.assertIn('intermediate pki-lab, lab.home.arpa<br/>not deployed"])', chart)

    def test_home_marks_the_root_host(self):
        text = nd.network_diagram(self.inv, "home", self.all)
        self.assertIn("TLS root, signs this network's certificates", mermaid(text))
        self.assertNotIn("ca([", mermaid(text))
        self.assertIn("openbao is a TLS root. It signs certificates for home, lab.", text)

    def test_section_and_summary(self):
        text = nd.network_diagram(self.inv, "lab", self.all)
        self.assertIn("TLS certificates from the home.openbao root.", text)
        self.assertIn("| home.openbao | pki-lab | *.lab.home.arpa | secrets/home/openbao-pki-root.crt |", text)

    def test_without_pki_nothing_changes(self):
        chart = mermaid(nd.network_diagram(inventory(full), "lab", self.all))
        self.assertNotIn("ca(", chart)
        self.assertNotIn("## TLS certificates", nd.network_diagram(inventory(full), "lab", self.all))


class Content(unittest.TestCase):
    def setUp(self):
        self.inv = inventory(full)
        self.all = nd.network_diagram_deployed(self.inv)

    def test_same_output_every_time(self):
        self.assertEqual(nd.network_diagram(self.inv, "lab", self.all),
                         nd.network_diagram(inventory(full), "lab", list(reversed(self.all))))

    def test_edges(self):
        chart = mermaid(nd.network_diagram(self.inv, "lab", self.all))
        self.assertIn('up <-->|"ens18 WAN 192.168.1.13"| h_router', chart)
        self.assertIn('h_router <-->|"ens20 DMZ 10.1.1.1"| dmz', chart)
        self.assertIn('up -.->|"port forward tcp 192.168.1.13:5432"| h_postgres', chart)
        self.assertIn('h_proxy -.->|"route git (external), tcp 3000"| h_forge', chart)
        # The proxy's own 443 and 80 forwards are drawn as the external route.
        self.assertNotIn("port forward tcp 192.168.1.13:443", chart)
        self.assertNotIn("port forward tcp 192.168.1.13:80", chart)
        self.assertIn('up -.->|"external routes 192.168.1.13:443<br/>git.lab.home.arpa"| h_proxy', chart)
        # reach: is drawn; the DMZ rule a proxy route makes isn't drawn twice.
        self.assertIn('h_proxy -.->|"reach tcp 5432"| h_postgres', chart)
        self.assertNotIn("reach tcp 3000", chart)
        self.assertIn('vpn -.->|"udp 192.168.1.13:51820"| h_router', chart)

    def test_hosts_in_their_zones(self):
        chart = mermaid(nd.network_diagram(self.inv, "lab", self.all))
        lan = chart.split("subgraph lan", 1)[1].split("    end", 1)[0]
        dmz = chart.split("subgraph dmz", 1)[1].split("    end", 1)[0]
        self.assertIn("h_postgres[", lan)
        self.assertIn("h_forge[", lan)
        self.assertIn("h_proxy[", dmz)
        self.assertNotIn("h_router[", lan + dmz)

    def test_not_deployed(self):
        text = nd.network_diagram(self.inv, "lab", [h for h in self.all if h != "lab.forge"])
        self.assertIn("not deployed", text)
        self.assertIn("    class h_forge pending", text)
        self.assertIn("| forge | gitea | 140 | lan | 10.1.0.14 | tcp 3000 | 40 GB on local-lvm at /var/lib/gitea | no |", text)
        self.assertIn("4 of 5 hosts deployed", text)

    def test_router_not_deployed_on_home(self):
        text = nd.network_diagram(self.inv, "home", [h for h in self.all if h != "lab.router"])
        self.assertIn("    class r_lab pending", text)

    def test_no_keys(self):
        text = nd.network_diagram(self.inv, "lab", self.all) + nd.network_diagram_index(self.inv, ["home", "lab"], self.all)
        self.assertNotIn(KEY, text)
        self.assertIn("| phone | 10.201.0.3 |", text)

    def test_node_ids_and_labels(self):
        def mutate(configs):
            host(configs, "lab", "postgres")["name"] = "end-db"
        inv = inventory(mutate)
        chart = mermaid(nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv)))
        self.assertIn("h_end_db[", chart)
        self.assertEqual(nd._label('a "b" <c>', "d"), '"a #quot;b#quot; #lt;c#gt;<br/>d"')
        # Every node ID is letters, digits and '_'.
        for node in re.findall(r"^\s*(\w[\w-]*)[\[(]", chart, re.M):
            self.assertRegex(node, r"^[A-Za-z][A-Za-z0-9_]*$")

    def test_same_names_in_two_networks(self):
        def mutate(configs):
            lab2 = {"network": dict(configs["lab"]["network"], name="lab2", bridge="vmbr6",
                                    cidr="10.6.0.0/24", gateway="10.6.0.1", nameserver="10.6.0.1",
                                    dhcp={"start": "10.6.0.100", "end": "10.6.0.199"}),
                    "hosts": [{"name": "router", "type": "router", "vm_id": 613, "ip": "10.6.0.1",
                               "wan_ip": "192.168.1.63"}]}
            configs["lab2"] = lab2
        inv = inventory(mutate)
        deployed = nd.network_diagram_deployed(inv)
        lab2 = nd.network_diagram(inv, "lab2", deployed)
        self.assertIn("router, VM 613", lab2)
        self.assertNotIn("VM 113", lab2)
        home = nd.network_diagram(inv, "home", deployed)
        self.assertIn("router of lab, VM 113", home)
        self.assertIn("router of lab2, VM 613", home)


class Deployed(unittest.TestCase):
    def test_by_id_and_name(self):
        inv = inventory()
        vms = [{"vmid": 113, "name": "router"}, {"vmid": 112, "name": "someone-else"}]
        self.assertEqual(nd.network_diagram_deployed(inv, vms), ["lab.router"])

    def test_without_proxmox_everything_counts(self):
        inv = inventory()
        self.assertEqual(nd.network_diagram_deployed(inv, None), sorted(inv["hosts"]))

    def test_tagged_networks(self):
        vms = [{"vmid": 112, "name": "postgres", "tags": "nixlab;net-lab;type-postgres"}]
        self.assertEqual(nd.vm_tagged_networks(vms, 112), ["lab"])
        self.assertEqual(nd.vm_tagged_networks(vms, 999), [])

    def test_networks_with_deployed_hosts(self):
        inv = inventory()
        self.assertEqual(nd.networks_with_deployed_hosts(inv, ["home", "lab"], ["lab.router"]), ["lab"])
        self.assertEqual(nd.networks_with_deployed_hosts(inv, ["home", "lab"], []), [])

    def test_targets_add_upstream(self):
        inv = inventory()
        self.assertEqual(nd.network_diagram_targets(inv, ["lab"]), ["lab", "home"])
        self.assertEqual(nd.network_diagram_targets(inv, ["home", "lab", "gone"]), ["home", "lab"])


class Software(unittest.TestCase):
    def test_tool_labels(self):
        self.assertEqual(nd._tool({"npm": "typescript"}), "typescript (npm)")
        self.assertEqual(nd._tool({"npm": "typescript", "version": "5.6.3"}), "typescript@5.6.3 (npm)")
        self.assertEqual(nd._tool({"uv": "ruff", "version": "0.6.9"}), "ruff@0.6.9 (uv)")
        self.assertEqual(nd._tool({"curl": "https://example.com/i.sh", "creates": "~/bin/x"}), "~/bin/x (curl)")
        self.assertEqual(nd._tool({"uv": "mytool", "repo": "owner/mytool", "ref": "v0.3.0"}),
                         "mytool (uv, owner/mytool@v0.3.0)")
        self.assertEqual(nd._tool({"npm": "n", "repo": "tj/n"}), "n (npm, tj/n)")
        self.assertEqual(nd._tool({"github": "BurntSushi/ripgrep", "version": "14.1.1", "bin": ["rg"]}),
                         "BurntSushi/ripgrep@14.1.1 (github)")
        self.assertEqual(nd._tool({"pip": "x"}), "? (unknown kind)")
        self.assertEqual(nd._tool({"github": "antirez/kilo", "source": True, "ref": "master", "bin": ["kilo"]}),
                         "antirez/kilo@master (github source)")
        self.assertEqual(nd._tool({"gitea": "me/t", "version": "0.2.0"}), "me/t@0.2.0 (gitea default)")
        self.assertEqual(nd._tool({"gitea": "me/s", "server": "home.gitea", "source": True, "ref": "main"}),
                         "me/s@main (gitea home.gitea source)")
        self.assertEqual(nd._tool({"uv": "mypkg", "repo": "me/mypkg", "server": "gitea", "ref": "v1"}),
                         "mypkg (uv, gitea:me/mypkg@v1)")

    def test_only_hosts_with_software(self):
        text = nd.network_diagram(inventory(full), "lab", nd.network_diagram_deployed(inventory(full)))
        section = text.split("## Software", 1)[1].split("\n## ", 1)[0]
        rows = [l for l in section.splitlines() if l.startswith("| ") and not l.startswith("| Host")]
        self.assertEqual([r.split(" | ")[0] for r in rows], ["| ws"])
        self.assertIn("uv, nodejs_22", rows[0])

    def test_no_section_without_software(self):
        inv = inventory()
        self.assertNotIn("## Software", nd.network_diagram(inv, "home", nd.network_diagram_deployed(inv)))
        self.assertNotIn("## Software", nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv)))


if __name__ == "__main__":
    unittest.main()


class Model(unittest.TestCase):
    """network_diagram_model, which the flowchart and the web UI draw from."""

    def test_isolated(self):
        inv = inventory(full)
        model = nd.network_diagram_model(inv, "lab", ["lab.router"])
        self.assertEqual(model["type"], "isolated")
        self.assertEqual([g["id"] for g in model["groups"]], ["lan", "dmz"])
        nodes = {n["id"]: n for n in model["nodes"]}
        self.assertEqual(nodes["up"]["kind"], "upstream")
        self.assertEqual(nodes["h_router"]["kind"], "router")
        self.assertIsNone(nodes["h_router"]["group"])
        self.assertEqual(nodes["h_proxy"]["group"], "dmz")
        self.assertEqual(nodes["h_proxy"]["host"], "lab.proxy")
        self.assertFalse(nodes["h_proxy"]["deployed"])
        self.assertEqual(nodes["vpn"]["shape"], "circle")
        self.assertEqual({e["kind"] for e in model["edges"]}, {"link", "flow", "blocked"})
        for e in model["edges"]:
            for end in (e["from"], e["to"]):
                self.assertTrue(end in nodes or end in ("lan", "dmz"), end)
        self.assertNotIn("h_router", model["pending"])
        self.assertIn("h_proxy", model["pending"])

    def test_home(self):
        inv = inventory()
        model = nd.network_diagram_model(inv, "home", [])
        self.assertEqual([g["id"] for g in model["groups"]], ["net"])
        self.assertTrue(all(n["group"] == "net" for n in model["nodes"]))
        ref = next(n for n in model["nodes"] if n["kind"] == "router_ref")
        self.assertEqual((ref["network"], ref["host"], ref["pending"]), ("lab", "lab.router", True))
        self.assertEqual(model["pending"][-1], ref["id"])

    def test_labels_are_not_escaped(self):
        inv = inventory(full)
        model = nd.network_diagram_model(inv, "lab", nd.network_diagram_deployed(inv))
        self.assertFalse(any("#quot;" in line or "<br/>" in line
                             for n in model["nodes"] for line in n["lines"]))

    def test_pending_keeps_file_order(self):
        # A DMZ host listed before LAN hosts is drawn after them, but the
        # Markdown's 'class ... pending' line lists hosts in file order.
        def dmz_first(configs):
            full(configs)
            hosts = configs["lab"]["hosts"]
            hosts.insert(1, hosts.pop(next(i for i, h in enumerate(hosts) if h["name"] == "proxy")))
        inv = inventory(dmz_first)
        model = nd.network_diagram_model(inv, "lab", [])
        self.assertEqual(model["pending"][:2], ["h_router", "h_proxy"])
        self.assertIn("    class " + ",".join(model["pending"]) + " pending",
                      nd.network_diagram(inv, "lab", []))


class Fields(unittest.TestCase):
    """The structured fields beside each node's lines (docs/plans/completed/NETWORK-MAP-LOOK.md 2.6)."""

    def nodes(self, network, configure=full):
        inv = inventory(configure)
        model = nd.network_diagram_model(inv, network, nd.network_diagram_deployed(inv))
        return inv, {n["id"]: n for n in model["nodes"]}

    def test_host_fields(self):
        inv, nodes = self.nodes("lab")
        proxy = nodes["h_proxy"]
        self.assertEqual({k: proxy[k] for k in ("vm_id", "ip", "type", "zone")},
                         {"vm_id": inv["hosts"]["lab.proxy"]["vm_id"], "ip": inv["hosts"]["lab.proxy"]["ip"],
                          "type": "proxy", "zone": "dmz"})
        self.assertEqual(proxy["fqdn"], "proxy." + inv["networks"]["lab"]["domain"])
        self.assertIn({"proto": "tcp", "port": 443}, proxy["ports"])
        self.assertIn({"proto": "tcp", "port": 80}, proxy["ports"])

    def test_ports_match_the_lines(self):
        # The ports field holds what the third line writes out.
        _, nodes = self.nodes("lab")
        for n in nodes.values():
            if n["kind"] == "host" and n["ports"]:
                self.assertEqual(", ".join(f"{p['proto']} {p['port']}" for p in n["ports"]), n["lines"][2])

    def test_router_and_its_reference(self):
        inv, nodes = self.nodes("lab")
        router = nodes["h_router"]
        self.assertEqual((router["vm_id"], router["type"], router["ports"]), (inv["hosts"]["lab.router"]["vm_id"], "router", []))
        _, home = self.nodes("home")
        ref = next(n for n in home.values() if n["kind"] == "router_ref")
        self.assertEqual(ref["ip"], inv["networks"]["lab"]["router_wan_ip"])
        self.assertEqual(ref["vm_id"], inv["hosts"]["lab.router"]["vm_id"])

    def test_home_hosts_have_their_home_names(self):
        _, nodes = self.nodes("home")
        host = next(n for n in nodes.values() if n["kind"] == "host")
        self.assertTrue(host["fqdn"].endswith(".home.arpa"), host["fqdn"])

    def test_markdown_unchanged(self):
        # The fields are only data: the Markdown and Mermaid output come from the lines.
        inv = inventory(full)
        text = nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv))
        self.assertNotIn("fqdn", text)
        self.assertNotIn("'proto'", text)


class ServicesAndHardware(unittest.TestCase):
    """services and hardware on host nodes (docs/plans/completed/NETWORK-MAP-LOOK.md 2.6, M5.2)."""

    def nodes(self, configure=full, network="lab"):
        inv = inventory(configure)
        model = nd.network_diagram_model(inv, network, nd.network_diagram_deployed(inv))
        return inv, {n["id"]: n for n in model["nodes"]}

    def test_routes(self):
        inv, nodes = self.nodes()
        net = inv["networks"]["lab"]
        for r in net["proxy_routes"]:
            services = nodes[nd._node(r["host"])]["services"]
            self.assertIn({"kind": "route", "name": r["name"], "proto": "tcp", "port": r["port"], "fqdn": r["fqdn"],
                           "external": bool(r["external"])}, services)

    def test_forwards(self):
        inv, nodes = self.nodes()
        forwards = inv["networks"]["lab"]["port_forwards"]
        self.assertTrue(forwards)
        for f in forwards:
            self.assertIn({"kind": "forward", "name": f["name"], "proto": f["proto"], "port": f["lan_port"],
                           "wan_port": f["wan_port"], "from": []}, nodes[nd._node(f["host"])]["services"])

    def test_dmz_access(self):
        # full gives the proxy reach: to postgres on 5432.
        _, nodes = self.nodes()
        self.assertIn({"kind": "reach", "name": "from proxy", "proto": "tcp", "port": 5432, "from": "proxy"},
                      nodes["h_postgres"]["services"])

    def test_dmz_rules_for_routes_are_not_repeated(self):
        inv, nodes = self.nodes()
        routed = {r["host"] for r in inv["networks"]["lab"]["proxy_routes"]}
        for host in routed:
            reaches = [s for s in nodes[nd._node(host)]["services"] if s["kind"] == "reach" and s["from"] == "proxy"]
            ports = {r["port"] for r in inv["networks"]["lab"]["proxy_routes"] if r["host"] == host}
            self.assertFalse([s for s in reaches if s["port"] in ports], host)

    def test_hardware_as_set(self):
        def sized(configs):
            full(configs)
            h = host(configs, "lab", "postgres")
            h.update({"cores": 4, "memory_mb": 8192, "cpu": "host"})
        _, nodes = self.nodes(sized)
        hw = nodes["h_postgres"]["hardware"]
        self.assertEqual((hw["cores"], hw["memory_mb"], hw["cpu"]), (4, 8192, "host"))
        self.assertEqual(hw["data_disks"], [{"size_gb": 20, "mount": "/var/lib/postgresql", "default": True,
                                              "remove": False}])

    def test_hardware_defaults_are_unknown(self):
        # Not set in the file: the VM keeps its own, which the files don't know.
        _, nodes = self.nodes()
        hw = nodes["h_proxy"]["hardware"]
        self.assertEqual((hw["cores"], hw["memory_mb"], hw["cpu"], hw["data_disks"]), (None, None, None, []))

    def test_no_services(self):
        _, nodes = self.nodes()
        self.assertEqual(nodes["h_ws"]["services"], [])


class RouterAndGroups(unittest.TestCase):
    """The router's interfaces and the groups' fields (docs/plans/completed/NETWORK-MAP-LOOK.md 2.6, M5.3)."""

    def model(self, network, configure=None):
        inv = inventory(configure) if configure else inventory()
        return inv, nd.network_diagram_model(inv, network, nd.network_diagram_deployed(inv))

    def test_home(self):
        inv, model = self.model("home")
        net = inv["networks"]["home"]
        self.assertEqual(model["groups"], [{"id": "net", "lines": model["groups"][0]["lines"], "zone": "home",
                                            "cidr": net["cidr"], "bridge": net["bridge"], "gateway": net["gateway"],
                                            "dhcp": None}])

    def test_isolated_without_dmz(self):
        inv, model = self.model("lab")
        net = inv["networks"]["lab"]
        self.assertEqual([g["id"] for g in model["groups"]], ["lan"])
        lan = model["groups"][0]
        self.assertEqual((lan["zone"], lan["cidr"], lan["bridge"], lan["gateway"]), ("lan", net["cidr"], net["bridge"], net["gateway"]))
        self.assertEqual(lan["dhcp"], {"start": str(net["dhcp"]["start"]), "end": str(net["dhcp"]["end"])} if net["dhcp"] else None)
        router = next(n for n in model["nodes"] if n["kind"] == "router")
        self.assertEqual([(i["name"], i["role"]) for i in router["interfaces"]], [("ens18", "wan"), ("ens19", "lan")])
        self.assertEqual(router["interfaces"][0]["ip"], net["router_wan_ip"])
        self.assertEqual(router["interfaces"][0]["bridge"], inv["networks"]["home"]["bridge"])

    def test_with_dmz(self):
        inv, model = self.model("lab", full)
        net = inv["networks"]["lab"]
        dmz = next(g for g in model["groups"] if g["id"] == "dmz")
        self.assertEqual((dmz["zone"], dmz["cidr"], dmz["bridge"], dmz["gateway"]),
                         ("dmz", net["dmz"]["cidr"], net["dmz"]["bridge"], net["dmz"]["gateway"]))
        router = next(n for n in model["nodes"] if n["kind"] == "router")
        self.assertEqual(router["interfaces"][2], {"name": "ens20", "role": "dmz", "ip": net["dmz"]["gateway"],
                                                   "bridge": net["dmz"]["bridge"]})

    def test_panels_fields(self):
        # docs/plans/NETWORK-FEATURES-UI.md, N1.4: what the DMZ's and VPN's panels read.
        inv, model = self.model("lab", full)
        net = inv["networks"]["lab"]
        dmz = next(g for g in model["groups"] if g["id"] == "dmz")
        self.assertEqual(dmz["hosts"], ["proxy"])
        self.assertIn({"name": next(r["name"] for r in net["dmz_rules"] if r["port"] == 5432), "src": "proxy",
                       "dst": "postgres", "proto": "tcp", "port": 5432}, dmz["rules"])
        self.assertEqual(len(dmz["rules"]), len(net["dmz_rules"]))
        router = next(n for n in model["nodes"] if n["kind"] == "router")
        self.assertEqual(router["dmz"], {"cidr": net["dmz"]["cidr"], "bridge": net["dmz"]["bridge"]})
        self.assertEqual(router["vpn"], {"cidr": "10.201.0.0/24", "peers": 2})
        vpn = next(n for n in model["nodes"] if n["kind"] == "vpn")
        self.assertEqual({k: vpn[k] for k in ("cidr", "address", "port", "endpoint")},
                         {"cidr": "10.201.0.0/24", "address": "10.201.0.1", "port": 51820, "endpoint": "192.168.1.13:51820"})
        self.assertEqual(vpn["peers"], [{"name": "laptop", "ip": "10.201.0.2", "own_key": False},
                                        {"name": "phone", "ip": "10.201.0.3", "own_key": True}])
        self.assertNotIn(KEY, str(model))  # a peer's public key isn't needed, so isn't sent

    def test_panels_fields_without_them(self):
        _, model = self.model("lab")
        router = next(n for n in model["nodes"] if n["kind"] == "router")
        self.assertEqual((router["dmz"], router["vpn"]), (None, None))
        self.assertFalse([n for n in model["nodes"] if n["kind"] == "vpn"])

    def test_link_labels_name_the_same_interfaces(self):
        _, model = self.model("lab", full)
        router = next(n for n in model["nodes"] if n["kind"] == "router")
        labels = [e["lines"][0] for e in model["edges"] if e["kind"] == "link"]
        for i in router["interfaces"]:
            self.assertIn(f"{i['name']} {i['role'].upper()} {i['ip']}", labels)
