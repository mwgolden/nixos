"""A jupyter host's kernel connections, from the network files
(docs/plans/completed/JUPYTER.md, story 3.1).

Used by roles/jupyter. Each connection comes from a kernel's
connections: and the target's contract (offers.yml, service_endpoint in
network_config.py, docs/plans/NEW-ROLES-DEVELOPMENT.md F8): never from the
target's role. A login on the hub's network is read from the target's
secrets; one on another network is a hand: key in the hub's own
(docs/plans/completed/HOST-SECRETS-SHARING.md, stories 1 and 3).
"""

import importlib.util
import pathlib
import re

_NC = []


def _nc():
    if not _NC:
        path = pathlib.Path(__file__).resolve().parent / "network_config.py"
        spec = importlib.util.spec_from_file_location("nixlab_network_config_for_jupyter", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NC.append(module)
    return _NC[0]


def _slug(text):
    return re.sub(r"[^A-Z0-9]", "_", str(text).upper())


def jupyter_connections(inventory, hid):
    """{connections, kernel_env, hand_spec} for a jupyter host:
      connections  one per (host, service, user) any kernel names: {name
                   (NIXLAB_<name>_* in kernels, nixlab_<name lower>.json in
                   $CREDENTIALS_DIRECTORY), service, host, address, port,
                   fqdn, tls (none, or pki: with the network's
                   certificate), extras, same_network, login (service_endpoint's),
                   user (a known user name, or ""), hand (for another
                   network: {user, password} key names in the hub's own
                   secrets, "" when not needed), hint}
      kernel_env   {kernel name: {variable: value}}: NIXLAB_CONNECTIONS and
                   each connection's address, port, name, tls and extras
      hand_spec    the hand: keys for host_secrets
      kernel_spark {kernel name: {connection, remote (SPARK_REMOTE), tls,
                   version (the cluster's Spark, for its Connect client),
                   token (whether the login file has one)}}: kernels with
                   spark:, whose driver is a connection like the others"""
    nc = _nc()
    hosts = inventory["hosts"]
    vm = hosts[hid]
    settings = vm.get("settings") or {}
    connections, by_key, kernel_env, hand_spec, kernel_spark = [], {}, {}, {}, {}
    for kernel in settings.get("kernels") or []:
        names = []
        spark = kernel.get("spark") if isinstance(kernel.get("spark"), dict) else {}
        # spark: is a connection to a spark-connect server, whose token (with
        # auth: token) is a login like any other's.
        wanted = list(kernel.get("connections") or [])
        if spark.get("connect"):
            wanted.append({"host": spark["connect"], "service": "spark-connect", "_spark": True})
        for conn in wanted:
            target = nc.service_target(inventory, hid, conn["host"])
            endpoint = nc.service_endpoint(inventory, target, conn.get("service") or None, hid, conn.get("user"))
            key = (target, endpoint["service"], conn.get("user") or "")
            if key not in by_key:
                t = hosts[target]
                name = _slug(t["name"] if t["network"]["name"] == vm["network"]["name"]
                             else f"{t['network']['name']}_{t['name']}")
                if conn.get("user"):
                    name += "_" + _slug(conn["user"])
                if any(c["name"] == name for c in connections):
                    name += "_" + _slug(endpoint["service"])
                login = endpoint["login"]
                hand = ""
                hint = ""
                if login["kind"] == "hand" or (login["kind"] == "secrets" and not endpoint["same_network"]):
                    prefix = f"CONN_{_slug(t['network']['name'])}_{_slug(t['name'])}"
                    if conn.get("user"):
                        prefix += "_" + _slug(conn["user"])
                    store = nc.network_secrets_store(inventory, t["network"]["name"])
                    if login["kind"] != "secrets":
                        where = f"a login made by hand on {t['name']}"
                    elif store:
                        where = (f"{t['network']['name']}/{login['path']} in {store['host_id']}'s OpenBao "
                                 f"(bao kv get {t['network']['name']}/{login['path']})")
                    else:
                        where = f"secrets/{t['network']['name']}/{login['path']}.env"
                    hand = {"user": "" if (login.get("user") or conn.get("user")) else f"{prefix}_USER",
                            "password": f"{prefix}_PASSWORD"}
                    if hand["user"]:
                        hand_spec[hand["user"]] = {"hand": f"the user name: {login.get('user_key') or 'the login'} in {where}"}
                    hand_spec[hand["password"]] = {"hand": f"the password: {login.get('password_key') or 'the login'} in {where}"}
                    hint = where
                by_key[key] = {"name": name, "service": endpoint["service"], "host": target,
                               "address": endpoint["address"], "port": endpoint["port"], "fqdn": endpoint["name"],
                               "tls": endpoint["tls"],
                               "extras": endpoint["extras"], "same_network": endpoint["same_network"],
                               "login": login, "user": login.get("user") or conn.get("user") or "",
                               "hand": hand, "hint": hint}
                connections.append(by_key[key])
            c = by_key[key]
            if conn.get("_spark"):
                tls = c["login"]["kind"] != "none" or nc.service_endpoint(
                    inventory, c["host"], "spark-connect", hid)["tls"] == "pki"
                remote = (f"sc://{c['fqdn']}:{c['port']}/;use_ssl=true" if tls
                          else f"sc://{c['address']}:{c['port']}/")
                kernel_spark[kernel["name"]] = {"connection": c["name"], "remote": remote, "tls": tls,
                                                "version": str(c["extras"].get("version") or ""),
                                                "token": c["login"]["kind"] != "none"}
                continue
            if c["name"] not in names:
                names.append(c["name"])
        env = {"NIXLAB_CONNECTIONS": ",".join(names)}
        for name in names:
            c = next(x for x in connections if x["name"] == name)
            env.update({f"NIXLAB_{name}_SERVICE": c["service"], f"NIXLAB_{name}_ADDRESS": c["address"],
                        f"NIXLAB_{name}_PORT": str(c["port"] or ""), f"NIXLAB_{name}_NAME": c["fqdn"],
                        f"NIXLAB_{name}_TLS": c["tls"]})
            for extra, value in c["extras"].items():
                env[f"NIXLAB_{name}_{_slug(extra)}"] = str(value or "")
        kernel_env[kernel["name"]] = env if names else {}
        if kernel["name"] in kernel_spark:
            ks = kernel_spark[kernel["name"]]
            # SparkSession.builder.getOrCreate() connects without arguments;
            # the kernel's launcher adds the token from its login file.
            kernel_env[kernel["name"]] = dict(kernel_env[kernel["name"]], SPARK_REMOTE=ks["remote"],
                                              NIXLAB_SPARK=ks["connection"] if ks["token"] else "")
            if ks["tls"]:
                kernel_env[kernel["name"]]["GRPC_DEFAULT_SSL_ROOTS_FILE_PATH"] = "/etc/ssl/certs/ca-certificates.crt"
    return {"connections": connections, "kernel_env": kernel_env, "hand_spec": hand_spec,
            "kernel_spark": kernel_spark}


class FilterModule:
    def filters(self):
        return {"jupyter_connections": jupyter_connections}
