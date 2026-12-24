# roles/k3s_agent/files/configuration.nix
#
# Installed to /etc/nixos on a k3s agent by roles/k3s_agent, next to
# common.nix and network.nix (hostname and static IP, generated from the
# host's network file entry). The k3s configuration itself comes with
# docs/plans/K3S.md, story 1.3.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];

  # containerd's images and local volumes live on the separate data
  # disk (scsi1, serial "k3s_agent-data"), which nixos_base formats.
  # nofail keeps the VM bootable over SSH if the disk is missing.
  fileSystems."/var/lib/rancher" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_k3s_agent-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
