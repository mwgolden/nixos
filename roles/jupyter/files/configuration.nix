# roles/jupyter/files/configuration.nix
#
# Installed to /etc/nixos on a jupyter host by roles/jupyter, next to
# common.nix, network.nix (hostname and static IP), jupyter.nix (the hub,
# its users and kernels) and source-firewall.nix (the hub's port, for the
# network's proxy only), which are generated from the network files.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
    ./jupyter.nix
    ./source-firewall.nix
  ];

  # Users' home directories (/var/lib/<user>, kept in /var/lib/private by
  # systemd's dynamic users) live on the data disk, which nixos_base
  # formats and mounts here (data-disk.nix, from vm.data_disks;
  # docs/plans/completed/DATA-DISK.md). The mount has nofail: the VM boots without
  # the disk, and the hub then refuses to start instead of writing to the
  # root disk.
}
