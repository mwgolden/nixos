# roles/rabbitmq/files/configuration.nix
#
# Installed to /etc/nixos on a RabbitMQ host by roles/rabbitmq, next to
# common.nix and network.nix (hostname and static IP, generated from the
# host's network file entry). RabbitMQ itself comes with
# docs/plans/RABBITMQ.md, story 1.2.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];

  # Metadata, quorum queues and streams live on the separate data disk
  # (scsi1, serial "rabbitmq-data"), which nixos_base formats. nofail keeps
  # the VM bootable over SSH if the disk is missing.
  fileSystems."/var/lib/rabbitmq" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_rabbitmq-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
