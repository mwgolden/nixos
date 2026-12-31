"""Service contracts (docs/plans/NEW-ROLES-DEVELOPMENT.md, F8): what types
offer in roles/<type>/offers.yml, service_endpoint, and hosts that use
services (SERVICE_USES): validated by service, with edges and secret
reads that follow.

    .venv/bin/python -m unittest discover -s tests -p test_services.py
"""

import unittest
from unittest import mock

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc


def configs():
    return {f["file"]: f["config"] for f in load_networks()}


def inventory(c):
    return nc.network_config_inventory(c)


class Offers(unittest.TestCase):
    def test_the_existing_types(self):
        self.assertEqual({k: sorted(nc.type_offers(k)) for k in ("postgres", "nats", "garage", "ldap", "webserver")},
                         {"postgres": ["postgresql"], "nats": ["nats"], "garage": ["s3"], "ldap": ["ldap"],
                          "webserver": []})

    def test_garage(self):
        e = nc.service_endpoint(inventory(configs()), "home.garage", "s3")
        self.assertEqual((e["address"], e["port"], e["tls"], e["extras"]), ("192.168.1.15", 3900, "none", {"region": "garage"}))
        self.assertEqual(e["login"], {"kind": "secrets", "path": "garage", "user_key": "GARAGE_ACCESS_KEY_ID", "user": "",
                                      "password_key": "GARAGE_SECRET_ACCESS_KEY"})

    def test_a_setting_beats_the_schemas_default(self):
        c = configs()
        next(h for h in c["home"]["hosts"] if h["name"] == "garage")["settings"]["s3_port"] = 3901
        self.assertEqual(nc.service_endpoint(inventory(c), "home.garage", "s3")["port"], 3901)

    def test_postgres_logs_in_as_a_declared_user(self):
        inv = inventory(configs())
        e = nc.service_endpoint(inv, "lab.postgres", "postgresql", user="analyst")
        self.assertEqual(e["login"]["path"], "postgres-users")
        self.assertEqual(e["login"]["password_key"], "ANALYST_PASSWORD")
        self.assertEqual(e["port"], 5432)
        with self.assertRaises(ValueError):
            nc.service_endpoint(inv, "lab.postgres", "postgresql")

    def test_ldap_base_dn_from_the_domain(self):
        c = configs()
        c["lab"]["hosts"].append({"name": "ldap", "type": "ldap", "vm_id": 960, "ip": "10.1.0.60"})
        e = nc.service_endpoint(inventory(c), "lab.ldap", "ldap")
        self.assertEqual((e["port"], e["login"], e["extras"]), (3890, {"kind": "hand"}, {"base_dn": "dc=lab,dc=home,dc=arpa"}))
        self.assertEqual(e["name"], "ldap.lab.home.arpa")

    def test_not_offered(self):
        with self.assertRaises(ValueError):
            nc.service_endpoint(inventory(configs()), "home.webserver", "s3")

    def test_same_network(self):
        inv = inventory(configs())
        self.assertTrue(nc.service_endpoint(inv, "home.garage", "s3", consumer="home.gitea")["same_network"])
        self.assertFalse(nc.service_endpoint(inv, "home.garage", "s3", consumer="lab.postgres")["same_network"])


def uses(host):
    return [{"ref": (host.get("settings") or {}).get("store", ""), "service": "s3", "setting": "store",
             "why": "keeps files there"}]


class Consumers(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(nc, "HOST_TYPES", nc.HOST_TYPES + ("fake_client",)),
                  mock.patch.object(nc, "SERVICE_USES", {"fake_client": uses})):
            p.start()
            self.addCleanup(p.stop)
        self.files = load_networks()
        self.c = {f["file"]: f["config"] for f in self.files}

    def client(self, store, network="home"):
        ip = {"home": "192.168.1.70", "lab": "10.1.0.70"}[network]
        self.c[network]["hosts"].append({"name": "client", "type": "fake_client", "vm_id": 970, "ip": ip,
                                         "settings": {"store": store}})

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def test_a_host_offering_it(self):
        self.client("garage")
        self.assertEqual(self.errors(), [])
        edges = [e for e in nc.host_relations(inventory(self.c)) if e["source"] == "service"]
        self.assertEqual([(e["from"], e["to"], e["port"], e["order"], e["why"]) for e in edges],
                         [("home.client", "home.garage", 3900, True, "keeps files there")])
        self.assertEqual(edges[0]["where"], "networks/home.yaml: host client, settings.store")

    def test_by_service_not_type(self):
        self.client("gitea")
        self.assertTrue(any("'gitea', which doesn't offer s3 (it offers git, oci-registry)" in e for e in self.errors()))

    def test_unknown_host(self):
        self.client("nowhere")
        self.assertTrue(any("'nowhere', which isn't a host on network home" in e for e in self.errors()))

    def test_another_network(self):
        self.client("home.garage", network="lab")
        self.assertEqual(self.errors(), [])
        edges = [e for e in nc.host_relations(inventory(self.c)) if e["source"] == "service"]
        self.assertEqual([(e["from"], e["to"]) for e in edges], [("lab.client", "home.garage")])

    def test_a_consumer_reads_the_targets_secrets(self):
        self.client("garage")
        self.assertEqual(nc.host_secrets_readers(inventory(self.c), "home.garage"), ["home.client"])


if __name__ == "__main__":
    unittest.main()
