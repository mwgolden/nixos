# roles/rabbitmq/files/configuration.nix
#
# Installed to /etc/nixos on a RabbitMQ host by roles/rabbitmq, next to
# common.nix, network.nix (hostname and static IP), rabbitmq.nix (RabbitMQ
# itself) and source-firewall.nix (epmd and distribution, for the cluster's
# nodes only), which are generated from the network files.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
    ./rabbitmq.nix
    ./source-firewall.nix
  ];

  # Metadata, quorum queues and streams live on the data disk, which
  # nixos_base formats and mounts here (data-disk.nix, from vm.data_disks;
  # docs/plans/completed/DATA-DISK.md). The mount has nofail: the VM boots without
  # the disk, and RabbitMQ then refuses to start instead of writing to the
  # root disk.
}
