# roles/k3s_server/files/configuration.nix
#
# Installed to /etc/nixos on a k3s server by roles/k3s_server, next to
# common.nix, network.nix (hostname and static IP), k3s.nix (k3s itself,
# from roles/k3s_common) and source-firewall.nix (the ports only the
# cluster's nodes may use), which are generated from the network files.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
    ./k3s.nix
    ./source-firewall.nix
  ];

  # containerd's images, the datastore and local volumes live on the data
  # disk, which nixos_base formats and mounts here (data-disk.nix, from
  # vm.data_disks; docs/plans/completed/DATA-DISK.md). The mount has nofail: the VM
  # boots without the disk, and k3s then refuses to start instead of
  # writing to the root disk.
}
