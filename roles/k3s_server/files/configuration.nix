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

  # containerd's images, the datastore and local volumes live on the
  # separate data disk (scsi1, serial "k3s_server-data"), which nixos_base
  # formats. nofail keeps the VM bootable over SSH if the disk is missing;
  # k3s then refuses to start (RequiresMountsFor in k3s.nix).
  fileSystems."/var/lib/rancher" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_k3s_server-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
