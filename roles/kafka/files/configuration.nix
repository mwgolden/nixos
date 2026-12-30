# roles/kafka/files/configuration.nix
#
# Installed to /etc/nixos on a Kafka host by roles/kafka, next to
# common.nix and network.nix (hostname and static IP, generated from the
# host's network file entry), and kafka.nix (Kafka itself, from
# templates/kafka.nix.j2).

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
    ./kafka.nix
    ./source-firewall.nix
  ];

  # The logs (log.dirs) and the KRaft metadata live on the data disk,
  # which nixos_base formats and mounts here (data-disk.nix, from
  # vm.data_disks; docs/plans/completed/DATA-DISK.md). The mount has nofail: the VM
  # boots without the disk, and Kafka then refuses to start instead of
  # writing to the root disk.
}
