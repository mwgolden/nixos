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
  # separate data disk (scsi1, serial "spark_worker-data"), which
  # nixos_base formats. nofail keeps the VM bootable over SSH if the disk
  # is missing; the worker then refuses to start (RequiresMountsFor in
  # spark.nix).
  fileSystems."/var/lib/spark" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_spark_worker-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
