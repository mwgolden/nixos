# Network checks

Checks a deployed network end to end. It runs at the end of `deploy-network.yaml`, once every host is deployed, and on its own with:

```bash
source proxmox/.env
ansible-playbook playbooks/verify-network.yaml -e network=lab
```

Nothing is changed. Every check runs, then one report lists each host as `ok` or with its problems. The run fails if there are any. The VMs stay as deployed, so fix the problem and run `verify-network.yaml` again.

## What is checked

On each VM, over SSH (through the router on an isolated network):

| Check | Passes when |
|---|---|
| SSH | The VM answers at its address from the network file |
| Address | `ens18` has the host's address and prefix |
| Gateway | The default route goes through the network's gateway on `ens18` |
| Network DNS | On an isolated network, every host's and proxy route's name resolves to the right address |
| Public DNS and internet | `cache.nixos.org` resolves and answers on TCP 443 |
| Isolation | On an isolated network, the VM can't reach the home gateway, the Proxmox web interface or any other network's gateway. A dropped connection (timeout) passes; an answer or a refusal means the packet got through. |
| DMZ | On a network with a DMZ: from the DMZ, SSH on each LAN host is dropped (unless a DMZ rule allows it), and each DMZ rule's port answers or refuses. From the LAN, SSH on each DMZ host answers. |
| Transit gateway | On a network attached to one ([networks/README.md](../../networks/README.md#transit-networks)): each TCP `reach:` entry across it answers or refuses; SSH on each host those entries name, and their ports that only other hosts' entries allow, are dropped, so the rules are shown to be per host. On the gateway, its `ip rule`s and each route table match the files. On every isolated network's router, the `transit:` and `transit in:` forward rules and the routes out of `ens21` match the files, including none left from an old attachment; each difference names the host to redeploy. |
| Listening services | Nothing listens on a non-loopback TCP port except 22 and the host type's own ports, from `roles/<type>/tasks/ports.yml` |
| Proxy routes | On a proxy, each route answers over HTTPS. A 502 or 504 means its backend isn't answering. |
| Host name | The running host name (`uname -n`) is the host's. A different one, such as the template's `nixos` on a VM last switched before deploys set it, is only a warning: redeploying or rebooting the VM fixes it. |
| TLS certificate | On a network with `security.pki` from an OpenBao, the VM has a certificate for its names that hasn't expired. One that expires within 30 days, or comes from an older intermediate, is only a warning, with the command that renews it. |

From this machine:

| Check | Passes when |
|---|---|
| Proxmox | Each VM exists, is running, and has `net0` (and a router's `net1`, `net2` with a DMZ, and `net3` when attached to a transit gateway) on the right bridge; a router's `net3` has its attachment's VLAN tag, and a transit gateway's `net1` carries every attachment's VLAN. A card the VM no longer needs, such as `net3` after its network is detached, is reported. |
| Router ports | On an isolated network, the router's WAN address doesn't answer on any port that the network's hosts listen on but that no `expose:` entry or external route forwards |
| Limited port forwards | On an isolated network, each TCP forward limited with `from:` answers if this machine is one of its sources, and times out if it isn't. A limited forward that answers or refuses a machine it doesn't list is a problem. Only this machine's view is checked: testing from a source that isn't listed needs another machine. |
| Routes from home | When a network has external routes: external ones answer through the router's 443, and internal ones refuse |

UDP isn't checked.

## Settings

In [defaults/main.yml](defaults/main.yml), which you can override with `-e`:

| Setting | Default | Meaning |
|---|---|---|
| `network_verify_internet_host` | `cache.nixos.org` | The public name every VM must resolve and reach |
| `network_verify_internet_port` | `443` | Its TCP port |
| `network_verify_timeout` | `4` | Seconds per connection attempt. Blocked attempts take this long. |

## Files

- [tasks/main.yml](tasks/main.yml): the checks on one VM. They're noted in `verify_problems`, and nothing stops on the first failure.
- [tasks/summary.yml](tasks/summary.yml): the checks from this machine, and the report.
- [files/probe.py](files/probe.py): TCP and HTTPS probes using only Python's standard library, run on the VMs and here.
- The filters `unexpected_listeners`, `blocked_targets`, `reachable_targets`, `network_verify_proxmox`, `unforwarded_ports` and `nixlab_ssh_args` in [plugins/filter/network_config.py](../../plugins/filter/network_config.py), tested in `tests/test_verify.py` and `tests/test_dmz.py`.

A new host type needs a `tasks/ports.yml` that sets `verify_expected_ports`.
