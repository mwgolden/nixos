# roles/spark_driver/files/configuration.nix
#
# Installed to /etc/nixos on a Spark driver host by roles/spark_driver,
# next to common.nix, network.nix (hostname and static IP), spark.nix
# (pyspark and spark-submit for its cluster, from roles/spark_common) and
# source-firewall.nix (the ports only the cluster's hosts may use), which
# are generated from the network files.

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
