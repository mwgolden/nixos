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

  # Metadata, quorum queues and streams live on the separate data disk
  # (scsi1, serial "rabbitmq-data"), which nixos_base formats. nofail keeps
  # the VM bootable over SSH if the disk is missing; RabbitMQ then refuses
  # to start (RequiresMountsFor in rabbitmq.nix).
  fileSystems."/var/lib/rabbitmq" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_rabbitmq-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
