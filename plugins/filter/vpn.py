"""Which of a router's VPN key files are no longer anyone's
(docs/plans/NETWORK-FEATURES-UI.md, decision 7).

The router's deploy keeps its keys in secrets/<network>/vpn/: <name>.key
and <name>.pub for the router and for each peer whose key the deploy made,
and <peer>.conf, each peer's client file. A peer taken out of settings.vpn
leaves its files behind, and a peer added later with the same name (a
replaced phone) would get the old key back. So the deploy deletes:

- <name>.key and <name>.pub of a name that is neither the router nor a peer
  whose key the deploy makes (a peer with its own public_key brought its
  key, so a key the deploy made for it earlier goes);
- <name>.conf of a name that isn't a peer.

    vpn_stale_files(paths, router, peers)
"""

import pathlib

KEY_SUFFIXES = (".key", ".pub")


def vpn_stale_files(paths, router, peers):
    """paths: the files in the VPN folder (any of them), router: the
    router's name, peers: settings.vpn.peers. The paths to delete, sorted.
    Anything that isn't a .key, .pub or .conf file is left alone."""
    peers = [p for p in peers or [] if isinstance(p, dict) and p.get("name")]
    made = {router} | {p["name"] for p in peers if not p.get("public_key")}
    named = {p["name"] for p in peers}
    stale = []
    for path in paths or []:
        p = pathlib.PurePath(path)
        if (p.suffix in KEY_SUFFIXES and p.stem not in made) or (p.suffix == ".conf" and p.stem not in named):
            stale.append(str(path))
    return sorted(stale)


class FilterModule:
    def filters(self):
        return {"vpn_stale_files": vpn_stale_files}
