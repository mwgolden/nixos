# k3s server

A NixOS VM running a [k3s](https://k3s.io/) Kubernetes server: the cluster's control plane, and its pods too unless `workloads` is false. A cluster is named by its first server. Agents ([k3s_agent](../k3s_agent/README.md)) attach to it with `settings.cluster`, and more servers join it with `settings.join`.

**Being built** ([docs/plans/completed/K3S.md](../../docs/plans/completed/K3S.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)). The Nix it shares with agents is in [k3s_common](../k3s_common/README.md).

```yaml
hosts:
  - name: k3s-1
    type: k3s_server
    vm_id: 130
    ip: 10.1.0.30
    data_disk:
      size_gb: 100          # /var/lib/rancher: containerd's images, the datastore, volumes
      storage: local-lvm
    settings:
      # All optional; these are the defaults.
      api_port: 6443
      cluster_cidr: 10.42.0.0/16   # pods, for the whole cluster
      service_cidr: 10.43.0.0/16   # services, for the whole cluster
      workloads: true              # false: control plane only
      cluster_init: false          # etcd with one server; on anyway with more
```

## More servers

For a cluster that keeps working when a server is down, give it three servers (or five): the others join the first.

```yaml
  - name: k3s-2
    type: k3s_server
    vm_id: 132
    ip: 10.1.0.32
    data_disk: {size_gb: 100, storage: local-lvm}
    settings:
      join: k3s-1
  - name: k3s-3
    # ... the same, with join: k3s-1
```

- **etcd.** With more than one server the cluster's datastore is etcd, and every server votes in it. A single server uses SQLite, unless `cluster_init: true` asks for etcd from the start. When a second server is added, the first server's next deploy turns etcd on, and k3s moves its data from SQLite. Two servers are refused: etcd needs a majority, so either one failing stops both.
- **Tokens.** A joining server uses its first server's tokens, read from that server's secrets; it has none of its own.
- **One at a time.** `deploy-network` deploys the servers one after another, first server first. Before each server's switch, the deploy waits until every other etcd member is Ready, so restarting it can't cost the cluster its quorum, and stops if they don't get there (`-e force=true` restarts it anyway).
- **Ports.** etcd's 2379 and 2380 are open only to the other servers.
- **Agents** connect to the first server's address when they join, then keep a list of every server and use whichever answers.

## Removing nodes

`destroy-host` drains a server or agent (its pods move to the other nodes), deletes it from Kubernetes, and only then deletes its VM; a server's etcd member goes with it. If that fails, nothing is deleted, unless `-e force=true`. The first server is refused while other nodes join or attach to it: destroy them first, or pass `-e force=true` and the cluster goes with it. Remove the host from the network file too, or the next deploy creates it again; a cluster that goes from three servers to two is refused there, so remove or add a server to keep an odd number.


Validation stops before anything changes if:

- `cluster_cidr` or `service_cidr` isn't a subnet, overlaps the other, or overlaps any network's LAN, DMZ, VPN or transit range;
- every server of a cluster has `workloads: false` and the cluster has no agents;
- a cluster has two servers, a joining server names anything but a first k3s server on its own network, or sets a cluster-wide setting (`cluster_cidr`, `service_cidr`, `cluster_init`);
- an agent names something other than a first k3s server on its own network, or is in another zone or on another template release than it.

It warns when the API port is forwarded with `expose:` but no `from:`, and when a node has less than 2048 MB of memory.

## What the deploy does

Besides the steps every host goes through, it:

1. Writes the join tokens to `/etc/nixlab/k3s/`, root-only, before the switch.
2. Renders `k3s.nix` from [k3s_common](../k3s_common/README.md), and `source-firewall.nix`: the kubelet (10250) open to the cluster's servers, flannel (UDP 8472) to its other nodes, and etcd (2379-2380) to its other servers. The API port is open to the network.
3. Switches, then waits up to 5 minutes for the node to be `Ready`, and on the first server for CoreDNS, the local volumes' provisioner and metrics-server.
4. Checks the API port answers from this machine (through the router on an isolated network).

On the VM, `sudo k3s kubectl get nodes`. The admin kubeconfig, `/etc/rancher/k3s/k3s.yaml`, is root's only.

## Ingress

Traefik, k3s's own ingress controller, runs when the first server says so, on fixed NodePorts on every node that runs pods:

```yaml
  - name: k3s-1
    type: k3s_server
    settings:
      ingress:
        enabled: true
        http_node_port: 30080    # the defaults
        https_node_port: 30443
    proxy:
      - {name: apps, port: 30080}   # through the network's proxy, as apps.<domain>
```

The deploy waits until Traefik's service is on those ports. Klipper's service load balancer stays off: it would take ports on every node that nothing here could list.

Each app gets its own `proxy:` route: the proxy has no wildcard routes. Caddy passes the browser's `Host` on, so the app's `Ingress` matches the route's full name:

```yaml
    proxy:
      - {name: grafana, port: 30080}
      - {name: wiki, port: 30080}
```

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata: {name: wiki}
spec:
  rules:
    - host: wiki.lab.home.arpa          # <route>.<the network's domain>
      http:
        paths:
          - {path: /, pathType: Prefix, backend: {service: {name: wiki, port: {number: 80}}}}
```

The proxy terminates HTTPS with the network's certificate and talks HTTP to Traefik. A route goes to one node, whichever host it's on; any node that runs pods takes the NodePort, but if that node is down, so is the route. `external: true` publishes it through the router, as for any route.

## NodePort services

A service reached without the ingress, such as a database's TCP port, is a NodePort service. List its port on the first server, and every node that runs pods opens it:

```yaml
    settings:
      node_ports: [30777]         # from 30000 to 32767
    expose:
      - {port: 30777, from: [home.ws]}   # and from home, through the router
```

Validation refuses a port outside the NodePort range, one listed twice, or one the ingress uses.

## Pods reaching other hosts

A pod's connection out of the cluster leaves as the node it runs on: flannel masquerades it to the node's address. So a router sees a pod reaching `shared.postgres` as coming from whichever node it's on, and any node can run any pod. Give every node of the cluster, servers and agents, the same `reach:` entries; validation warns when they differ. A postgres a pod uses lets in those nodes' addresses.

## A registry

The cluster can pull images from a host that offers `oci-registry`, such as a [gitea](../gitea/README.md) (Gitea's container registry), set on the first server:

```yaml
    settings:
      registry:
        host: gitea          # on this network, or <network>.<host>
        private: false       # true: pulls need a login
```

Every node gets `/etc/rancher/k3s/registries.yaml` (root-only) pointing the registry's name at it: its proxy route's HTTPS name when it has one, Gitea's own HTTPS name on a home network with an OpenBao PKI, otherwise plain HTTP on its port. A route on a network whose proxy has its own CA gets that CA trusted for the registry. With `private: true` the first server's deploy stops until `K3S_REGISTRY_USER` and `K3S_REGISTRY_PASSWORD` (a Gitea user, and a token of theirs with `read:package`) are in its secrets; every node uses them. Changing the registry restarts k3s on each node as it's deployed.

Images then go by the registry's name, such as `git.lab.home.arpa/<owner>/<image>:<tag>`. [docs/examples/k3s-image](../../docs/examples/k3s-image/) builds one with Nix from the nodes' own nixpkgs and pushes it from a `gitea_runner`.

## Volumes

k3s's local-path provisioner is the default StorageClass: a `PersistentVolumeClaim` gets a folder in `/var/lib/rancher/k3s/storage` on the data disk of the node its pod first runs on, and the deploy checks it's the default. Such a volume lives on that one node: its pod stays there, and the volume goes when the node is destroyed. Size the nodes' data disks for it. Volumes that follow pods between nodes (Longhorn, NFS) aren't set up here.

## Spark drivers

A [Spark driver](../spark_driver/README.md) with `manager: kubernetes` and `cluster:` naming the first server runs its applications' executors on the cluster ([docs/plans/SPARK.md](../../docs/plans/SPARK.md), phase 5). The cluster then ships what they need, with nothing to set here:

- **The image.** Every node that runs pods builds `nixlab/spark:<Spark version>` for each version its drivers run, from the node's own nixpkgs: Spark's jars, Python and scripts (without R), the part of Hadoop on Spark's classpath, Java and the template's Python, as user 185 with Spark's own entrypoint. k3s loads it from its images folder when it starts, so a node given a new image restarts k3s after the switch. Spark's home is at `/opt/spark` in it, with Spark's examples, as in Spark's own images. When a driver of that version has `s3:`, the image also carries Hadoop's S3A jars and the AWS SDK, at the store path the driver has them and at `/opt/spark/s3a`. It is about 1.2 GB per version, 1.7 GB with S3, in the node's Nix store and again in containerd on the data disk. An image no driver uses any more is removed from the images folder.
- **The accounts.** The first server's manifests make the `spark` namespace, a `spark` Role (pods, services, configmaps and volume claims there), the `spark` service account that driver pods use, and for each driver a service account `nixlab-<driver>` bound to the Role, with a token Secret. Its deploy waits until Kubernetes has filled each token, which the driver's deploy reads, and deletes the accounts of drivers no longer in the network file. With no driver left, it removes the manifest; the namespace and Role stay.
- **Nothing for the network.** Executors are ordinary pods. A driver reaches them through a route to the cluster's pod range by way of this server, so the first server carries that traffic to the other nodes over flannel.

So after adding a driver, deploy the cluster's nodes before the driver (`deploy-network` does, in order); after removing one, redeploy the first server to delete its account.

## Using the cluster

[playbooks/k3s-kubeconfig.yaml](../../playbooks/k3s-kubeconfig.yaml) fetches the admin kubeconfig to this machine, to `~/.kube/<network>-<first server>.yaml`, readable only by you:

```bash
source proxmox/.env
ansible-playbook playbooks/k3s-kubeconfig.yaml -e network=lab -e host=k3s-1
KUBECONFIG=~/.kube/lab-k3s-1.yaml kubectl get nodes
```

It is the cluster's admin, so it's never kept in the repository or the network files. On a home network it points at the first server's address. On an isolated network it points at the router's port forward of the API, which the first server needs, limited to the machines that run kubectl:

```yaml
    expose:
      - {port: 6443, from: [home.ws, 192.168.1.50]}
```

Validation warns about the forward without `from:`. The API's certificate names the server's address and names, and the router's address when the API is forwarded. Hosts on other networks reach it with `reach:` through a transit gateway or from an upstream, like any port; `-e api_address=<address>[:<port>]` points the kubeconfig there.

## Application settings

Keys of k3s's `config.yaml`, its command-line flags without the dashes, go in `app-settings/<network>/<host>.yaml` ([networks/README.md](../../networks/README.md#application-settings)):

```yaml
# app-settings/lab/k3s-1.yaml
secrets-encryption: true
etcd-snapshot-retention: 10
```

[app-settings.yml](app-settings.yml) lists the keys the role sets, which are refused: the ports and ranges (use the settings), the tokens, addresses and names, `tls-san`, `disable`, the data directory and the kubeconfig. Flags that take a list (`kube-apiserver-arg`) can't be set this way. After a deploy that changes them, the API must answer within a minute, or the VM is rolled back.

## Secrets

The first server's deploy makes `K3S_TOKEN` (servers join with it) and `K3S_AGENT_TOKEN` (agents join with it). See [env.example](env.example). A cluster keeps the tokens it was made with: changing them later doesn't change the cluster's, and nodes deployed with the new ones can't join.

## Data disk

Its data disk is mounted at `/var/lib/rancher`, where it keeps its data. It can grow (raise `size_gb` and redeploy) but can't be removed: it goes only with the host. To mount it elsewhere, give it a `mount`; it is then bound onto `/var/lib/rancher` too, so the service doesn't change. A host can have more disks under `data_disks:`, each mounted where it says. See [Data disks](../../networks/README.md#data-disks).

## No swap

A k3s node can't have `swap:`: kubelet won't start with swap on (its `failSwapOn` is true), so validation refuses it ([Swap](../../networks/README.md#swap)). Give the node more `memory_mb` instead.

## Files

| File | What it is |
|---|---|
| [defaults/main.yml](defaults/main.yml) | Settings and their defaults |
| [offers.yml](offers.yml) | What it offers other hosts: `kubernetes-api`, which Spark drivers use |
| [app-settings.yml](app-settings.yml) | How it takes application settings |
| [files/configuration.nix](files/configuration.nix) | The VM's NixOS configuration |
| [secrets.yaml](secrets.yaml), [env.example](env.example) | The join tokens |
| [tasks/](tasks/) | prepare, configure, verify, ports, and `spark.yml` (Spark drivers' accounts) |
