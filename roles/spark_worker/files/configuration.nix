# roles/spark_worker/files/configuration.nix
#
# Installed to /etc/nixos on a Spark worker by roles/spark_worker, next to common.nix
# and network.nix (hostname and static IP, generated from the host's
# network file entry). Spark itself comes with docs/plans/SPARK.md,
# story 1.3.

{ config, pkgs, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];

  # Spark's work folder (executors' files, shuffle and spill) lives on the
  # separate data disk (scsi1, serial "spark_worker-data"), which
  # nixos_base formats. nofail keeps the VM bootable over SSH if the disk
  # is missing.
  fileSystems."/var/lib/spark" = {
    device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_spark_worker-data";
    fsType = "ext4";
    options = [ "nofail" ];
  };
}
