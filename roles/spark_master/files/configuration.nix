# roles/spark_master/files/configuration.nix
#
# Installed to /etc/nixos on a Spark master by roles/spark_master, next to
# common.nix, network.nix (hostname and static IP), spark.nix (Spark
# itself, from roles/spark_common) and source-firewall.nix (the ports only
# the cluster's hosts may use), which are generated from the network files.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
    ./spark.nix
    ./source-firewall.nix
  ];
}
