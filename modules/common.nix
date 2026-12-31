# modules/common.nix

{ config, lib, pkgs, ... }:

let
  # The template's nixpkgs pin, when the VM has one (/etc/nixos/nixpkgs.json,
  # written by its first deploy or a pinning run: docs/plans/completed/NIXOS-TEMPLATES.md,
  # 3.4). Without it, the VM builds against its channel, as before.
  pin = if builtins.pathExists ./nixpkgs.json then lib.importJSON ./nixpkgs.json else null;
  # The same fetch the deploy runs before building, so both find one store
  # path, checked against the pin's hash.
  pinnedSource = builtins.fetchTarball {
    url = "https://github.com/NixOS/nixpkgs/archive/${pin.rev}.tar.gz";
    sha256 = pin.narHash;
  };
in
{
  # Which SSH CAs this host trusts and its host certificate (ssh-trust.nix),
  # its read-only OpenBao token (openbao-client.nix), and the TLS root it
  # trusts (pki-trust.nix). All written by roles/nixos_base from the
  # network's settings. app-settings.nix holds the host's application
  # settings, written for every host ({ } when its type takes none).
  # state-version.nix holds system.stateVersion: the release the machine
  # was first installed with, written once by the template's install or the
  # first deploy (roles/nixos_base/tasks/state-version.yml) and never changed.
  # data-disk.nix mounts the host's data disks ({ } without any;
  # docs/plans/completed/DATA-DISK.md), and swap.nix sets its swap ({ }
  # without; docs/plans/completed/SWAP.md).
  imports = [ ./ssh-trust.nix ./openbao-client.nix ./pki-trust.nix ./app-settings.nix ./state-version.nix
              ./data-disk.nix ./swap.nix ];

  environment.systemPackages = with pkgs; [
              python3
              git
          ];

  # Use the GRUB 2 boot loader.
  boot.loader.grub.enable = true;
  # boot.loader.grub.efiSupport = true;
  # boot.loader.grub.efiInstallAsRemovable = true;
  # boot.loader.efi.efiSysMountPoint = "/boot/efi";
  # The root disk by name: Proxmox's scsi0, with its default serial. A VM
  # with a data disk may find either disk as /dev/sda on a given boot, and
  # a switch that updates GRUB (a new pin can) installs it on this device.
  # On /dev/sda that could be the data disk.
  boot.loader.grub.device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi0";

  services.openssh.enable = true;

  # Weekly TRIM of every mounted filesystem. With discard=on on each disk
  # (set by roles/proxmox_vm), the space freed by deleted files goes back
  # to the Proxmox thin pool (docs/plans/completed/DISCARD.md). NixOS's default is
  # true already; set here so it doesn't depend on a release's default.
  services.fstrim.enable = true;

  users.users.admin = {
    isNormalUser = true;
    extraGroups = [ "wheel" ];

    openssh.authorizedKeys.keys = [
      "{{ lookup('file', lookup('env', 'NIXOS_DEPLOYMENT_PUBLIC_KEY')) }}"
    ];
  };

  security.sudo.wheelNeedsPassword = false;

  # A manual nixos-rebuild on the VM uses the same pinned source as the
  # deploy. A GitHub archive has no revision information, so the revision
  # and the version label (.<date>.<rev7>, as a channel build reports) come
  # from the pin; otherwise pinning even the same revision would make a new
  # generation.
  nix.nixPath = lib.mkIf (pin != null) [
    "nixpkgs=${pinnedSource}"
    "nixos-config=/etc/nixos/configuration.nix"
  ];
  nix.channel.enable = lib.mkIf (pin != null) false;
  system.nixos.revision = lib.mkIf (pin != null) pin.rev;
  system.nixos.versionSuffix = lib.mkIf (pin != null)
    ".${lib.replaceStrings [ "-" ] [ "" ] pin.date}.${builtins.substring 0 7 pin.rev}";
}