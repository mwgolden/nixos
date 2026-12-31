"""Workstation tools from a Gitea (docs/plans/GITHUB-TOOLS.md, "Gitea
servers", phase 3c): the gitea kind and server: in the checks, gitea's git
service, the workstation's uses of it (validation, edges, secret readers),
the servers' addresses and tokens, and what the deploy does with them.

    .venv/bin/python -m unittest discover -s tests -p test_workstation_gitea.py
"""

import copy
import json
import pathlib
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import network_config as nc  # noqa: E402
import workstation as ws  # noqa: E402

TEMPLATE_VM_ID, TEMPLATE_IP = 110, "192.168.1.10"
HOME = "/home/dev"
GITEA_TOOLS = [{"gitea": "me/mytool", "version": "0.2.0"}, {"uv": "mypkg", "repo": "me/mypkg", "server": "gitea"}]


def configs(home_pki=True, lab_pki=True, lab_gitea=False, lab_proxy=False, ws_on="home", tools=None, reach=None):
    loaded = copy.deepcopy({p.stem: yaml.safe_load(p.read_text()) for p in sorted(FIXTURES.glob("*.yaml"))})
    home, lab = loaded["home"], loaded["lab"]
    if home_pki:
        home["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}
        home["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
                              "data_disk": {"size_gb": 10, "storage": "local-lvm"},
                              "settings": {"tls": "pki", "pki": True}})
    if lab_pki:
        lab["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}
    if lab_gitea:
        lab["hosts"].append({"name": "gitea", "type": "gitea", "vm_id": 965, "ip": "10.1.0.65",
                             "data_disk": {"size_gb": 10, "storage": "local-lvm"},
                             **({"proxy": [{"name": "git", "port": 3000}]} if lab_proxy else {})})
    if lab_proxy:
        lab["network"].setdefault("dmz", {"bridge": "vmbr6", "cidr": "10.1.1.0/24", "gateway": "10.1.1.1"})
        lab["hosts"].append({"name": "proxy", "type": "proxy", "zone": "dmz", "vm_id": 966, "ip": "10.1.1.10"})
    host = {"name": "ws", "type": "workstation", "vm_id": 970,
            "ip": "192.168.1.70" if ws_on == "home" else "10.1.0.70",
            "settings": {"user": "dev", "packages": ["uv"], "tools": GITEA_TOOLS if tools is None else tools}}
    if reach:
        host["reach"] = reach
    loaded[ws_on]["hosts"].append(host)
    return loaded


def files(c):
    return [{"file": k, "config": v} for k, v in c.items()]


def problems(c):
    f = files(c)
    return (nc.network_config_errors(f, TEMPLATE_VM_ID, TEMPLATE_IP),
            nc.network_config_warnings(f, TEMPLATE_VM_ID, TEMPLATE_IP))


def servers(c, host="home.ws", tools=None):
    inv = nc.network_config_inventory(c)
    return ws.workstation_gitea_servers(inv, host, inv["hosts"][host]["settings"]["tools"] if tools is None else tools)


class Checks(unittest.TestCase):
    def errors(self, tools):
        return ws.workstation_tools_errors(tools)

    def assertInvalid(self, tools, text):
        errors = self.errors(tools)
        self.assertTrue(any(text in e for e in errors), errors)

    def test_valid(self):
        self.assertEqual(self.errors([
            {"gitea": "me/mytool"},
            {"gitea": "me/other.tool_x", "server": "gitea", "version": "0.2.0", "bin": ["other"]},
            {"gitea": "me/scripts", "server": "home.gitea", "source": True, "ref": "main", "bin": ["bin/s"]},
            {"uv": "mypkg", "repo": "me/mypkg", "server": "home.gitea", "ref": "v1.0.0"},
            {"npm": "thing", "repo": "me/thing", "server": "gitea"},
        ]), [])

    def test_bad_server(self):
        for server in ("Gitea", "a.b.c", "-x", "x;y", "https://git.home.arpa", 5):
            self.assertInvalid([{"gitea": "me/t", "server": server}], "server must name a gitea host")

    def test_server_goes_with_repo(self):
        self.assertInvalid([{"uv": "x", "server": "gitea"}], "server goes with repo:")

    def test_server_not_on_github_or_curl(self):
        self.assertInvalid([{"github": "o/r", "server": "gitea"}], "unknown setting server")

    def test_bad_names(self):
        for name in ("me", "me/a/b", "me/..", "../x", "-me/x"):
            self.assertInvalid([{"gitea": name}], "gitea must be a repository")

    def test_twice_on_one_server_but_not_two(self):
        self.assertInvalid([{"gitea": "me/t"}, {"gitea": "Me/T", "bin": ["t2"]}], "listed twice")
        self.assertEqual(self.errors([{"gitea": "me/t", "server": "gitea"},
                                      {"gitea": "me/t", "server": "home.gitea", "bin": ["t2"]}]), [])

    def test_commands_shared_with_github_tools(self):
        self.assertInvalid([{"github": "o/rg", "bin": ["rg"]}, {"gitea": "me/rg"}], "puts rg on PATH")


class Offer(unittest.TestCase):
    def test_git_and_the_registry(self):
        self.assertEqual(sorted(nc.type_offers("gitea")), ["git", "oci-registry"])
        self.assertEqual(nc._only_service("gitea"), "oci-registry")

    def test_endpoint_on_home(self):
        inv = nc.network_config_inventory(configs())
        e = nc.service_endpoint(inv, "home.gitea", "git", "home.ws")
        self.assertEqual((e["name"], e["port"], e["tls"], e["login"]), ("gitea.home.arpa", 3000, "pki", {"kind": "hand"}))

    def test_plain_when_https_is_off(self):
        c = configs()
        next(h for h in c["home"]["hosts"] if h["name"] == "gitea")["settings"]["https"] = False
        self.assertEqual(nc.service_endpoint(nc.network_config_inventory(c), "home.gitea", "git")["tls"], "none")


class Validation(unittest.TestCase):
    def test_home(self):
        errors, warnings = problems(configs())
        self.assertEqual([e for e in errors if "ws" in e], [])
        self.assertEqual([w for w in warnings if "host ws " in w and "tools" in w], [])

    def test_edges_and_secret_readers(self):
        inv = nc.network_config_inventory(configs())
        edges = [e for e in nc.host_relations(inv) if e["source"] == "service" and e["from"] == "home.ws"]
        self.assertEqual([(e["to"], e["port"], e["order"], e["login"]) for e in edges],
                         [("home.gitea", 3000, True, "hand")])
        self.assertNotIn("home.ws", nc.host_secrets_readers(inv, "home.gitea"))

    def test_no_gitea_on_the_network(self):
        errors, _ = problems(configs(ws_on="lab", tools=[{"gitea": "me/t"}]))
        self.assertTrue(any("settings.tools[0] names no server, and no host on this network offer git" in e
                            for e in errors), errors)

    def test_plain_http(self):
        errors, _ = problems(configs(home_pki=False, tools=[{"gitea": "me/t"}]))
        self.assertTrue(any("home.gitea serves Gitea over plain HTTP" in e for e in errors), errors)

    def test_a_route_on_its_own_network(self):
        errors, _ = problems(configs(ws_on="lab", lab_gitea=True, lab_proxy=True, lab_pki=False,
                                     tools=[{"gitea": "me/t"}]))
        self.assertEqual([e for e in errors if "settings.tools" in e], [])

    def test_upstream_needs_reach(self):
        tools = [{"gitea": "me/t", "server": "home.gitea"}]
        _, warnings = problems(configs(ws_on="lab", tools=tools))
        self.assertTrue(any("Add {host: home.gitea, port: 3000} to its reach:" in w for w in warnings), warnings)
        errors, warnings = problems(configs(ws_on="lab", tools=tools, reach=[{"host": "home.gitea", "port": 3000}]))
        self.assertEqual([e for e in errors if "settings.tools" in e], [])
        self.assertEqual([w for w in warnings if "settings.tools" in w], [])

    def test_upstream_with_another_pki(self):
        _, warnings = problems(configs(ws_on="lab", lab_pki=False, tools=[{"gitea": "me/t", "server": "home.gitea"}],
                                       reach=[{"host": "home.gitea", "port": 3000}]))
        self.assertTrue(any("certificate is from home.openbao's PKI, which this network doesn't use" in w
                            for w in warnings), warnings)

    def test_only_the_upstream(self):
        errors, _ = problems(configs(lab_gitea=True, tools=[{"gitea": "me/t", "server": "lab.gitea"}]))
        self.assertTrue(any("a workstation installs tools from a gitea on its own network." in e for e in errors), errors)


class ToolWarnings(unittest.TestCase):
    """Decision 11: the network checker runs workstation_tools_errors as warnings."""

    def test_a_bad_tool_is_a_warning_at_its_field(self):
        errors, warnings = problems(configs(tools=[{"uv": "ruff"}, {"uv": "x", "repo": "o/x", "ref": "feature/x"}]))
        self.assertEqual([e for e in errors if "settings.tools" in e], [])
        self.assertTrue(any(w.startswith("host ws (network home): settings.tools[1].ref must be a tag") for w in warnings),
                        warnings)

    def test_tools_not_also_checked_by_the_schema(self):
        _, warnings = problems(configs(tools=[{"uv": 5}]))
        self.assertEqual([w for w in warnings if "settings.tools" in w],
                         ["host ws (network home): settings.tools[0].uv must be a string."])


class Servers(unittest.TestCase):
    def test_home(self):
        out = servers(configs())
        self.assertEqual(out["problems"], [])
        self.assertEqual(out["servers"], {
            "": {"host": "home.gitea", "base": "https://gitea.home.arpa:3000/", "api": "https://gitea.home.arpa:3000/api/v1"},
            "gitea": {"host": "home.gitea", "base": "https://gitea.home.arpa:3000/",
                      "api": "https://gitea.home.arpa:3000/api/v1"}})

    def test_route_and_proxy_ca(self):
        c = configs(ws_on="lab", lab_gitea=True, lab_proxy=True, lab_pki=False, tools=[{"gitea": "me/t"}])
        out = servers(c, "lab.ws")
        self.assertEqual(out["servers"][""]["base"], "https://git.lab.home.arpa/")
        self.assertEqual(out["proxy_cas"], [{"network": "lab", "proxy": "proxy"}])
        with_pki = servers(configs(ws_on="lab", lab_gitea=True, lab_proxy=True, tools=[{"gitea": "me/t"}]), "lab.ws")
        self.assertEqual(with_pki["proxy_cas"], [])

    def test_upstream(self):
        tools = [{"gitea": "me/t", "server": "home.gitea"}]
        missing = servers(configs(ws_on="lab", tools=tools), "lab.ws")
        self.assertIn("without {host: home.gitea, port: 3000} in its reach:", missing["problems"][0])
        ok = servers(configs(ws_on="lab", tools=tools, reach=[{"host": "home.gitea", "port": 3000}]), "lab.ws")
        self.assertEqual((ok["problems"], ok["servers"]["home.gitea"]["base"]), ([], "https://gitea.home.arpa:3000/"))
        other_pki = servers(configs(ws_on="lab", lab_pki=False, tools=tools,
                                    reach=[{"host": "home.gitea", "port": 3000}]), "lab.ws")
        self.assertIn("won't trust it", other_pki["problems"][0])

    def test_plain_and_missing(self):
        self.assertIn("plain HTTP", servers(configs(home_pki=False))["problems"][0])
        self.assertIn("no single gitea host", servers(configs(ws_on="lab", tools=[{"gitea": "me/t"}]), "lab.ws")["problems"][0])
        self.assertIn("nowhere isn't a gitea host",
                      servers(configs(tools=[{"gitea": "me/t", "server": "nowhere"}]))["problems"][0])

    def test_no_gitea_tools(self):
        self.assertEqual(servers(configs(tools=[{"uv": "ruff"}])), {"servers": {}, "problems": [], "proxy_cas": []})


class Tokens(unittest.TestCase):
    ONE = {"": {"host": "home.gitea", "base": "https://g/"}}
    TWO = {"": {"host": "lab.gitea", "base": "https://a/"}, "home.gitea": {"host": "home.gitea", "base": "https://b/"}}

    def test_plain_with_one_server(self):
        self.assertEqual(ws.workstation_gitea_tokens({"WORKSTATION_GITEA_TOKEN": "t"}, self.ONE),
                         {"tokens": {"home.gitea": "t"}, "problems": []})

    def test_per_server(self):
        out = ws.workstation_gitea_tokens({"WORKSTATION_GITEA_TOKEN_HOME_GITEA": "h", "WORKSTATION_GITEA_TOKEN_LAB_GITEA": "l"},
                                          self.TWO)
        self.assertEqual(out, {"tokens": {"home.gitea": "h", "lab.gitea": "l"}, "problems": []})

    def test_plain_with_two_is_an_error(self):
        out = ws.workstation_gitea_tokens({"WORKSTATION_GITEA_TOKEN": "secret-value"}, self.TWO)
        self.assertIn("name each one's token WORKSTATION_GITEA_TOKEN_HOME_GITEA, WORKSTATION_GITEA_TOKEN_LAB_GITEA",
                      out["problems"][0])
        self.assertNotIn("secret-value", " ".join(out["problems"]))

    def test_unknown_name(self):
        out = ws.workstation_gitea_tokens({"WORKSTATION_GITEA_TOKEN_OTHER": "x"}, self.ONE)
        self.assertEqual(out["problems"], ["WORKSTATION_GITEA_TOKEN_OTHER names no Gitea server the tools use "
                                           "(they use WORKSTATION_GITEA_TOKEN_HOME_GITEA)."])

    def test_git_auth_env_for_github(self):
        import base64
        env = ws.workstation_git_auth_env("ghp_x", "https://github.com")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraHeader")
        kind, value = env["GIT_CONFIG_VALUE_0"].split(": ", 1)[1].split(" ")
        self.assertEqual((kind, base64.b64decode(value).decode()), ("basic", "x-access-token:ghp_x"))
        self.assertEqual(ws.workstation_git_auth_env("ghp_x", ""), {})

    def test_git_auth_env(self):
        self.assertEqual(ws.workstation_git_auth_env("", "https://g/"), {})
        self.assertEqual(ws.workstation_git_auth_env("tok", "https://gitea.home.arpa:3000/"), {
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://gitea.home.arpa:3000/.extraHeader",
            "GIT_CONFIG_VALUE_0": "Authorization: token tok"})


class Actions(unittest.TestCase):
    SERVERS = {"": {"host": "home.gitea", "base": "https://gitea.home.arpa:3000/", "api": "https://gitea.home.arpa:3000/api/v1"},
               "gitea": {"host": "home.gitea", "base": "https://gitea.home.arpa:3000/",
                         "api": "https://gitea.home.arpa:3000/api/v1"}}

    def inst(self, gitea=None, uv=None):
        return {"npm": {}, "uv": uv or {}, "curl": {}, "github": {}, "gitea": gitea or {},
                "available": {"npm": True, "uv": True}}

    def actions(self, tools, record=None, inst=None, upgrade=False):
        return ws.workstation_tool_actions(tools, record or [], inst or self.inst(), upgrade, HOME, self.SERVERS)

    def test_release_item(self):
        a = self.actions([{"gitea": "Me/MyTool", "version": "0.2.0"}])[0]
        self.assertEqual((a["action"], a["argv"], a["entry"]["host"]), ("install", None, "home.gitea"))
        self.assertEqual({k: a["github"][k] for k in ("kind", "dir", "api", "web", "ca_path", "server", "token_name")}, {
            "kind": "gitea", "dir": "/home/dev/.local/share/nixlab/gitea/home.gitea/me/mytool",
            "api": "https://gitea.home.arpa:3000/api/v1", "web": "https://gitea.home.arpa:3000",
            "ca_path": "/etc/ssl/certs/ca-certificates.crt", "server": "home.gitea",
            "token_name": "WORKSTATION_GITEA_TOKEN_HOME_GITEA"})

    def test_source_item(self):
        a = self.actions([{"gitea": "me/scripts", "source": True, "ref": "main", "bin": ["bin/s"]}])[0]
        self.assertEqual(a["github"]["url"], "https://gitea.home.arpa:3000/me/scripts")

    def test_default_and_named_server_are_one_tool(self):
        """server: gitea and no server: name the same host, so the folder and the key are the same."""
        record = ws.workstation_tool_record([{"gitea": "me/t", "version": "1.0"}], self.SERVERS)
        inst = self.inst(gitea={"home.gitea/me/t": "1.0"})
        self.assertEqual([(a["action"], a["entry"]["name"]) for a in
                          self.actions([{"gitea": "me/t", "server": "gitea", "version": "1.0"}], record, inst)],
                         [("keep", "me/t")])

    def test_removed(self):
        record = ws.workstation_tool_record([{"gitea": "me/t"}], self.SERVERS)
        out = self.actions([], record, self.inst(gitea={"home.gitea/me/t": "v1"}))
        self.assertEqual([(a["action"], a["github"]["dir"]) for a in out],
                         [("uninstall", "/home/dev/.local/share/nixlab/gitea/home.gitea/me/t")])

    def test_uv_and_npm_from_the_server(self):
        out = self.actions([{"uv": "mypkg", "repo": "me/mypkg", "server": "gitea", "ref": "v0.3.0"},
                            {"npm": "thing", "repo": "me/thing"}, {"npm": "other", "repo": "me/other", "server": "gitea"}])
        self.assertEqual(out[0]["argv"], ["uv", "tool", "install", "--from",
                                          "mypkg @ git+https://gitea.home.arpa:3000/me/mypkg@v0.3.0", "mypkg"])
        self.assertEqual(out[0]["env"], {"UV_NATIVE_TLS": "1", "NODE_EXTRA_CA_CERTS": "/etc/ssl/certs/ca-certificates.crt",
                                         "GIT_SSL_CAINFO": "/etc/ssl/certs/ca-certificates.crt"})
        self.assertEqual(out[1]["argv"][-1], "github:me/thing")
        self.assertEqual(out[1]["env"], {})
        self.assertEqual(out[2]["argv"][-1], "git+https://gitea.home.arpa:3000/me/other.git")

    def test_moving_a_repo_to_another_server_reinstalls(self):
        tool = {"uv": "mypkg", "repo": "me/mypkg", "ref": "v0.3.0"}
        record = ws.workstation_tool_record([tool], self.SERVERS)
        moved = dict(tool, server="gitea")
        self.assertEqual([a["action"] for a in self.actions([moved], record, self.inst(uv={"mypkg": "0.3.0"}))],
                         ["reinstall"])

    def test_own_gitea_links_arent_clashes(self):
        base, gitea = "/h/.local/share/nixlab/github", "/h/.local/share/nixlab/gitea"
        stats = [{"item": "t", "stat": {"exists": True, "islnk": True, "path": "/h/.local/bin/t",
                                        "lnk_target": gitea + "/home.gitea/me/t/v1/t"}}]
        self.assertEqual(ws.workstation_github_clashes(stats, [base, gitea]), [])
        self.assertEqual(len(ws.workstation_github_clashes(stats, base)), 1)

    def test_installed_files(self):
        import base64
        base = "/home/dev/.local/share/nixlab/gitea"
        results = [{"source": f"{base}/home.gitea/me/t/installed",
                    "content": base64.b64encode(json.dumps({"tag": "v1"}).encode()).decode()},
                   {"source": f"{base}/me/t/installed", "content": base64.b64encode(b'{"tag": "x"}').decode()}]
        self.assertEqual(ws.workstation_github_installed(results, base, 3), {"home.gitea/me/t": "v1"})

    def test_versions(self):
        inst = self.inst(gitea={"home.gitea/me/t": "v1"})
        self.assertEqual(ws.workstation_tool_versions([{"gitea": "me/t", "version": "v1"}], inst, self.SERVERS),
                         ["gitea: home.gitea: me/t v1 (pinned)"])
        self.assertEqual(ws.workstation_pin_errors([{"gitea": "me/t", "version": "1"}], inst, self.SERVERS), [])

    def test_gitea_errors_name_the_server(self):
        item = self.actions([{"gitea": "me/t"}])[0]
        out = ws.workstation_github_release([{"status": 401, "json": {"message": "token is required"}}],
                                            item, "x86_64", None, HOME)
        self.assertIn("home.gitea refused the request (401: token is required)", out["error"])
        self.assertIn("WORKSTATION_GITEA_TOKEN_HOME_GITEA", out["error"])
        hidden = ws.workstation_github_release([{"status": 404}], item, "x86_64", None, HOME)
        self.assertIn("home.gitea answers 404 for a private repo without a token: set "
                      "WORKSTATION_GITEA_TOKEN_HOME_GITEA", hidden["error"])


if __name__ == "__main__":
    unittest.main()
