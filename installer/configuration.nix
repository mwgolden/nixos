{ config, lib, pkgs, modulesPath, ... }:

let
  # Public key allowed to SSH in as root on the installer. Read from the
  # environment at build time, so the build needs `--impure`.
  # bootstrap.sh sets this from the file in NIXOS_INSTALLER_PUBLIC_KEY.
  installerKey = builtins.getEnv "NIXOS_INSTALLER_AUTHORIZED_KEY";
  # The template build's address on the home LAN, from the site's settings
  # (template_build in site/proxmox.yaml, docs/plans/completed/NIXOS-TEMPLATES.md 3.1).
  # bootstrap.sh sets these from `plugins/filter/nixlab_settings.py installer-env`.
  address = builtins.getEnv "NIXOS_INSTALLER_ADDRESS";
  prefixLength = builtins.getEnv "NIXOS_INSTALLER_PREFIX_LENGTH";
  gateway = builtins.getEnv "NIXOS_INSTALLER_GATEWAY";
  nameserver = builtins.getEnv "NIXOS_INSTALLER_NAMESERVER";
  missing = lib.filter (n: builtins.getEnv n == "") [
    "NIXOS_INSTALLER_ADDRESS" "NIXOS_INSTALLER_PREFIX_LENGTH" "NIXOS_INSTALLER_GATEWAY" "NIXOS_INSTALLER_NAMESERVER"
  ];
in
{
  imports = [
    "${modulesPath}/installer/cd-dvd/installation-cd-minimal.nix"
  ];

  assertions = [{
    assertion = installerKey != "";
    message = "NIXOS_INSTALLER_AUTHORIZED_KEY is empty. Set it to the installer SSH public key and build with --impure.";
  } {
    assertion = missing == [ ];
    message = "${lib.concatStringsSep ", " missing} empty: bootstrap.sh sets them from the site's settings (eval \"$(python3 plugins/filter/nixlab_settings.py installer-env)\"). Build with --impure.";
  }];

  environment.systemPackages = with pkgs; [
    python3
    git
  ];

  networking.interfaces.ens18.ipv4.addresses = lib.optional (missing == [ ]) {
    inherit address;
    prefixLength = lib.toInt prefixLength;
  };

  networking.defaultGateway = lib.mkIf (missing == [ ]) gateway;

  networking.nameservers = lib.optional (missing == [ ]) nameserver;

  services.openssh.enable = true;

  systemd.services.sshd.wantedBy = lib.mkForce [ "multi-user.target" ];

  users.users.root.openssh.authorizedKeys.keys = lib.optional (installerKey != "") installerKey;
}
