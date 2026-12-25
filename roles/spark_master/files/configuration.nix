# roles/spark_master/files/configuration.nix
#
# Installed to /etc/nixos on a Spark cluster's master by roles/spark_master, next to common.nix
# and network.nix (hostname and static IP, generated from the host's
# network file entry). Spark itself comes with docs/plans/SPARK.md,
# story 1.2.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];
}
