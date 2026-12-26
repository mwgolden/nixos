# roles/kafka/files/configuration.nix
#
# Installed to /etc/nixos on a Kafka host by roles/kafka, next to
# common.nix and network.nix (hostname and static IP, generated from the
# host's network file entry). Kafka itself comes with docs/plans/KAFKA.md,
# story 1.2.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];

  # The logs (log.dirs) and the KRaft metadata live on the separate data
  # disk (scsi1, serial "kafka-data"), which nixos_base formats. nofail
  # keeps the VM bootable over SSH if the disk is missing.
  fileSystems."/var/lib/kafka" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_kafka-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
