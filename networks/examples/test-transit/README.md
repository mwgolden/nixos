# Two test networks and a transit gateway

A throwaway pair of isolated networks, `test` and `test2`, attached to the transit gateway `test-tgw`, for trying out what crosses networks: a `reach:` through the gateway, a proxy route reached from another network, a service used from elsewhere ([docs/plans/NEW-ROLES-DEVELOPMENT.md](../../../docs/plans/NEW-ROLES-DEVELOPMENT.md), F6). Like the other examples, nothing reads these files where they are.

- `test`: a router (VM 901, WAN 192.168.1.90), a proxy (903) and a web server (902) served as `web.test.home.arpa`.
- `test2`: a router (911, WAN 192.168.1.91) and a web server (912) with a `reach:` to `test`'s proxy on 443.
- `test-tgw`: the gateway (920, 192.168.1.92 on home), one route table routing each network to the other.

Add the hosts a test needs to `test.yaml` or `test2.yaml` first, using VM IDs from 904 and 913 up. Never use agent-developer or VMs 301 to 310.

## Using them

1. Check `wan_ip` and the gateway's `ip` are free on the home LAN: validation only checks them against the other network files.
2. Copy all three to the network folder: `cp networks/examples/test-transit/*.yaml networks/`.
3. Deploy the gateway first, with both routers (an attached router's deploy stops until the gateway's bridge exists), then the networks:

   ```bash
   source proxmox/.env
   ansible-playbook playbooks/deploy-network.yaml -e network=test-tgw -e transit_routers=true -e nixlab_lock_also=test,test2
   ansible-playbook playbooks/deploy-network.yaml -e network=test
   ansible-playbook playbooks/deploy-network.yaml -e network=test2
   ```

## Afterwards

Destroy the networks first, then the gateway: its bridge can't go while the routers still have cards on it, and with networks still attached in its file it needs `-e force=true`. Then delete the three files:

```bash
ansible-playbook playbooks/destroy-network.yaml -e network=test -e remove_bridge=true
ansible-playbook playbooks/destroy-network.yaml -e network=test2 -e remove_bridge=true
ansible-playbook playbooks/destroy-network.yaml -e network=test-tgw -e remove_bridge=true -e force=true
rm networks/test.yaml networks/test2.yaml networks/test-tgw.yaml
```
