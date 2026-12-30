# Plan: k3s Kubernetes clusters

Two new host types run a [k3s](https://k3s.io/) Kubernetes cluster on the project's VMs: `k3s_server` (the control plane, and workloads too unless told otherwise) and `k3s_agent` (workloads only). The cluster fits the project's existing pieces rather than working around them:

- Its nodes are hosts in a network file.
- Its API and apps are reached through `expose:`, `proxy:`, DMZ and transit, like any other host.
- Its images come from the gitea container registry.
- What it listens on is known, so `verify-network` can check it.

The first user is the [Spark plan](../SPARK.md)'s phase 5 (`manager: kubernetes`). Nothing here is Spark-specific.

## Progress

Done (2026-12-24): phases 1 to 4 are built and were checked live, in [NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#progress)'s M1, M2 and M5. Each story was committed and pushed on its own.

4.4, live on the test network (2026-12-24): test-router, test-proxy, test-gitea (a route `git`, external), test-runner (a `gitea_runner` with `docker: true` and a `nix` label), test-k3s-1 (`registry: {host: test-gitea}`) and test-k3s-a1. Checked:
  - `registries.yaml` on both nodes named `https://git.test.home.arpa`, with the proxy's current CA.
  - [docs/examples/k3s-image](../../examples/k3s-image/), pushed to a repository on test-gitea, ran its workflow on test-runner: it built the image from the pin and pushed it to the gitea registry, after the fixes below.
  - A deployment of that image pulled it through the route and ran on test-k3s-a1, and answered with the page built into it.
  - A file written to a `PersistentVolumeClaim` (local-path, on the agent's data disk under `/var/lib/rancher`) was still there after the pod using it was replaced.
  - `verify-network` passed. The network was destroyed after.

  Not checked live: a private registry's login (`private: true`, unit-tested in K4.1); the package here was public.

  Fixed while doing it:
  - The first server's deploy copies the proxy's CA for the registry, but nothing ordered the proxy before it. A service reached through a route under the proxy's own CA now gives an ordering edge to the proxy as well.
  - The example's workflow: it now runs in a `nixpkgs/nix-flakes` job container (`nixos/nix` has no `/bin/sleep`, which the runner starts jobs with, and neither has Node for JavaScript actions), clones with git using the server's own scheme, and runs skopeo with `--insecure-policy` and a `/var/tmp`, which that image lacks.

3.5, live on the test networks (2026-12-24): F6's networks, with test-k3s-1 (ingress on, `node_ports: [30777]`, a route `apps` to 30080, the API and 30777 forwarded to the workstation) and test-k3s-a1 on `test`, both with a `reach:` to `test2.test2-web` on 80. Checked:
  - Traefik's service on NodePorts 30080 and 30443, after the fix below.
  - An nginx deployment behind an `Ingress` for `apps.test.home.arpa`: from the workstation, through the router's 443 and the proxy, by name, it answered (200). A NodePort service on 30777, through the router's forward limited to the workstation, answered too.
  - A pod pinned to each node reached `test2-web.test2.home.arpa` across the transit gateway.
  - `verify-network` passed on both networks. The networks were destroyed after.

  Fixed while doing it:
  - The module puts manifests (and charts, images) in place with tmpfiles, which ran before the data disk was mounted over `/var/lib/rancher` and left the HelmChartConfig underneath it, so Traefik came up on random NodePorts. k3s now runs `systemd-tmpfiles --create --prefix=/var/lib/rancher/k3s` before it starts.
  - Validation didn't know a webserver listens on 80 (no setting says so), so a `reach:` to one warned; it does now.

2.4, live on the test network (2026-12-24): test-router (VM 901), the servers test-k3s-1 to test-k3s-3 (904 to 906, the others joining test-k3s-1) and the agent test-k3s-a1 (907). Checked:
  - `deploy-network` deployed in the batches the rolling edges give: the router, test-k3s-1, then test-k3s-2 with the agent (which waits only for the first server), then test-k3s-3. All Ready, etcd's members the three servers. A second run changed only what every deploy changes, with each server's wait for its etcd peers passing.
  - Every fresh clone's running host name was its own (F9), and `verify-network` passed without host name warnings.
  - With test-k3s-1 powered off: the API answered on test-k3s-2, which saw test-k3s-1 NotReady and the rest Ready; the agent stayed Ready, its load balancer moving from 10.9.0.21 to 10.9.0.23 within seconds (2.2). Deploying test-k3s-2 then refused before any switch: "Not restarting test-k3s-2: these etcd members aren't Ready ... test-k3s-1=Unknown." Started again, test-k3s-1 was back Ready.
  - `destroy-host` refused test-k3s-1 while the others joined or attached to it. For test-k3s-3 it drained the node (its replica moved), deleted it, and etcd logged `removed member` for 10.9.0.23:2380, leaving two members; then the VM went. Deployed again, a fresh test-k3s-3 rejoined as the third member.
  - The network was destroyed, bridges included, and its file, secrets file and kubeconfig deleted.

1.6, live on the test network (2026-12-24), from the workstation (192.168.1.114): `test` with test-router (VM 901), the server test-k3s-1 (904, with `expose: [{port: 6443, from: [192.168.1.114]}]`) and the agents test-k3s-a1 and test-k3s-a2 (905, 906), each with a 20 GB data disk. Checked:
  - `deploy-network` brought up all three nodes `Ready`, with CoreDNS, local-path and metrics-server running; a second run changed only what every deploy changes (the build link and the switch).
  - `verify-network` passed. What listens matched `ports.yml`: the API (6443) and kubelet (10250) on the server, the kubelet on agents, flannel on UDP 8472, everything else on loopback. The source firewall let in the kubelet only from the server and flannel only from the cluster's other nodes.
  - `playbooks/k3s-kubeconfig.yaml` wrote `~/.kube/test-test-k3s-1.yaml` for `https://192.168.1.90:6443`, and `kubectl get nodes` worked from the workstation through the forward.
  - A three-replica nginx deployment spread over the three nodes. From a pod on test-k3s-a1: the service resolved by name and answered, each replica's pod address answered (so pod traffic crossed flannel to both other nodes), and the internet was reachable.
  - `secrets-encryption: true` as an application setting reached k3s's config and turned encryption on. `etcd-snapshot-retention: many` made k3s fail to start; the deploy rolled the VM back, reported the key, and the cluster was healthy again.
  - The network was destroyed, bridge included, and its file, application settings, secrets file and kubeconfig deleted.

  Fixed while doing it:
  - The node registered under the template's host name, `nixos`: a switch leaves the running host name as the template's until a reboot. Nodes now get `nodeName` from the network file, and the running host name itself is [NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md)'s F9.
  - The readiness checks' jsonpath lost its quotes in Ansible's command splitting; it's quoted now.
  - A service that won't start with new application settings fails the switch itself (rc 4), which stopped the deploy before the health check could roll back, leaving the VM on the broken generation. `nixos_base`'s switch now hands that case to the health check, which rolls back as for a failed check (`tests/test_app_settings.py`, `test_failed_switch_rolls_back`). This affected any type whose service is `Type=notify`, not only k3s. 1.2's ports list, and 1.3's pod-to-pod check across nodes, are confirmed by 1.6's live deploy. `join:` is in `k3s_server`'s schema from 1.1, since the cluster model (F1) checks it; the role's side of it is 2.1.

- [x] Phase 1: one server, agents, API access
- [x] Phase 2: high availability, and removing nodes safely
- [x] Phase 3: ingress and services
- [x] Phase 4: registry and storage

## 1. Target

```yaml
hosts:
  - name: k3s-1
    type: k3s_server
    data_disk: {size_gb: 100, storage: local-lvm}   # /var/lib/rancher: containerd, etcd, volumes
    settings:
      cluster_cidr: 10.42.0.0/16      # pods; validation refuses overlap with any network's subnets
      service_cidr: 10.43.0.0/16
      workloads: true                 # false taints the server so only agents run pods
      ingress: {http_node_port: 30080, https_node_port: 30443}   # phase 3
      registry: {host: gitea}         # phase 4
    expose:
      - {port: 6443, from: [home.ws]} # kubectl from the workstation
    proxy:
      - {name: apps, port: 30080}     # phase 3: *.apps routes through Traefik

  - name: k3s-2                       # phase 2: more servers join the first
    type: k3s_server
    data_disk: {size_gb: 100, storage: local-lvm}
    settings:
      join: k3s-1

  - name: k3s-a1
    type: k3s_agent
    data_disk: {size_gb: 200, storage: local-lvm}
    settings:
      cluster: k3s-1                  # → host_relations edge; same network, zone and release
      node_ports: [30777]             # phase 3: NodePort services the firewall opens
```

A cluster is named by its first server, the one without `join:`. Other servers name it with `join:`, and agents with `cluster:`. Every other cluster-wide setting (CIDRs, ingress, registry) sits on the first server, and the others follow it, so they can't disagree.

## 2. What exists and what has to change

### What nixpkgs gives (nixos-26.05, `cf9d2fb`)

| Piece | What's there | Consequence |
|---|---|---|
| `pkgs.k3s` | `k3s_1_35` (1.35.7+k3s1, the default); `k3s_1_33`, `_1_34`, `_1_36` | The pin decides the version. Every node of a cluster uses the same template release (decision 5). |
| `services.k3s` | `role`, `serverAddr`, `tokenFile`, `agentTokenFile`, `clusterInit`, `disableAgent`, `disable`, `nodeIP`, `nodeLabel`, `nodeTaint`, `extraFlags`, `configPath`, `environmentFile`, `extraKubeletConfig`, `manifests`, `autoDeployCharts`, `charts`, `images`, `containerdConfigTemplate`, `gracefulNodeShutdown` | Tokens come from root-only files, never the store. `manifests` and `autoDeployCharts` let the role ship the cluster's own pieces (ingress config, namespaces, RBAC) declaratively (decision 6). `configPath` points at the `config.yaml` that application settings go into. |

### The project

| Area | Change |
|---|---|
| `plugins/filter/network_config.py` | `HOST_TYPES` gets `k3s_server` and `k3s_agent`. `DATA_DISK_TYPES` gets both, because containerd's images alone outgrow a template's root disk. `SECRET_TYPES` gets both (decision 3). Plus `check_k3s` ([Validation](#validation)) and `host_relations` edges: agent → its server, server → the first server, first server → its registry's gitea (phase 4). |
| `networks/schema/` | `k3s_server.json`, `k3s_agent.json`. Rules across hosts go in `check_k3s`. |
| `roles/k3s_server`, `roles/k3s_agent` | Each has its own tasks, and both share one template (decision 7): the package, `/var/lib/rancher` on the data disk, the token files, `config.yaml`, the firewall, and the kernel and sysctl prerequisites. |
| Application settings | k3s's `config.yaml`, through a `nixlab.k3s.settings` option the template declares and writes to `configPath`, at `depth: 1`. The checker refuses lists, so list-valued flags (`kube-apiserver-arg`) aren't settable this way; [Reserved keys](#reserved-application-settings). Health check `tcp://127.0.0.1:6443` on servers, `tcp://127.0.0.1:10250` on agents. |
| Ports | [Ports](#ports). Story 1.2 starts by deploying a bare server and listing everything that listens on a non-loopback address, before `ports.yml` is written. |
| `playbooks/` | A new `k3s-kubeconfig.yaml`: fetches the admin kubeconfig from the first server, rewrites its address to one that works from here (the server's name, or the router's WAN address and exposed port), and writes it root-only to `~/.kube/<network>-<cluster>.yaml` on the machine running it. `destroy-host.yaml`: drain and delete the node, and for a server remove its etcd member, before the VM goes (phase 2). |
| `verify-network` | Unchanged. The roles' `ports.yml` lists what k3s listens on. |
| UI | Nothing type-specific to build: the palette and forms come from the schemas, and the diagram draws the relation edges. Check it in the headless harness. |

### Ports

| Port | On | Open to |
|---|---|---|
| TCP 6443, the API | servers | the cluster's nodes, the network, and whatever `expose:`/`reach:` opens |
| TCP 10250, kubelet | every node | the cluster's servers (`kubectl logs`/`exec`, metrics) |
| TCP 2379–2380, etcd | servers, phase 2 | the cluster's servers only |
| UDP 8472, flannel VXLAN | every node | the cluster's nodes only |
| TCP `ingress.*_node_port` | every node running workloads | the network, the proxy, `expose:` |
| TCP `node_ports` | every node running workloads | the network, `expose:` |
| Everything else k3s opens, such as kube-proxy's healthz (10256) and the embedded registry (5001, off) | | bound to loopback where k3s allows it, otherwise listed and opened only to the cluster: story 1.2 decides each one |

The cluster's ports are opened only to the cluster's own addresses, by source in the firewall ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md), F2). Pod and service traffic arrives on `cni0` and `flannel.1`, which the template trusts, so the NixOS firewall doesn't drop it.

### Validation

`check_k3s` refuses:

- an agent or joining server whose `cluster`/`join` isn't a `k3s_server` without `join:` on the same network;
- a node in another zone than its first server. Flannel and the kubelet need the nodes to reach each other freely;
- a cluster's nodes on different template releases (decision 5);
- a cluster-wide setting (CIDRs, ingress, registry) on anything but the first server;
- a `cluster_cidr` or `service_cidr` that overlaps another's, or the subnets, DMZ, VPN or transit range of *any* network in the project. Pod traffic to those would never leave the node;
- two servers in a cluster (phase 2). etcd needs a majority, so two servers fail when either one does. One, or three or more, is allowed;
- a `node_ports` entry outside 30000–32767, or used twice in a cluster;
- `workloads: false` on every server of a cluster that has no agents.

It warns:

- when a cluster's nodes have different `reach:` lists (decision 8);
- when port 6443 is exposed without `from:`;
- when a node has less than 2048 MB of memory.

### Reserved application settings

What the role works out:

- `token`, `token-file`, `agent-token*`, `server`, `cluster-init`;
- `node-ip`, `node-external-ip`, `node-name`, `advertise-address`, `bind-address`, `tls-san`;
- `cluster-cidr`, `service-cidr`, `cluster-dns`, `flannel-*`;
- `disable`, `data-dir`, `write-kubeconfig*`;
- `https-listen-port`, `etcd-*`, `datastore-*`;
- `node-taint`, `node-label`, `kubelet-arg`;
- `private-registry`, `embedded-registry`.

Left open: `default-local-storage-path` (on the data disk already, but tunable), `kube-*-arg` (lists, so not settable; noted in the README), `secrets-encryption`, `protect-kernel-defaults`, and the eviction and GC thresholds.

## 3. Decisions

1. **Two types, not one with a `role:` setting.** Recommended: **`k3s_server` and `k3s_agent`**, for the same reasons as Spark's and gitea's: different ports, secrets and settings, and a schema checker without conditionals. Servers run workloads by default, so a one-VM cluster is just one `k3s_server`.

2. **Datastore.** Recommended: **SQLite for a single server, embedded etcd (`clusterInit`) once a second server joins**. An external database (the project's postgres) is possible, but would make the cluster depend on another host that has to stay up. k3s can't switch an existing single server from SQLite to etcd in place, so validation warns when `join:` is added to a cluster whose first server was deployed without `cluster_init: true`. Setting `cluster_init: true` on a lone server up front avoids it.

3. **Tokens.** Recommended: **two tokens, both made by the first server's `secrets.yaml` on its first deploy**:
   - a server token, which joining servers read;
   - an agent token (`agentTokenFile`), which agents read, the way `gitea_runner` reads its gitea's token ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), story 1). A cluster is on one network, so no token crosses one. Clients of the API on other networks use a kubeconfig, fetched by the playbook in decision 10.

   An agent then can't join as a server. Both reach k3s through root-only files.

4. **Kubernetes' own certificates.** k3s runs its own CA for the API, kubelets and etcd, and Kubernetes needs it. Recommended: **keep k3s's CA, and add the servers' names (`<name>`, `<name>.<domain>`, `.home.arpa` on home) and, for an exposed API, the router's WAN address to `tls-san`**. The network's PKI is used where the project's own pieces meet the cluster: the proxy's routes to the ingress, and trusting the gitea registry (phase 4).

5. **Same release across a cluster.** Kubernetes allows some version skew between servers and agents, but upgrading a cluster in the right order is easier to get right when the whole cluster moves together. Recommended: **refuse mixed template releases in a cluster**. To upgrade, move all of it. Deploy order already puts servers before the agents that depend on them. `system-upgrade-controller` and k3s's own upgrade paths are left out: the binary comes from the pin.

6. **What the project deploys into the cluster.** Recommended: **only the cluster's own pieces, through `services.k3s.manifests`/`autoDeployCharts`**: the Traefik `HelmChartConfig` (phase 3), the registry's trust (phase 4), and namespaces and RBAC other plans need (Spark's phase 5). Users deploy their own workloads with kubectl, Helm or a GitOps tool of their choice. Taking workloads from the network folder (`k3s/<network>/<cluster>/*.yaml`) could come later, but would make the project a deploy tool for arbitrary apps, with their own rollback and drift questions.

7. **Where the shared Nix lives.** Recommended: **a template in `roles/k3s_server/templates/k3s-common.nix.j2`, included by both roles**, unless story 1.2 finds a cleaner home in `modules/`. This matches the Spark plan's decision 5.

8. **Pods reaching hosts outside the cluster.** Flannel masquerades pod traffic leaving the cluster to the node's address. So a router sees a pod reaching `shared.postgres` as coming from whichever node it runs on, and any node can run any pod. Recommended: **`reach:` is written per node as today, and validation warns when a cluster's nodes' `reach:` lists differ**. A cluster-level `reach:` on the first server, copied to every node, would read better. It can come later, once the warning shows how often it's needed.

9. **Ingress.** Recommended: **keep k3s's Traefik, pinned to NodePorts (`ingress.http_node_port`, `https_node_port`) by a `HelmChartConfig`, and send apps through the project's proxy**. A `proxy:` route on a node to `http_node_port` keeps the browser's `Host` header (Caddy's default), so Traefik routes by name. External access is then the proxy's, with the network's certificates. `servicelb` (Klipper) is disabled: it binds hostPorts on every node, which `ports.yml` can't predict. A route goes to one node, so it doesn't fail over between nodes. Balancing a route across several nodes is out of scope.

10. **Getting a kubeconfig.** Recommended: **a playbook, `k3s-kubeconfig.yaml`, on demand**, never stored in the repository or the network folder. The admin kubeconfig is cluster-admin. Putting it in OpenBao (per network) is a reasonable follow-up, and needs an `openbao-ops` review first.

## 4. Phases

Each story is committed and pushed when done. `scripts/run-tests.sh` passes after every one. The live stories use a copy of `networks/examples/test.yaml` and destroy it afterwards. Never use agent-developer or VMs 301–310.

### Phase 1: one server, agents, API access

- **1.1 Registration, schemas, validation.** The types in `HOST_TYPES`, `DATA_DISK_TYPES` and `SECRET_TYPES`, and both schemas. `check_k3s` with every rule that doesn't need phases 2–4 (the CIDR overlap rule included), and the `host_relations` edges. Stubs in `scripts/check-eval/eval.yaml` and `facts.yml`, and the types-with-secrets lists in `playbooks/destroy-host.yaml` and `ui/web/src/Secrets.tsx`. Tests in a new `tests/test_k3s.py`. Empty roles, enough for `tests/test_host_types.py`, are fine here.
- **1.2 Shared Nix and `k3s_server`, single.**
  - The shared template: the package, `/var/lib/rancher` on the data disk with `RequiresMountsFor`, `nodeIP`, the token files from `secrets.yaml`, `config.yaml` from settings and `nixlab.k3s.settings`, `disable = [ "servicelb" ]`, `tls-san` (decision 4), the kernel modules (`br_netfilter`, `overlay`) and sysctls, the firewall by source address with `cni0`/`flannel.1` trusted, and no swap.
  - Check that k3s's network policy controller and kube-proxy work with the template's firewall backend.
  - Deploy it bare first and list what listens, then write `ports.yml` and the [Ports](#ports) table's last row.
  - `verify.yml`: the node is `Ready`, and CoreDNS, metrics-server and local-path are running.
  - `app-settings.yml` with `no_catalogue:` (k3s's flags come from `k3s server --help`, which a catalogue script could read later).
  - `scripts/check-eval.sh k3s_server`.
- **1.3 `k3s_agent`.** It joins with the agent token. `workloads: false` on a server becomes a `NoSchedule` taint. `verify.yml` on an agent checks, through the first server, that the node is `Ready` with the expected labels. A pod scheduled on the agent resolves a service name and reaches a pod on the server, which checks flannel between VMs.
- **1.4 API access.**
  - `k3s-kubeconfig.yaml` (decision 10).
  - Check that `expose: [{port: 6443, from: …}]` and a transit or upstream `reach:` to 6443 validate and work, and that the API certificate's SANs cover each name used.
  - The warnings for 6443 without `from:`.
- **1.5 Docs.** Both roles' READMEs (what runs, settings, secrets, ports, application settings, getting a kubeconfig, a Files table). Also the root `README.md` (host types, Services), `networks/README.md` (`type` and `data_disk` rows, a short k3s section), `secrets/README.md`, `roles/README.md` and `docs/ARCHITECTURE.md`.
- **1.6 Live.**
  - One server and two agents. Deploy twice; the second run changes nothing important.
  - `verify-network`.
  - From the workstation through `expose:`: `kubectl get nodes`, and a test deployment with three replicas spread over the nodes.
  - Change an application setting (`eviction-hard` thresholds) and redeploy. Then a bad one: the rollback happens and the node stays `Ready`.

### Phase 2: high availability, and removing nodes safely

- **2.1 Joining servers.** `join:` and `cluster_init: true`, etcd ports opened between servers only, the rule refusing two servers, and the warning in decision 2. Deploy order: joining servers after the first, agents after their server. Servers restart **one at a time** ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md), F4): `tasks/safe-to-restart.yml` waits until etcd stays healthy without the node, so a `deploy-network` never takes two servers down at once. `verify.yml` checks etcd's member list matches the servers in the file.
- **2.2 Agents' server address.** With several servers, an agent should survive the first one going down. k3s agents keep a client-side load balancer of every server they've seen, so `serverAddr` naming the first server is enough after the first join. Check that it is. If it isn't, give agents every server's address.
- **2.3 Removing nodes.**
  - `destroy-host` on an agent drains it (`kubectl drain --ignore-daemonsets --delete-emptydir-data`, with a timeout) and deletes the node.
  - On a joining server, it also removes its etcd member first.
  - It refuses the first server while others still name it, unless `-e force=true`, as for a transit gateway with attachments.
  - `destroy-network` skips the drains.
- **2.4 Live.**
  - Three servers and one agent.
  - Power off one server: the API stays up, and the agent stays `Ready`.
  - Destroy a joining server with `destroy-host`: etcd has two members, and the cluster stays healthy.
  - Add it back.

### Phase 3: ingress and services

- **3.1 Traefik on fixed NodePorts.** `ingress:` on the first server becomes a `HelmChartConfig` in `services.k3s.manifests`. The ports go in the firewall and `ports.yml` on every node running workloads. `ingress: {enabled: false}` disables Traefik. `verify.yml` checks Traefik's service has those NodePorts.
- **3.2 Proxy routes to the ingress.** A `proxy:` route on a node to its `http_node_port` validates, and works for an `Ingress` with that host name. Wildcards (`*.apps.<domain>`) only if the proxy role supports them; otherwise one route per app. Document what a route needs on the Kubernetes side.
- **3.3 `node_ports`.** The setting, its rules, the firewall and `ports.yml`, and `expose:` of a NodePort from the router.
- **3.4 Reaching out of the cluster.** Decision 8's warning when the nodes' `reach:` lists differ. Docs on how pod traffic looks to routers.
- **3.5 Live.** A small web app behind an `Ingress`, reached through the proxy by name. A NodePort service exposed with `from:`. A pod reaching a host on another network through a transit `reach:` given to every node.

### Phase 4: registry and storage

- **4.1 The gitea registry.**
  - gitea's `offers.yml` gains `oci-registry` (its HTTPS name and port, the network's CA, `hand` login).
  - `registry: {host: gitea}` on the first server names any host offering `oci-registry`. It gives a `host_relations` edge, and `registries.yaml` from the host's contract (`service_endpoint`, [NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)), never from gitea's settings.
  - Pull credentials for private images (a gitea token, made by hand and kept in the first server's `secrets.yaml`), copied to each node's `registries.yaml`, root-only.
  - `verify.yml` pulls a small image the README says how to push.
- **4.2 Building images in gitea.** A documented `gitea_runner` workflow that builds an image with `dockerTools` from the same nixpkgs pin and pushes it. The Spark plan's phase 5 relies on this: an image whose Spark and Python versions are the cluster's.
- **4.3 Storage.** local-path's directory on the data disk, as the default `StorageClass`. Docs on what that means: a volume lives on one node and goes when that node is destroyed. Distributed storage (Longhorn) is out of scope.
- **4.4 Docs and live.** A private image from gitea runs on every node. A `PersistentVolumeClaim` survives a pod restart.

## 5. What the Spark plan gets

Built as the [Spark plan](../SPARK.md#phase-5-executors-on-kubernetes)'s phase 5, which settled it differently in two places (its decisions 11 and 12): a driver on a VM drives the executors in client mode, with a route to the pods through the first server, and the nodes build the image from their own nixpkgs, with no registry. `--deploy-mode cluster` from the driver VM works as well (its stories 5.6 and 5.9), from the image or, with the driver's `s3:`, from a local file uploaded there. What was planned here:

- **Where the cluster comes from.** `manager: kubernetes` on a `spark_driver` whose `cluster:` names a host offering `kubernetes-api`, instead of an `api:` URL. The first k3s server publishes that contract (address, 6443, k3s's CA). It gives a `host_relations` edge, and a service account token in the driver's secrets.
- **Spark's namespace and permissions.** The `spark` namespace, its service account and RBAC, shipped by the k3s first server's `manifests` when a Spark driver names the cluster (decision 6).
- **Where drivers run.** Inside the cluster: `spark-submit --deploy-mode cluster` from the `spark_driver` VM (PySpark supports cluster mode on Kubernetes), or a Spark Connect server running as a pod. The routing from pods back to a driver VM is then no longer needed.
- **Images.** Built by story 4.2's workflow from the pin's `pkgs.spark`.

## 6. Out of scope

- Deploying users' workloads from the network folder, or GitOps (decision 6).
- Distributed storage (Longhorn, Ceph, NFS provisioners).
- Load-balanced or failover proxy routes across nodes, MetalLB, `servicelb`.
- Network policies beyond k3s's default controller.
- An external datastore (postgres) for the control plane.
- In-place k3s upgrades outside the pin (`system-upgrade-controller`).
- IPv6 and dual-stack.
- rke2. nixpkgs has a module, and it could be a later type with the same shape.
- Storing kubeconfigs in OpenBao (decision 10).
