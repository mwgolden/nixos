# roles/spark_worker/files/configuration.nix
#
# Installed to /etc/nixos on a Spark worker by roles/spark_worker, next to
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

  # Spark's work folder (executors' files, shuffle and spill) lives on the
  # data disk, which nixos_base formats and mounts here (data-disk.nix,
  # from vm.data_disks; docs/plans/completed/DATA-DISK.md). The mount has nofail:
  # the VM boots without the disk, and the worker then refuses to start
  # instead of writing to the root disk.
}
