# roles/nats/files/configuration.nix
#
# Installed to /etc/nixos on the nats VM by roles/nats, next to common.nix,
# network.nix (hostname and static IP) and nats.nix (the NATS server
# configuration and firewall), which are generated from the host's network
# file entry.

{ config, pkgs, ... }:

let
  dataDir = "/var/lib/nats";
in
{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
    ./nats.nix
  ];

  # The module provides the nats user, the systemd unit and its hardening.
  # nats.nix replaces the module's configuration file with its own, which
  # can read the client login from the environment.
  services.nats = {
    enable = true;
    jetstream = true;
    inherit dataDir;
  };

  systemd.services.nats = {
    requires = [ "var-lib-nats.mount" ];
    after = [ "var-lib-nats.mount" ];
    # NATS_USER and NATS_PASSWORD, written by roles/nats. Kept out of the
    # Nix store, which every user on the VM can read.
    serviceConfig.EnvironmentFile = "/etc/nats/nats.env";
  };

  # JetStream's streams live on the data disk, which nixos_base formats
  # and mounts here (data-disk.nix, from vm.data_disks;
  # docs/plans/completed/DATA-DISK.md). The mount has nofail: the VM boots without
  # the disk, and NATS then refuses to start instead of writing to the
  # root disk.
}
