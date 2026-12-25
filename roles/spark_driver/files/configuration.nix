# roles/spark_driver/files/configuration.nix
#
# Installed to /etc/nixos on a Spark driver host by roles/spark_driver, next to common.nix
# and network.nix (hostname and static IP, generated from the host's
# network file entry). Spark itself comes with docs/plans/SPARK.md,
# story 1.4.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];
}
