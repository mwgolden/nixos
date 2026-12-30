# Host identity and moving hosts

A host's name only has to be unique within its network: `lab` and `home` can both have a `ws`. This page covers how deploys tell those hosts apart, how to move a host to another network, and what happens when the network you move to already has a host with the same name.

## How a host is identified

| What | Unique across | Used for |
|---|---|---|
| `vm_id` | every network | The Proxmox VM. Every Proxmox lookup, and every move, goes through it. |
| Host ID, `<network>.<host>` (such as `lab.ws`) | every network | The Ansible inventory name, and `nixlab.hosts` keys. |
| `name` | its own network | The Proxmox VM name, `networking.hostName`, DNS, secrets files. |

`deploy-host.yaml -e network=lab -e host=ws` picks the `ws` entry in `networks/lab.yaml` and works on that entry's `vm_id`. It never looks at another network's `ws`.

## Same name, different VMs

If two network files each have a `ws` with a **different** `vm_id`, they are two separate hosts:

```yaml
# networks/home.yaml
- name: ws
  vm_id: 119
  ip: 192.168.1.8

# networks/lab.yaml
- name: ws
  vm_id: 120
  ip: 10.1.0.10
```

Deploying `-e network=lab -e host=ws` creates VM 120, or updates it in place if it already exists. VM 119 is not touched. This is not a move.

## Moving a host

A move is defined by `vm_id`, not by name. The VM and its disks stay the same: its network card moves to the other bridge and the VM to its new address. Nothing on the network it leaves is deleted, so moving it back undoes the move.

A move has two steps. **The files say where the host should be, and a run makes Proxmox match** ([plans/completed/MOVE-HOST.md](plans/completed/MOVE-HOST.md)).

1. **Change the files.** In the web UI, open the host's panel and choose **Move to network…**: pick the network, the zone and an address (a free one is suggested), and look over what is kept, changed and dropped, then **Review and save…**. From a terminal, `scripts/move-host` makes the same change:

   ```bash
   scripts/move-host home.ws lab --dry-run        # what it would change, and the diffs
   scripts/move-host home.ws lab --ip 10.1.0.40   # write the files
   ```

   Either way, the entry goes to the other file with the same `vm_id`, comments included. The entries that name the host are rewritten for where it now is: `reach:` (upstream and across a transit gateway), `uses:`, `uses_ignore:` and service references such as a jupyter kernel's `connections:`. Each change is listed with its reason. The host's application settings file and its diagram position move with it. If the move leaves one of its uses unopened, the `reach:` (or `expose:`) that opens it is offered. Logins that move between the secret store and `hand:` keys ([HOST-SECRETS-SHARING.md](plans/completed/HOST-SECRETS-SHARING.md)) are listed, and so are relationships validation only detects, to check by hand. The result is checked with every network file before anything is written.
2. **Move the VM.** In the UI, **Move now** (where deploys use releases, it makes and selects one first). From a terminal, after committing the files:

   ```bash
   ansible-playbook playbooks/move-host.yaml -e from=home -e network=lab -e host=ws -e nixlab_lock_also=home
   ```

   The run holds both networks' locks. It stops unless VM 119 exists with the host's name and is tagged for `home` (a VM tagged for `lab` already means the move happened, and the run carries on as a redeploy). It checks the target's router answers, then copies the host's secrets (`<host>`, and `<host>-users` for types with declared entries) to `secrets/lab/`, which the deploy imports. It stops if `lab` already holds other values under that name (see [Secrets](#secrets-are-found-by-name)). Then it deploys the host as `deploy-host` does and redraws both diagrams. Last, it lists what to redeploy: both routers, proxies whose routes changed, and the hosts that use the moved host. `-e follow_ups=true` redeploys them in the same run, and the UI offers each as a button.

Between the two steps the host shows as **move pending** on its new network, and its old network says that its VM is still there. Ownership calls it `moved`, so nothing prunes it, and `destroy-network` leaves it alone. Don't deploy the old network's router first: that drops the host's DNS record and rules while it still runs there.

Moves are refused for a router, an `openbao` host, a `proxy`, a transit gateway, a `core: true` host, a node of a cluster (k3s, Spark, RabbitMQ, Kafka: a cluster never spans networks), and a gitea with runners registered with it.

Running `deploy-host` on the new network still works: it says the VM is tagged for another network, names `move-host.yaml`, and goes on. That way also takes the steps by hand:

1. Remove the `ws` entry from `networks/home.yaml`.
2. Add it to `networks/lab.yaml` with the **same** `vm_id: 119` and an address in `lab`.
3. Copy its secrets file, if it has one, from `secrets/home/` to `secrets/lab/` (see [Secrets](#secrets-are-found-by-name)).
4. Run `ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=ws`.

The deploy finds VM 119 where it was last deployed, from the address recorded in its Proxmox notes. It then moves the VM's network card to the new bridge and the VM to its new address, and updates the VM's `net-<network>` tag. The diagrams of both networks are rewritten. If the new network gets TLS certificates from an OpenBao (`security.pki`), the deploy gets the host a new one for its new names; the old one is for names that no longer exist.

The host can be renamed in the same move only if you also rename the VM in Proxmox first. Deploys never rename VMs (see case 2 below).

## Moving onto a name that is already taken

Say `lab` already has `ws` (VM 120), and you want to move `home.ws` (VM 119) there.

| You put in `lab.yaml` | Result |
|---|---|
| **1.** Both entries, both called `ws` | Rejected by validation: a name can appear only once in a network file. Nothing runs. |
| **2.** VM 119 under a new name, such as `ws2` | Rejected before any change: "VM 119 exists but is named 'ws'". Rename the VM in Proxmox first (`qm set 119 --name ws2`). |
| **3.** VM 119 as `ws`, replacing VM 120's entry | Rejected while VM 120 exists: "a VM with this name already exists as VM 120". VM 120 is named `ws` and tagged `net-lab`, so deploying would leave two `ws` VMs on `lab`. Delete VM 120 first: prune it, or run `destroy-host.yaml` before you edit the file. |

The check in case 3 only counts VMs tagged for the target network, or with no network tag at all. A `ws` VM tagged for another network is fine. That is what lets `home.ws` and `lab.ws` exist together.

If the checks above were somehow bypassed, two more checks stop a deploy before it changes the wrong VM:

- The VM is found by `vm_id`, at addresses taken from that VM's own Proxmox notes, never by name or DNS.
- After connecting, the deploy compares the VM's MAC address with the MAC in that `vm_id`'s Proxmox config ([identity.yml](../roles/nixos_base/tasks/identity.yml)). If they differ, it stops without changing anything.

## Secrets are found by name

Secrets are read from `secrets/<network>/<host>.env`, or from `<network>/<host>` in the network's [OpenBao host](../secrets/README.md#networks-with-an-openbao-host) if it has one, keyed by network and name, not by `vm_id`. There is no check for this.

In case 3, the moved VM 119 would read `secrets/lab/ws.env` (or `lab/ws` in lab's OpenBao), which was written for VM 120, not the secrets it used on `home`. For roles that create an admin user or set a password from the secrets, such as gitea, the moved host ends up with the old host's login. Its data is not lost, but the credentials change.

When you move a host, check that `secrets/<new network>/<host>.env` holds the values you want the moved VM to have. If the old network kept them in OpenBao, copy them across first:

```bash
# with BAO_ADDR and BAO_TOKEN for the old network's OpenBao
bao kv get -format=json -field=data home/ws > ws.json
# then, for the new network's OpenBao
bao kv put lab/ws @ws.json
```

Or keep the `.env` file: the first deploy on the new network imports it into that network's OpenBao. Renaming a network is the same: its secrets stay under the old name until copied, or imported again from the files.
