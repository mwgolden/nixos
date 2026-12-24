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
  # systemd's dynamic users) live on the separate data disk (scsi1, serial
  # "jupyter-data"), which nixos_base formats. nofail keeps the VM bootable
  # over SSH if the disk is missing; the hub then refuses to start.
  fileSystems."/var/lib/private" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_jupyter-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
