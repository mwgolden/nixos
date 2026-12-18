# The NixOS template's network: no address of its own. At boot,
# first-address.py sets the one Proxmox has for this VM (its cloud-init
# ipconfig0, nameserver and searchdomain). Imported only by the template's
# configuration.nix, which proxmox/scripts/install-nix.yaml writes, so a
# VM's first deploy replaces it with the static modules/network.nix.

{ pkgs, ... }:

let
  python = pkgs.python3.withPackages (ps: [ ps.pyyaml ]);
in
{
  # The address comes only from the cloud-init drive, never from a lease.
  networking.useDHCP = false;

  systemd.services.nixlab-first-address = {
    description = "Set this VM's address from its Proxmox cloud-init drive";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-pre.target" ];
    after = [ "network-pre.target" "systemd-udevd.service" ];
    before = [ "network.target" "sshd.service" ];
    path = [ pkgs.iproute2 pkgs.util-linux pkgs.openresolv ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${python}/bin/python3 ${./first-address.py}";
    };
  };
}
