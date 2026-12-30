# roles/postgres/files/configuration.nix
#
# Installed to /etc/nixos on the postgres VM by roles/postgres, next to
# common.nix, network.nix (hostname and static IP) and postgres.nix
# (version, port and allowed networks), which are generated from the host's network file entry.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
    ./postgres.nix
  ];

  services.postgresql = {
    enable = true;
    # Listen on all addresses. Which networks may log in is set in postgres.nix.
    enableTCPIP = true;
    settings.password_encryption = "scram-sha-256";
  };

  # Database files live on the data disk, which nixos_base formats and
  # mounts here (data-disk.nix, from vm.data_disks;
  # docs/plans/completed/DATA-DISK.md). The mount has nofail: the VM boots without
  # the disk, and PostgreSQL then refuses to start instead of writing to
  # the root disk.

  systemd.services.postgresql = {
    requires = [ "var-lib-postgresql.mount" ];
    after = [ "var-lib-postgresql.mount" ];
  };
}
