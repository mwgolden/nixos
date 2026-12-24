# roles/jupyter/files/configuration.nix
#
# Installed to /etc/nixos on a jupyter host by roles/jupyter, next to
# common.nix and network.nix (hostname and static IP, generated from the
# host's network file entry). JupyterHub itself comes with
# docs/plans/JUPYTER.md, story 1.2.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];

  # Users' home directories live on the separate data disk (scsi1, serial
  # "jupyter-data"), which nixos_base formats. nofail keeps the VM bootable
  # over SSH if the disk is missing.
  fileSystems."/var/lib/private" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_jupyter-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
