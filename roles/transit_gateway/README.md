# Transit gateway

A NixOS VM that routes between isolated networks, as AWS Transit Gateway does, and the only host of a network of `type: transit`. See [docs/plans/completed/TRANSIT-GATEWAY.md](../../docs/plans/completed/TRANSIT-GATEWAY.md).

```yaml
# networks/transit.yaml
network:
  name: transit
  type: transit
  bridge: vmbr20            # VLAN-aware, made by the deploy
  cidr: 10.255.0.0/24       # the attachments' /30 links come from here
  upstream: home            # where the gateway's management card is
  attachments:
    - {network: lab, vlan: 101, link: 10.255.0.0/30, route_table: spokes}
    - {network: shared, vlan: 103, link: 10.255.0.8/30, route_table: services}
  route_tables:
    - name: spokes
      propagations: [shared]
    - name: services
      propagations: [lab]
hosts:
  - name: tgw
    type: transit_gateway
    vm_id: 120
    ip: 192.168.1.20        # on home: SSH from the deploy, nothing else
```

It has no `settings:` and no secrets. Everything it does comes from the transit network's `attachments:` and `route_tables:` ([networks/README.md](../../networks/README.md#transit-networks)).

## How it routes

| Card | Proxmox | What |
|---|---|---|
| `ens18` | `net0` on the upstream's bridge | Management: SSH from the deploy. Nothing is forwarded to or from it. |
| `ens19` | `net1` on the transit bridge, `trunks=` every attachment's vlan | No address. Carries the VLANs. |
| `tgw<vlan>` | a VLAN on `ens19` | The gateway's side of an attachment's `/30` link (its first address). The attached network's router has the second, on its own `net3`, tagged with the vlan. |

- Each route table is a kernel routing table (100, 101, … in the file's order). A rule per attachment, `iif tgw<vlan> lookup <table>`, makes traffic from that network use its associated table, and only that one: each table ends with `unreachable default`, so a miss never falls through to the main table's default route to home.
- A route to an attachment goes `via` its router's link address. A blackhole drops quietly. The routes are those of `transit_effective_routes` ([plugins/filter/transit.py](../../plugins/filter/transit.py)): propagated subnets, with static routes replacing any with the same prefix, most specific first.
- nftables forwards only between `tgw*` interfaces. Before connection tracking (table `transit-antispoof`), it drops any packet whose source isn't one of its attachment's subnets, so one network can't pretend to be another, not even inside another's connection. The reverse path check is off, since an attachment's table has no route back to its own network.
- Nothing is NATed. Hosts see each other's real addresses.

A route doesn't open anything by itself. The spoke routers still drop everything except the `reach:` entries naming hosts on other attached networks, which open one host's port to one host, on both routers.

## Deploying

```bash
source proxmox/.env
ansible-playbook playbooks/deploy-host.yaml -e network=transit -e host=tgw
```

The deploy makes the transit bridge (VLAN-aware, no ports, no address) if it's missing. A route table change needs only the gateway redeployed. Adding or removing an attachment also needs the attached network's router redeployed, which adds or removes its `net3`.

To look at it on the gateway:

```bash
ip -4 rule show                  # which table each attachment uses
ip -4 route show table 100       # a table
nft list table inet transit-antispoof
nft list chain inet nixos-fw forward-allow
journalctl -u transit-routes
```

## Files

| File | Purpose |
|---|---|
| `files/configuration.nix` | NixOS configuration: VLANs, addresses, forwarding rules, the `transit-routes` unit that loads the tables and rules |
| `templates/transit-gateway-vars.nix.j2` | The attachments and route tables, from the transit network's file |
| `tasks/prepare.yml` | Makes sure the VLAN-aware transit bridge exists |
| `tasks/configure.yml` | Installs the configuration, switches, and checks the addresses, rules, tables and anti-spoofing rules |
| `tasks/verify.yml` | Says what the gateway connects |
| `tasks/ports.yml` | Ports the [network check](../network_verify/README.md) expects it to listen on: none besides SSH |
