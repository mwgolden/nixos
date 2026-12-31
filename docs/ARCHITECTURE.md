# Architecture: Proxmox Lab Infrastructure

## 1. Purpose

This project provides a declarative, Ansible-driven system for creating and managing virtual machines and logical networks on Proxmox.

All virtual machines are NixOS machines cloned from a Proxmox VM template. Ansible manages VM provisioning, guest configuration, service installation, and removal.

The system supports multiple network configurations with different networking and security requirements. Examples include:

- **Isolated networks:** Hosts connect to a dedicated Proxmox bridge and use a firewall VM as their gateway for routing and internet access.
- **Home-network deployments:** Hosts connect to the home network without being placed behind an isolated-network firewall.
- **Optional services:** Networks can select services such as a reverse proxy, VPN server, DNS server, Gitea, Garage (S3-compatible object storage), PostgreSQL, and LDAP.
- **Optional security authorities:** Each network declares who signs its administrators' SSH certificates, where its secrets are kept and who issues its TLS certificates. OpenBao can fill these roles, but no network has to use it (see [§12](#12-identity-secrets-and-certificate-authorities)).

The system should make it possible to create a network by defining its desired hosts and services in configuration rather than manually provisioning each VM and configuring its dependencies.

Deploys normally run from a **UI machine** on the home LAN, a VM outside every network file that holds the secrets and the network files and serves a web UI, with `home.openbao` and an optional `home.gitea` as the home core (decision 19 in [§11](#11-architectural-decisions)). They can also run from a workstation's terminal.

## 2. Architectural principles

1. **Declarative configuration:** Configuration describes the desired state of a network and its hosts.
2. **Separation of responsibilities:** Host lifecycle management, network orchestration, and network infrastructure have distinct responsibilities.
3. **Reusable NixOs configurations:** Each host type has its own nix configurations for configuring the VM.
4. **Reusable host playbooks:** Each host type has its own playbooks for creating and removing the VM and configuring its software.
5. **Network-level orchestration:** A network playbook coordinates host lifecycle playbooks and manages network-specific resources.
6. **Consistent VM provisioning:** All VMs are cloned from the designated Proxmox NixOS template.
7. **Explicit networking:** Network membership, IP addresses, bridges, gateways, and access policies are defined rather than inferred from manual configuration.
8. **Optional services:** Services are deployed only when selected by the relevant configuration.
9. **Idempotency:** Repeated deployment should converge on the declared state without unnecessarily recreating existing resources.
10. **Controlled destruction:** Removing a host from configuration can result in resource deletion. Destructive actions must be explicit, documented, and appropriately guarded.
11. **Security by default:** Services and network access are restricted to their intended scope. Enabling a service must not implicitly expose it to the internet.
12. **Configurable security authority:** The network configuration declares which authority handles administrative identity, secrets, and certificates. Ansible deploys what it declares. A network that declares nothing keeps its current behaviour.
13. **Trust is not connectivity:** Trusting a certificate authority never opens a network path. Router and firewall rules alone decide what can reach what.

## 3. Conceptual model

The project has five primary concepts.

### 3.1 Network

A network is a logical deployment unit defined by a configuration file.

It specifies:

- Network identity and addressing.
- Proxmox networking resources.
- Network topology and isolation requirements.
- The hosts that belong to the network.
- Optional network-level services.
- Network-specific access and exposure policies.

A network configuration may represent an isolated network, a home-network deployment, or a transit network that connects isolated networks ([§4.3](#43-transit-network)).

### 3.2 Host

A host represents a NixOS VM managed by the project.

A host definition specifies its identity, VM resources, network attachment, IP configuration, and desired software.

Host lifecycle playbooks are responsible for creating and removing individual hosts. They must be usable independently of the network orchestration playbook.

### 3.3 Service

A service represents software installed on a host or a network-level capability.

Examples include:

- Firewall and NAT.
- Internal DNS.
- Reverse proxy.
- VPN.
- Gitea.
- Garage (S3-compatible object storage).
- PostgreSQL.
- Static web server.
- LDAP.
- Other application and database services.

Services should be implemented through reusable Ansible roles or equivalent components. A service may require a dedicated VM, or it may be installed on an existing host when appropriate.

The architecture should distinguish between a service's installation and its network exposure. Installing a web application does not automatically make it publicly accessible.

### 3.4 Network orchestration

The network playbook reads a network configuration and reconciles the declared resources with the desired state.

It determines which hosts need to be created, which existing hosts need updating, and which previously managed hosts have been removed from the configuration.

It delegates individual host creation and removal to their respective lifecycle playbooks rather than duplicating host provisioning logic.

### 3.5 Security authority

A security authority is a service that other hosts trust for one of three things: administrative identity (an SSH certificate authority), secrets, or TLS certificates.

An authority is provided by a host, usually of type `openbao`, and declared in that host's settings. A network uses authorities by naming them in its own configuration. An authority may serve its own network, or, for administrative identity only, networks that trust the home network. See [§12](#12-identity-secrets-and-certificate-authorities).

## 4. Network types and topology

### 4.1 Isolated network

An isolated network uses a dedicated Proxmox bridge that is not directly connected to the physical home LAN.

The network contains a firewall VM that provides the gateway for the network. The firewall is responsible for routing, NAT, and traffic filtering according to the network's policy.

Conceptually:

```text
Home LAN / Internet
        |
   Home router
        |
   Proxmox host
        |
   Isolated Proxmox bridge
        |
   +----+-------------------+
   |                        |
Firewall VM             Lab VMs
   |                    - Gitea
   |                    - Garage
   |                    - LDAP
   |                    - Other services
   |
Routing, NAT,
and firewall rules
```

The firewall VM must be attached to the isolated bridge and to the appropriate upstream network. Its upstream connectivity must be configured without unintentionally bridging the isolated network to the home LAN.

Hosts on the isolated network receive addresses from its configured subnet and use the firewall VM as their default gateway.

Outbound internet access and inbound access are separate policy decisions. Internet access from lab hosts must not imply that unsolicited internet traffic can reach them.

Access to the network for administration may be provided through a VPN or another explicitly configured administrative path.

An isolated network may also have a DMZ: a second bridge behind the same firewall VM, for hosts that are published outside the network. DMZ hosts can reach the internet. They can reach the LAN only on specific host and port pairs that are derived from the configuration. The LAN can reach the DMZ.

```text
                    +-- LAN bridge --- Gitea, PostgreSQL, LDAP, ...
Firewall VM --------+
                    +-- DMZ bridge --- Reverse proxy, other published hosts
```

### 4.2 Home-network deployment

A home-network deployment places VMs directly on the home network using an appropriate Proxmox bridge.

These hosts do not require the project's isolated-network firewall VM.

Conceptually:

```text
Home router
     |
Proxmox host
     |
Home-network Proxmox bridge
     |
+----+--------------------+
|                         |
NixOS VM              NixOS VM
Service A              Service B
```

The network configuration must identify this topology explicitly. The network orchestrator must not create an isolated firewall or dedicated isolated bridge for this network type unless separately requested.

Existing home-network routing, DHCP, DNS, and access policies remain external dependencies unless the configuration explicitly assigns those responsibilities to this project.

### 4.3 Transit network

A transit network connects isolated networks, as AWS Transit Gateway does (decision 23, [plans/TRANSIT-GATEWAY.md](plans/completed/TRANSIT-GATEWAY.md)). Its only host is a gateway VM. Each attached network's router gets a card on the transit network's VLAN-aware bridge, in a VLAN of its own, so attached networks can't see each other at layer 2 and reach each other only through the gateway.

```text
                 Home LAN (management only)
                          |
                  Transit gateway VM ---- route tables
                   |      |      |
               vlan 101  102    103      (one VLAN-aware bridge)
                   |      |      |
             lab router  ...  shared router
                   |                |
              lab hosts        shared hosts
```

Each attachment is associated with one route table, which decides where traffic from that network may go. Tables hold the subnets attachments propagate into them and static routes, including blackholes. Anything a table doesn't hold is unreachable. A route only makes a path possible: each router still drops everything across the gateway except the per-host, per-port `reach:` entries that name hosts on other attached networks, and validation accepts those only when the tables route both ways. Nothing is NATed. Home networks don't attach: their hosts use the home router, which this project doesn't manage.

### 4.4 Network-type abstraction

Network-specific infrastructure should be implemented through reusable roles or components selected by the network configuration.

The orchestration layer should not contain duplicated host-provisioning logic for each network type.

A new network type should be possible without redesigning the lifecycle of every host.

## 5. Configuration model

Each network is defined by a separate configuration file.

A configuration describes the desired network and its member hosts. The exact schema should be finalized after inspecting the existing repository and its current provisioning implementation.

An illustrative configuration follows:

```yaml
network:
  name: dev-lab
  type: isolated

  addressing:
    cidr: 10.20.0.0/24
    gateway: 10.20.0.1

  proxmox:
    bridge: vmbr-lab

  firewall:
    enabled: true
    internet_access: true

  services:
    reverse_proxy:
      enabled: true

    dns:
      enabled: true

  hosts:
    - name: caddy
      type: reverse-proxy
      ip_address: 10.20.0.10
      template: nixos-server
      cpu: 2
      memory_mb: 2048
      disk_gb: 20

    - name: gitea
      type: gitea
      ip_address: 10.20.0.20
      template: nixos-server
      cpu: 2
      memory_mb: 4096
      disk_gb: 40
      proxy:
        - hostname: git.lab.example.com
          backend_port: 3000
```

This example is illustrative, not a finalized schema. The existing repository and implementation constraints should inform the final field names and structure.

### 5.1 Host identity and addressing

Each managed host must have a stable identity within the project.

The configuration must define or reference:

- Host name and unique identity.
- Proxmox VM identifier or an allocation strategy.
- VM template.
- CPU, memory, and storage requirements.
- Network attachment.
- IP address or an explicitly selected address-allocation mechanism.
- Desired host type and services.

Hosts requiring predictable SSH, DNS, or reverse-proxy access must receive predictable IP addresses.

Static guest configuration and DHCP reservations are both possible implementation strategies. The selected strategy must be compatible with the NixOS template and must be applied consistently during provisioning.

The system must detect conflicting VM identifiers, IP addresses, and host identities before creating resources.

### 5.2 Network membership

The host list in a network configuration defines the desired membership of that network.

- Adding a host declares that it should be provisioned and attached to the network.
- Removing a host declares that it should no longer belong to the desired network state.
- Updating a host definition declares the desired configuration change for that host.

The implementation must distinguish between removing a host from a network and deleting the underlying VM. For the initial implementation, configuration-driven deletion may be supported, but destructive behavior must be documented and guarded.

The system must not delete unrelated Proxmox VMs or resources that it does not own.

### 5.3 Service selection

Service selection determines which capabilities are deployed and configured.

A selected service may cause the orchestrator to create a dedicated host, configure an existing host, or enable a network-level resource.

Dependencies must be explicit. For example, a reverse-proxy route requires a valid backend host, a reachable backend address, and a configured backend port.

Enabling a service must not implicitly enable unrelated services or broaden network access.

### 5.4 Security configuration

A network may declare an optional `security:` block: a `strategy` preset, and the `administrative_identity`, `secrets` and `pki` settings that the preset fills in and that may each be overridden. A network without the block uses the `current` strategy, which is how the project behaves today. The model is in [§12.5](#125-configuration).

## 6. Ansible responsibilities

### 6.1 Host lifecycle playbooks

Each host type is an Ansible role that holds its NixOS configuration and its service setup. Generic create and remove playbooks run the shared VM roles and then the host's type role, so each host type can still be created and removed on its own. (Ansible can't import a playbook by a variable name, so a network playbook can't loop over one playbook per host type. Roles can be included by name, which is what makes network orchestration possible.)

The host creation workflow is responsible for:

1. Validating host-specific configuration.
2. Cloning the VM from the Proxmox NixOS template when necessary.
3. Configuring VM resources and network interfaces.
4. Applying the host's network and IP configuration.
5. Establishing administrative access, including SSH.
6. Configuring the requested software and service roles.
7. Verifying that the host is operational.

The host removal workflow is responsible for removing the VM and associated resources owned by that host, subject to the project's deletion safeguards.

Host lifecycle playbooks must remain independently usable. The network orchestrator invokes them instead of reimplementing their functionality.

### 6.2 Network infrastructure roles

Network infrastructure roles manage resources shared by the network rather than by individual application hosts.

Examples include:

- Proxmox bridge configuration, where this project is responsible for managing it.
- Firewall VM lifecycle and configuration.
- Routing, NAT, and firewall rules.
- Network-level DNS.
- Network-level VPN configuration.

These roles must clearly identify which resources they own and how they interact with resources managed outside the project.

### 6.3 Network orchestration playbook

A network-level playbook is responsible for the lifecycle of an entire network.

Its responsibilities include:

1. Loading and validating the selected network configuration.
2. Determining the network type and required infrastructure.
3. Creating or configuring network resources.
4. Invoking host creation or update playbooks for declared hosts.
5. Configuring network-level services and host dependencies.
6. Configuring DNS records and reverse-proxy routes where requested.
7. Removing resources that are no longer part of the desired configuration, according to the configured lifecycle policy.
8. Validating the resulting deployment.

The network playbook coordinates these operations. It should not duplicate the implementation details of individual host or service roles.

### 6.4 Repository organization

The target layout, reached in stages (see [PLAN.md](plans/completed/PLAN.md)):

```text
.
├── ansible.cfg
├── bootstrap.sh                 # builds the NixOS template
├── install-home-core.sh, install/  # a fresh install of the home core
├── networks/                    # or NIXLAB_NETWORKS_DIR: a repository of its own
│   ├── home.yaml                # VMs directly on the home LAN
│   ├── lab.yaml                 # an isolated network behind a router VM
│   └── public/<network>/        # CA certificates and keys, committed by OpenBao deploys
├── secrets/<network>/<host>.env # gitignored credentials
├── scripts/ssh-cert             # SSH certificates from an OpenBao SSH user CA
├── scripts/publish-public       # commits public outputs to the network repository
├── playbooks/
│   ├── validate-network.yaml
│   ├── verify-network.yaml
│   ├── deploy-network.yaml
│   ├── destroy-network.yaml
│   ├── deploy-host.yaml
│   ├── destroy-host.yaml
│   ├── remove-data-disk.yaml    # removes the data disks a host's file marks remove: true
│   ├── ui-host.yaml             # makes and updates the UI machine, from a workstation
│   └── openbao-backup.yaml, openbao-check.yaml, openbao-restore.yaml
├── ui/                          # the web UI: server/ (Python) and web/ (React)
├── ui-host/                     # the UI machine's settings and NixOS configuration
├── roles/
│   ├── proxmox_vm/              # clone, data disks (one slot each), NICs, start
│   ├── proxmox_vm_remove/       # guarded VM deletion
│   ├── nixos_base/              # common.nix, network.nix, data-disk.nix (formats and mounts data disks), swap.nix, placement, switch
│   ├── dotenv/                  # reads secrets files
│   ├── host_secrets/            # a host's secrets: its file, or the network's OpenBao;
│   │                            # made from roles/<type>/secrets.yaml when missing
│   ├── isolated_bridge/
│   ├── network_verify/          # checks at the end of deploy-network
│   ├── router/                  # firewall, NAT, DNS, WireGuard VPN
│   ├── webserver/
│   ├── postgres/
│   ├── gitea/
│   ├── garage/
│   ├── proxy/                   # Caddy reverse proxy (type: proxy)
│   ├── ldap/                    # lldap (type: ldap)
│   ├── nats/                    # NATS with JetStream (type: nats)
│   ├── openbao/                 # OpenBao secrets manager (type: openbao)
│   ├── monitoring/              # Prometheus and Grafana (type: monitoring)
│   ├── workstation/             # SSH machine with a non-root user
│   ├── k3s_server/, k3s_agent/  # a k3s Kubernetes cluster (types: k3s_server, k3s_agent)
│   ├── k3s_common/              # the Nix both k3s types render (a family role, no type)
│   ├── jupyter/                 # JupyterHub and JupyterLab (type: jupyter)
│   ├── spark_master/, spark_worker/, spark_driver/  # a Spark cluster for PySpark; a driver's executors may run on k3s
│   ├── spark_common/            # the Nix the Spark types render (a family role, no type)
│   ├── rabbitmq/                # RabbitMQ message broker
│   ├── kafka/                   # Apache Kafka, KRaft
│   └── transit_gateway/         # routes between attached isolated networks (type: transit_gateway)
├── modules/                     # NixOS modules shared by every VM, pyspark-client.nix (PySpark's Connect client at a cluster's version) and spark-s3a.nix (Hadoop's S3A jars)
└── proxmox/                     # template bootstrap
```

Each type role keeps its NixOS files in `files/` and `templates/`.

## 7. Reverse proxy and service access

The reverse proxy is an optional service that routes HTTP/HTTPS requests to configured backend hosts.

Its configuration should be derived from the desired service definitions rather than maintained independently in several places.

For each route, the configuration identifies:

- Hostname.
- Backend host or address.
- Backend port.
- Relevant TLS configuration.
- Whether the route is internal-only or intended for external publication.

The reverse proxy may run on a dedicated NixOS VM or another explicitly selected host.

For an internal-only network, internal DNS can resolve service hostnames to the proxy's address. Access to the proxy and its backends is governed by network policy.

External publication requires explicit router port forwarding, firewall permissions, DNS, and appropriate TLS configuration. It must not be enabled by default.

Non-HTTP protocols, including direct database connections and SSH, are not automatically routed through an HTTP reverse proxy.

## 8. Security requirements

The following requirements apply regardless of network type:

- Administrative access must be restricted to intended sources.
- SSH must not be exposed to the public internet by default.
- Proxmox management access must remain restricted.
- Database services must not be publicly exposed by default.
- Isolated networks must not be bridged directly to the home LAN.
- Firewall rules must be derived from explicit requirements rather than broad implicit permissions.
- Public-facing services must not receive unrestricted access to other lab hosts.
- Isolated networks reach each other only through a transit gateway, only where its route tables route both ways, and only on the host and port pairs that `reach:` entries name ([§4.3](#43-transit-network)). A route table never opens a port by itself.
- Credentials and private keys must not be embedded in network configuration files.
- Destructive operations must be identifiable and guarded.
- The system must distinguish resources managed by this project from pre-existing resources.
- No application receives infrastructure administration credentials.
- No network receives another network's secrets, and no isolated network has unrestricted access to the home network's security authority.
- Destroying infrastructure never destroys secrets, backups or recovery material. Deleting those is a separate, explicit operation.

The requirements specific to identity, secrets and certificate authorities are in [§12.8](#128-security-requirements).

## 9. Lifecycle and reconciliation

The system should support both initial deployment and subsequent changes.

A deployment operation reconciles the environment with the selected network configuration.

Expected behavior includes:

- Creating missing resources.
- Updating managed resources when configuration changes.
- Leaving unchanged resources intact.
- Adding newly declared hosts.
- Applying host configuration changes through the appropriate host playbooks.
- Identifying hosts removed from the desired configuration.
- Removing obsolete resources only according to an explicit deletion policy.

The system must account for dependencies during both creation and deletion. For example, network infrastructure must not be removed while managed hosts still depend on it.

A failed deployment must not silently leave the network in an unsafe state. Where full rollback is impractical, failures should be reported clearly and subsequent runs should be able to reconcile the partially deployed environment.

## 10. Validation and testing

Before making changes, the system should validate configuration syntax, required values, uniqueness constraints, address ranges, and declared service dependencies.

Deployment validation should verify, where applicable:

- Expected VMs exist in Proxmox.
- VM network interfaces are attached to the intended bridge.
- Guest IP addresses and routes are configured correctly.
- SSH is reachable from an authorized administration path.
- The isolated network uses the intended gateway.
- Outbound connectivity matches the configured policy.
- Unintended inbound access is blocked.
- DNS records resolve to the expected destinations.
- Reverse-proxy routes reach their intended backends.
- Optional services are present only when selected.
- Hosts trust exactly the SSH certificate authority their network declares, and none on a network that declares none.
- Isolated hosts can't reach another network's security authority.

Configuration validation also rejects security settings that reference missing authorities, keep a network's secrets in another network, make one isolated network depend on another, or combine strategies that contradict each other (see [§12.5](#125-configuration)).

Testing should include both isolated and home-network deployments, as well as adding, updating, and removing a host.

## 11. Architectural decisions

These decisions were approved on 2026-10-28. The implementation steps are in [PLAN.md](plans/completed/PLAN.md).

1. **Network configuration schema:** One file per network, `networks/<name>.yaml`, with a `network:` block and a `hosts:` list. Each host type's defaults are in its role's `defaults/main.yml`.
2. **Network identity:** Each network file spells out its bridge, CIDR, gateway and router. The router VM is a host in the list with `type: router`. Validation rejects two networks that share a bridge or a subnet.
3. **IP allocation:** Static addresses, written to the guest's `network.nix`. (Changed 2026-12-18, see [plans/TEMPLATE-IP.md](plans/TEMPLATE-IP.md).) A new clone boots on its own address: before its first start the deploy puts its card on its own bridge and sets its address in Proxmox's cloud-init settings, and the template reads them from the cloud-init drive. The template has no address of its own. `template_ip` is only the template build's, and stays reserved.
4. **Firewall implementation:** The existing NixOS router (nftables, NAT, dnsmasq), with its settings taken from the network file.
5. **Host lifecycle interface:** Every declared host is added to the Ansible inventory. A play over the network's hosts calls the Proxmox API from the workstation and includes the role named by the host's type. Roles receive a normalized `host` dict and `network` dict. Deploying one host is the same play limited to that host. (Changed 2026-12-19, see [plans/PARALLEL-DEPLOY.md](plans/completed/PARALLEL-DEPLOY.md).) The play runs in batches (`serial` from `network_config_deploy_batches`): levels of hosts that don't depend on each other, cut to at most `deploy_parallel` hosts (3 by default). A failed host lets the rest of its batch finish, then the run stops.
6. **Deletion policy:** Removing a host from a network file never deletes it. A deploy reports VMs that the project owns but the file no longer lists. Deleting them needs `-e prune=true` and typing the network name. `destroy-network.yaml` deletes in reverse order: hosts, then the router, then (optionally) the bridge.
7. **Shared services:** Internal DNS runs on the router's dnsmasq. The reverse proxy is its own host type.
8. **Service dependencies:** Bridge, router, then the openbao host if there is one, then each host after the hosts it depends on (decision 22); hosts with no dependency between them deploy together (decision 5), so list order only applies with `deploy_parallel=1`. Validation checks that every reverse-proxy backend and port forward points at a declared host. Explicit `depends_on` is added only if it becomes necessary.
9. **Internal DNS and TLS:** dnsmasq `address=` records built from the host list. Internal HTTP is plain at first. TLS comes with the reverse proxy, using Caddy's internal CA, or a root in OpenBao for networks that choose one (decision 18).
10. **State tracking:** Managed VMs carry Proxmox tags: `nixlab`, `net-<name>` and `type-<type>`. VMs that existed before tagging are adopted once, only when both their ID and name match the configuration. Every deploy also records the VM's current address in Proxmox. That's how a VM is found after its entry moves to another network file, since the files only hold where it should be. Before changing a VM, the playbook checks that the guest's `ens18` MAC matches `net0` in Proxmox. Clones start with the template's SSH host key, so without this check a reused address could lead to reconfiguring the wrong VM. (Since phase 2b of [plans/completed/NETWORK-SECURITY.md](plans/completed/NETWORK-SECURITY.md), each VM's first deploy gives it its own host key; the check stays, since it runs before that.) A new clone boots on its declared address, so the check also stops a deploy when another machine already has that address. Reading addresses through the QEMU guest agent was considered and set aside ([plans/TEMPLATE-IP.md](plans/TEMPLATE-IP.md), section 3).
11. **Proxmox resource ownership:** The project creates and manages isolated bridges. It uses the home bridge (`vmbr0`) as it is. Nothing without the project's tags is ever deleted.
12. **Secrets management:** Per-host files at `secrets/<network>/<host>.env`, kept out of git. (Extended 2026-11-16, see [plans/completed/OPENBAO-SECRETS.md](plans/completed/OPENBAO-SECRETS.md).) A network with an `openbao` host keeps its hosts' secrets there, at `<network>/<host>` in a KV mount named after the network: the files are imported on the next deploy, OpenBao is then the truth, and a file that differs stops the deploy unless `-e secrets_push=true`. The deploys use a `deploy-<network>` token limited to the network's secrets, made by the openbao host (the root token from `<openbao>-init.json` only until it exists), through the router on an isolated network. Each host also gets a read-only token for its own secrets. Networks without an openbao host keep using the files.
13. **DMZ:** (approved 2026-10-30, see [plans/completed/DMZ.md](plans/completed/DMZ.md)) An optional `dmz:` block in an isolated network's file adds a second bridge behind the same router. Hosts join it with `zone: dmz`. DMZ → LAN access is derived from proxy routes (a DMZ proxy to its LAN backends) plus explicit `reach:` entries. Validation warns, but doesn't stop, when a published host stays on the LAN of a network with a DMZ. The DMZ has no DHCP unless asked for, and it shares the network's domain and DNS server.
14. **Host names per network:** (approved 2026-11-08, see [plans/completed/HOST-NAMES.md](plans/completed/HOST-NAMES.md)) A host name is unique only within its network file. Across networks a host is identified as `<network>.<host>`, which is also its Ansible inventory name. VM IDs, addresses, bridges, subnets and domains stay unique across all networks. Proxmox VM names stay the short host name, so they may repeat; VMs are told apart by VM ID and the `net-<network>` tag.
15. **Network diagrams:** (approved 2026-11-08, see [plans/completed/NETWORK-DIAGRAMS.md](plans/completed/NETWORK-DIAGRAMS.md)) Deploys and destroys write one Mermaid diagram per network, with tables of the same data, to `docs/network-diagrams/`, made from the network files and the VMs that exist in Proxmox. The playbooks never commit them, and git ignores them and the network files. They carry no secrets or keys.
16. **VM CPU type, cores and memory:** (approved 2026-11-13, see [plans/completed/CPU-TYPE.md](plans/completed/CPU-TYPE.md)) Every VM gets an explicit CPU type: `cpu_type` in the settings (`site/proxmox.yaml`, else `proxmox/defaults.yaml`; `x86-64-v2-AES`), or a host's `cpu:`. Only `x86-64-v2-AES`, `x86-64-v2` and `host` are allowed, since the node has no AVX2. Deploys set it on new and existing VMs, but restart a VM to apply it only with `-e proxmox_vm_restart=true`, with a clean shutdown and never a forced stop. Hosts may also set `cores` and `memory_mb`; unset, the VM keeps what it has. They are applied the same way, in one request and one restart.
17. **Identity, secrets and certificate authorities:** (decided 2026-11-21; see [plans/completed/NETWORK-SECURITY.md](plans/completed/NETWORK-SECURITY.md)) Each network may declare a `security:` block, described in [§12](#12-identity-secrets-and-certificate-authorities). A network without the block keeps decision 12's behaviour. A home OpenBao is the SSH user CA, and later the SSH host CA once each VM has its own host key, for networks that choose it. Administrators log in to it with `userpass`, and with TOTP as well where MFA is turned on (off by default). Port 8200 is open only to `admin_sources`. It doesn't hold home's own secrets. Each network keeps its own OpenBao for secrets, unsealed with its own Shamir keys. Each host gets a read-only token for its own secrets, also kept root-only on the VM. The extra strategies' tooling (phase 5) was deferred on 2026-11-21 as more than a lab needs. TLS was first left with each proxy's internal CA; decision 18 replaced that. Principals are `homelab-admin`, `<network>-admin` and `<network>-operator`. Ansible keeps its static SSH key. Access paths to isolated networks don't change.
18. **One TLS root for every network:** (decided 2026-11-21, see [plans/completed/INTERNAL-CA.md](plans/completed/INTERNAL-CA.md)) A network may set `security.pki: {provider: openbao, instance: home.openbao}`. The home OpenBao then holds an online root (its key never exported, name-constrained to `home.arpa`) and one intermediate per such network, limited to that network's domain. Each host's deploy gets it a one-year certificate, its key made on the VM and its request carried by the Ansible controller, so isolated networks still never connect to home; deploys renew it with 30 days left. The proxy serves it instead of Caddy's internal CA. Your machines trust one root. This replaces the deferred phase 4 of NETWORK-SECURITY.md (an offline root, intermediates in each network's OpenBao, ACME), and networks without `security.pki` keep the proxy's internal CA.
19. **Core services on home:** (decided 2026-12-12, done 2026-12-13; see [plans/HOME-CORE.md](plans/HOME-CORE.md) and [plans/HOME-CORE-ROADMAP.md](plans/HOME-CORE-ROADMAP.md)) Deploys run from a **UI machine**, not a workstation. It's a NixOS VM, `nixlab`, set up from a workstation by `playbooks/ui-host.yaml` with its own settings file, `ui-host/settings.yaml`. It isn't in any network file, so no network's deploy or destroy can reach it, and no run in the UI can target it. It runs the web UI as a native service, over HTTPS with a certificate from `home.openbao`'s `pki-nixlab/` intermediate, and holds the **bootstrap set**: `proxmox/.env` and its key files, and `secrets/`, which includes OpenBao's unseal keys and root token. Workstations become clients, logging in to the UI with accounts of its own: a password and TOTP, with the roles admin, operator and viewer.
    - **Network files are a git repository of their own** (`network_config_dir`, `NIXLAB_NETWORKS_DIR`), no longer gitignored files inside the code repository. Each save in the UI is one commit. The remote is optional and chosen in the UI: none, a private hosted repository, or gitea on home. The UI pulls only by fast-forward and never merges.
    - **Deploys use only a pinned release.** A release is an annotated tag named `<date>.<n>` with a code name, made only when every file validates, and checked out read-only as a worktree. Tags never move. Each run records the release and both commits.
    - **Public outputs**, the CA certificates, SSH CA keys and OpenBao's identity, are committed to `public/<network>/` in the network repository.
    - **Home's secrets live in `home.openbao`** (decision 12), as agent-developer's live in its own OpenBao. Deploys make the secrets a host is missing from its type's `roles/<type>/secrets.yaml`. Admins see and change them on the UI's Secrets page after a fresh code, and can download the bootstrap set and the secrets as one backup.
    - **Deploys use a narrower token**, `nixlab-admin`. The root token is kept for the requests listed in `plugins/filter/openbao_admin.py` and for recovery.
    - **The core is guarded:** `core: true` hosts can't be destroyed with their network. Each deploy checks OpenBao's identity, its `cluster_id` and CA fingerprints, against the recorded one. Restores need a typed confirmation and take a snapshot first.
    - **Every home host is named `<name>.home.arpa`,** with `aliases:` for more names, such as `git.home.arpa`. Home's intermediate is limited to exactly those names.
    - **A fresh install is `./install-home-core.sh`,** run once from a workstation. It refuses a Proxmox host that already has the project's VMs. An existing install moves over with [MIGRATING-TO-HOME-CORE.md](MIGRATING-TO-HOME-CORE.md).
    - **Deploying from a workstation still works,** for trying the project or for a network without the core, with `secrets/` and `networks/` kept on that workstation.
    - **Not yet done:** keeping the root token offline, and an encrypted backup kept off both machines.
20. **Reaching upstream hosts:** (implemented 2026-12-15 with the recommended options; see [plans/UPSTREAM-REACH.md](plans/completed/UPSTREAM-REACH.md)) A host on an isolated network may reach one host and port on its network's upstream through a `reach:` entry naming `<upstream>.<host>`. Rules are per host, in the router's forward chain before the private-network drops, and masqueraded. The router answers DNS for the reached hosts only. Validation refuses other isolated networks and OpenBao, so section 8's separation holds: nothing else on the home LAN becomes reachable, and home still reaches isolated networks only through `expose:`. Deploying a reached host names the routers to redeploy when its address changes.
21. **Application settings beside the network file:** (decided 2026-12-17, see [plans/APP-SETTINGS.md](plans/completed/APP-SETTINGS.md)) `settings:` stays for what the project works things out from. An application's own configuration (gitea's `app.ini`, `grafana.ini`, `postgresql.conf`, lldap's and Garage's TOML, nats-server's) is set per host in `app-settings/<network>/<host>.yaml` in the network repository, committed, released and reviewed with the network files, with no change to the project for a new key. Each type that takes them says how in `roles/<type>/app-settings.yml`: the NixOS option they're merged into, each value with `mkOverride 50` (a value at a time, never a section, which would replace the role's whole section), and the keys the role sets, which are refused. The values reach Nix as JSON, never as Nix source. Secret-looking keys, and values that would read a secret into a setting, are refused: the files are readable by every UI user, and secrets stay in OpenBao. Unknown keys are warned about against a catalogue of the pinned application's keys, where it has one. A deploy says what changed, and a service that fails its health check afterwards is rolled back to the previous NixOS generation and settings. Routers and OpenBao take none.
22. **Declared dependencies:** (decided 2026-12-18, see [plans/completed/HOST-DEPENDENCIES.md](plans/completed/HOST-DEPENDENCIES.md)) A host's `uses:` entries say which hosts it depends on, and `reach:` and `expose:` stay the only things that open the firewall. A use a router would drop, with no rule to open it, is a warning when the file is saved and stops deploys of that host (`deploy_blocked`) before anything changes, so the files can be committed on the way to a fix but never put live broken. Uses no rule could open (sibling isolated networks) are refused. `host_relations` joins declared uses with what the files already imply (routers, OpenBao, runners, proxy routes, monitoring targets); deploy order within a network follows it. Validation also looks for relationships nothing declares (addresses and names in settings and application settings, clients listed by address, `reach:` without `uses:`) and warns about each, until it is declared or ignored with `uses_ignore`, which lives in the network file so the UI and the terminal agree.
23. **Transit gateway:** (decided 2026-12-23, see [plans/TRANSIT-GATEWAY.md](plans/completed/TRANSIT-GATEWAY.md)) A network of `type: transit` holds one `transit_gateway` VM, the isolated networks attached to it, and route tables, as in AWS: each attachment is associated with one table, attachments propagate their subnets into tables, and tables hold static routes and blackholes. Each attachment is a VLAN on the transit network's VLAN-aware bridge, with a `/30` link to its router's new `net3`. The gateway chooses a kernel routing table by the interface traffic came in on, each table ends with an unreachable default, and it drops packets whose source isn't the attachment's own. Routers route every other attached subnet to the gateway and drop everything from it except the `reach:` entries naming hosts across it, which validation accepts only when the tables route both ways: this amends section 8's separation and decisions 20 and 22, which allowed isolated networks no way to each other. Nothing is NATed. A network attaches to one gateway at most; default routes, home networks, VPN ranges and gateway failover are out of scope. A route table change redeploys only the gateway; an attachment change or a `reach:` across it names the routers to redeploy, or `deploy-network -e transit_routers=true` redeploys them with the gateway, taking their run locks too.
24. **Moving a host between networks:** (decided 2026-12-26, see [plans/completed/MOVE-HOST.md](plans/completed/MOVE-HOST.md)) A move is a change to the files, made as one commit across both network files (`scripts/move-host`, or the web UI), then a run, `move-host.yaml`, that only ever moves an existing VM: it refuses to clone one, holds both networks' locks, copies the host's secrets to the target without touching the source's, and lists the follow-up deploys. The playbook never edits the files, since deploys read a read-only release and a failure part way would leave the files describing the old place. Committing first leaves a state the project already handles (ownership's `moved`). Routers, OpenBao, proxies, core hosts, cluster nodes and a gitea with runners aren't moved.

## 12. Identity, secrets and certificate authorities

This section is the target architecture. How to get there, and its open decisions, are in [plans/completed/NETWORK-SECURITY.md](plans/completed/NETWORK-SECURITY.md).

### 12.1 Responsibilities

Three security responsibilities are kept apart, and each may have a different authority:

1. **Human identity and administrative access:** who may log in to managed hosts, and as what.
2. **Infrastructure provisioning:** how Ansible reaches and changes hosts and Proxmox.
3. **Application and service secrets:** passwords, keys and tokens used by workloads.

The home network may provide administrative identity to other networks without becoming the secrets authority for their workloads.

Each isolated network is a separate security boundary. A compromised workload or OpenBao in one network must not give access to:

- Home infrastructure credentials.
- Other isolated networks.
- Other networks' secrets.
- The central administrative signing capability.

### 12.2 Authorities

#### Home OpenBao

An optional `openbao` host on the home network. It is the central authority for administrative identity.

- Issues short-lived SSH user certificates.
- Optionally issues SSH host certificates.
- Optionally is the TLS root for every network that chooses it (`pki`), with one intermediate per network.
- May store infrastructure credentials, such as Proxmox API tokens.
- Gives no workload access to its secrets. Access uses narrow policies, one per administrator.

Compromising its SSH user CA would allow administrative impersonation on every network that trusts it. Its access, availability, backup and recovery protections must reflect that.

#### Network-local OpenBao

An optional `openbao` host on any network. It owns that network's workload secrets: application credentials, database passwords, API keys, NATS credentials. It may also be the network's own TLS root (`pki`), for a network that doesn't use the home one.

Each instance has its own storage, authentication, policies, tokens, unseal keys, and backups. No instance has access to another. A network-local OpenBao doesn't need the home OpenBao to start, unseal, or serve secrets.

#### Certificate authority hierarchy

A network with `security.pki: {provider: openbao}` gets its TLS certificates from an OpenBao's root, normally the home OpenBao's ([plans/completed/INTERNAL-CA.md](plans/completed/INTERNAL-CA.md)). Others keep the proxy's internal CA, and are each their own TLS trust domain.

```text
Home OpenBao
 ├── ssh-client-signer/      SSH user CA
 ├── ssh-host-signer/        SSH host CA (optional)
 ├── pki/                    TLS root, online, key never exported,
 │                           name-constrained to home.arpa
 ├── pki-home/               intermediate, limited to exactly home's host
 │                           names and aliases (<name>.home.arpa)
 ├── pki-nixlab/             intermediate for the UI machine, nixlab.home.arpa
 └── pki-<network>/          intermediate, limited to <network>.home.arpa
       signs the network's hosts' certificates (one year), whose keys
       are made on the VMs; the deploys carry the requests
```

The root signs intermediates only. A misused intermediate can't sign for another network or for anything outside `home.arpa`, in a client that checks name constraints. SSH identity and TLS stay separate hierarchies. Clients trust one file, `secrets/home/openbao-pki-root.crt`.

### 12.3 Administrative access

The workflow with SSH certificates:

1. The administrator's desktop logs in to the home OpenBao, with a password, and a TOTP code where MFA is turned on. MFA is a setting on the authority, per administrator, and off by default.
2. OpenBao checks which signing roles that administrator may use.
3. The desktop sends its **public** key to be signed.
4. OpenBao returns a certificate valid for up to 24 hours, with the principals of one role.
5. Managed hosts trust the CA's public key, and each local user accepts a listed set of principals.

The private key never leaves the desktop. No private key is handed out to VMs.

Authentication and authorization are separate. Principals name roles, such as `homelab-admin`, `<network>-admin` and `<network>-operator`. Admin certificates also allow port forwarding, which jumping through an isolated network's router needs; operator certificates allow a terminal only. Signing policies limit each role's principals, lifetime and extensions. Hosts accept only principals they list for each user.

Hosts never contact the authority. Its public key is written into their configuration by Ansible at deploy time, so isolated networks don't need any path to the home network. A redeploy updates an existing host in place, like any other configuration change, and doesn't recreate it. Each change to trust, such as a new CA or new principals, reaches a host on its next deploy. A valid certificate gives no connectivity. Administrators reach hosts over the same paths as before: the home LAN, the router's WAN SSH, a port forward, or the network's VPN.

Ansible keeps its own key for provisioning, so deploys don't depend on any authority being up, and so there is always a way back in.

### 12.4 Strategies

Each network chooses one. The strategy is a preset, not a limit: its parts can be chosen one by one.

| Strategy | Administrative identity | Secrets | TLS |
|---|---|---|---|
| **A `current`** | Static SSH keys | The network's own OpenBao if it has one (decision 12), otherwise files | Proxy's internal CA, or an OpenBao root with `pki` |
| **B `centralized`** | Home OpenBao's SSH user CA | As `current` | Proxy's internal CA, or an OpenBao root with `pki` |
| **C `centralized-local`** | Home OpenBao's SSH user CA | The network's own OpenBao | Proxy's internal CA, or an OpenBao root with `pki` |
| **D `independent`** | The network's own OpenBao's SSH user CA | The network's own OpenBao | Proxy's internal CA, or an OpenBao root with `pki` |

No strategy turns `pki` on; each network sets it. C is the preferred strategy for isolated networks that should manage their own secrets. D fits networks that need administrative separation from home. A is the default, so existing networks keep working.

### 12.5 Configuration

What an authority **provides** is in its host's settings. What a network **uses** is in its `security:` block, by host identity (`<network>.<host>`):

```yaml
# networks/home.yaml
network:
  security:
    strategy: centralized
    administrative_identity: {instance: home.openbao}
    secrets: {provider: files}
    pki: {provider: openbao, instance: home.openbao}
hosts:
  - name: openbao
    type: openbao
    settings: {tls: pki, ssh_user_ca: true, pki: true}

# networks/agent-developer.yaml
network:
  security:
    strategy: centralized-local
    administrative_identity: {instance: home.openbao}
    secrets: {instance: agent-developer.openbao}
    pki: {provider: openbao, instance: home.openbao}
```

`administrative_identity`, `secrets` and `pki` are each chosen independently: for example, a network can use the home SSH CA and keep its secrets in files.

Validation rejects:

- References to hosts that don't exist or aren't authorities of the needed kind.
- Secrets kept on another network's authority.
- Administrative identity or certificates from a network other than the network itself or a `home` network. One isolated network never depends on another.
- A network whose domain isn't under its PKI root's permitted domains.
- Strategies that need a local OpenBao the network doesn't have.
- Overrides that contradict their preset.
- A signing authority without TLS.

A network on `current` never gains an OpenBao dependency it didn't declare.

### 12.6 Implementation in Ansible

The project's convention is one role per host type, so the authority functions are task files of the existing [openbao](../roles/openbao/README.md) role, enabled by its settings, rather than separate roles:

| Function | Where |
|---|---|
| Install, TLS listener, initialization, unsealing | `openbao` role (existing), plus `tls` |
| Authentication, policies, administrators | `openbao` role, `auth.yml` |
| Secrets engines | `openbao` role (existing network mount) and [host_secrets](../roles/host_secrets/tasks/main.yml) |
| SSH user and host CA | `openbao` role, `ssh-ca.yml` |
| TLS root and intermediates | `openbao` role, `pki.yml` |
| Hosts' TLS certificates and trusting the root | `nixos_base`, `tls-cert.yml` and `pki-trust.nix`, on every host of a network with `pki` |
| Hosts trusting a CA, principals | `nixos_base`, `ssh-trust.nix`, on every host |
| Desktop certificate requests | `scripts/ssh-cert` |
| Deciding what a network uses | `network_security` filter, beside `network_secrets_store` |

The deploy order is unchanged: router, then the network's openbao host, then the other hosts. Deploys of a network that uses the home OpenBao read its CA public key from `secrets/`, so they don't need the home OpenBao to be up.

Sensitive operations are explicit, never part of a routine redeploy: replacing a CA key, dropping trust in a CA, and skipping a backup before deleting an OpenBao. OpenBao's first initialization stays automatic, because the existing guard refuses to initialize over existing keys.

Destroying a host or network never deletes its secrets, its OpenBao backups or its recovery material in `secrets/`. Moving a network to another authority is a deliberate migration: both CAs are trusted during the changeover, and secrets are exported before a store is abandoned.

### 12.7 Availability and failure isolation

| Event | Expected behaviour |
|---|---|
| Home OpenBao unavailable | Existing SSH certificates work until they expire. Open sessions continue. |
| Home OpenBao unavailable | No new certificates are issued. Ansible's key still works. |
| Home OpenBao unavailable | Network-local secrets and deploys of other networks work. |
| Home OpenBao unavailable | TLS certificates keep working until they expire (a year); deploys can't renew them and say so. |
| Network-local OpenBao unavailable | That network's deploys stop. Workloads reading secrets at runtime may fail. |
| Home network unavailable | Isolated workloads keep running. |
| One isolated network compromised | Others are unaffected: separate authorities, separate tokens, router rules. Across a transit gateway it can reach only the host ports `reach:` entries open, from the hosts they name, and can't forge another attached network's addresses. |
| Transit gateway unavailable | Traffic between attached networks stops. Each network, and its internet access, keeps working. |

Each OpenBao has its own backups and recovery. Network-local instances are unsealed with their own keys, never through the home OpenBao.

### 12.8 Security requirements

1. No application receives infrastructure administration credentials.
2. No isolated network has unrestricted access to the home OpenBao. By default it has no access at all.
3. No network has access to another network's secrets.
4. SSH signing policies restrict principals, lifetimes and extensions.
5. Certificate lifetimes are limited: SSH user certificates expire within 24 hours.
6. Administrative certificate issuance requires a login per administrator, with optional MFA. Admin certificates give root, so MFA should be on before anyone else is given an admin role.
7. TLS and SSH authorities are separate.
8. Connectivity is controlled independently of trust.
9. Recovery material is stored away from the systems it protects: unseal keys, root tokens, and snapshots all need copies off this machine.
10. Destroying secrets is always an explicit operation.

The Ansible controller holds every network's root token and unseal keys. On the home core (decision 19) that's the UI machine, so it is the system to protect most: it has no route in from isolated networks, answers on HTTPS from the home LAN only, and every account needs a second factor. Network isolation protects networks from each other's workloads, not from a compromise of the controller.

## 13. Guidance for implementation

Before modifying the project:

1. Inspect the existing repository, playbooks, templates, variables, and VM lifecycle operations.
2. Identify which responsibilities are already implemented and which need to be added.
3. Map the current implementation to the architectural responsibilities defined here.
4. Propose the final configuration schema and orchestration interfaces.
5. Identify destructive operations, shared-resource ownership, and migration risks.
6. Present an incremental implementation plan for review.

Prefer extending working components over replacing them unnecessarily. Keep changes small enough to validate, and update this document when an approved architectural decision changes.

The objective is a reusable system for defining and deploying Proxmox lab networks through configuration, with consistent host lifecycle management and predictable networking behavior.