# roles/transit_gateway/files/configuration.nix
#
# Installed to /etc/nixos on a transit gateway by roles/transit_gateway,
# next to common.nix, network.nix (host name and management address) and
# transit-gateway-vars.nix (attachments and route tables), generated from
# the transit network's file. See docs/plans/completed/TRANSIT-GATEWAY.md.
#
# The gateway routes between isolated networks, as their route tables say:
#   ens18      Proxmox net0, on the home bridge: management only (SSH from
#              the deploy). Nothing is forwarded to or from it.
#   ens19      Proxmox net1, a trunk on the transit network's VLAN-aware
#              bridge. It has no address of its own.
#   tgw<vlan>  one VLAN on ens19 per attachment, with the gateway's side of
#              its /30 link. The attached network's router has the other.
#
# Each route table is a kernel routing table. Traffic coming in on an
# attachment's interface looks up its associated table (ip rule iif ...),
# and only that table: each ends with an unreachable default, so a miss
# never falls through to the main table and its default route to home.
# Nothing is NATed. A packet whose source isn't one of its attachment's
# subnets is dropped, so a network can't pretend to be another.

{ config, lib, pkgs, ... }:

let
  vars = import ./transit-gateway-vars.nix;
  wan = "ens18";
  interfaces = map (a: a.interface) vars.attachments;
  interfaceSet = lib.concatMapStringsSep ", " (i: ''"${i}"'') interfaces;

  # One drop per attachment: anything from it that isn't from its network.
  # Every packet, not only new connections, so a forged one can't ride on
  # another network's established connection.
  antiSpoofLines = lib.concatMapStrings (a: ''
    iifname "${a.interface}" ip saddr != { ${lib.concatStringsSep ", " a.subnets} } counter drop comment "transit: only ${a.network}'s addresses from ${a.interface}"
  '') vars.attachments;

  # Kernel routing tables and the rules that pick them. Our rules use
  # priorities 1000-1999 and our tables 100-1099, so a run can clear what
  # an earlier configuration left behind before adding its own.
  tableLines = lib.concatMapStrings (t: ''
    # Route table ${t.name}
    ip -4 route replace unreachable default table ${toString t.kernelTable}
  '' + lib.concatMapStrings (r:
    if r.blackhole then ''
      ip -4 route replace blackhole ${r.cidr} table ${toString t.kernelTable}
    '' else ''
      ip -4 route replace ${r.cidr} via ${r.via} dev ${r.dev} onlink table ${toString t.kernelTable}
    '') t.routes) vars.tables;
  ruleLines = lib.concatMapStrings (a: ''
    ip -4 rule add priority ${toString a.priority} iif ${a.interface} lookup ${toString a.kernelTable}
  '') vars.attachments;
  addressUnits = map (a: "network-addresses-${a.interface}.service") vars.attachments;
  # The trunk's own unit is what brings ens19 up (it has no address). A
  # VLAN on a card that's down can't take its address ("Network is down").
  trunkUnit = "network-addresses-${vars.trunk}.service";
in
{
  imports = [
    ./hardware-configuration.nix
    ./common.nix
    ./network.nix
  ];

  networking.vlans = lib.listToAttrs (map (a: lib.nameValuePair a.interface {
    id = a.vlan;
    interface = vars.trunk;
  }) vars.attachments);

  networking.interfaces = {
    ${vars.trunk}.useDHCP = false;
  } // lib.listToAttrs (map (a: lib.nameValuePair a.interface {
    useDHCP = false;
    ipv4.addresses = [{
      address = a.address;
      prefixLength = a.prefixLength;
    }];
  }) vars.attachments);

  # Routing between attachments. IPv6 is not forwarded.
  boot.kernel.sysctl."net.ipv4.conf.all.forwarding" = true;

  networking.nftables.enable = true;

  # Before connection tracking (priority raw), so the forward chain's
  # established accept never sees a forged packet.
  networking.nftables.tables.transit-antispoof = lib.mkIf (vars.attachments != [ ]) {
    family = "inet";
    content = ''
      chain prerouting {
        type filter hook prerouting priority raw; policy accept;
        ${antiSpoofLines}
      }
    '';
  };

  networking.firewall = {
    enable = true;

    # Drop forwarded traffic unless a rule below accepts it. Replies to
    # accepted connections are accepted automatically.
    filterForward = true;

    # The reverse path check looks the source up in the tables, and an
    # attachment's table has no route back to its own network (replies
    # come in on another interface and use that one's table), so it would
    # drop every reply. transit-antispoof does its job.
    checkReversePath = false;

    # Between attachments only, never to or from the management card.
    # Where a packet goes is the route tables' decision; transit-antispoof
    # has already dropped what doesn't come from its attachment's network.
    extraForwardRules = lib.optionalString (interfaces != [ ]) ''
      iifname { ${interfaceSet} } oifname { ${interfaceSet} } accept comment "transit: between attachments, as the route tables say"
    '';

    # SSH only on the management card. Attachments may ping the gateway's
    # link address (allowed everywhere by default) and nothing else.
    interfaces.${wan}.allowedTCPPorts = [ 22 ];
  };

  services.openssh.openFirewall = false;

  # The route tables and the rules that choose them, after the attachment
  # interfaces have their addresses. Restarted when they change (a switch
  # restarts a unit whose script changed) and when an interface's
  # addresses are set again (partOf), since its routes go with it.
  # Each VLAN's address after the trunk is up.
  systemd.services = lib.listToAttrs (map (a: lib.nameValuePair "network-addresses-${a.interface}" {
    wants = [ trunkUnit ];
    after = [ trunkUnit ];
  }) vars.attachments) // {
    transit-routes = {
      description = "Transit gateway route tables";
      wantedBy = [ "multi-user.target" ];
      after = [ "network-setup.service" ] ++ addressUnits;
      wants = addressUnits;
      partOf = addressUnits;
      path = [ pkgs.iproute2 pkgs.gawk pkgs.coreutils ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = ''
        set -eu
        for p in $(ip -4 rule show | awk -F: '$1 >= 1000 && $1 < 2000 { print $1 }'); do
          ip -4 rule del priority "$p"
        done
        for t in $(ip -4 route show table all | awk '{ for (i = 1; i < NF; i++) if ($i == "table") print $(i + 1) }' | sort -u); do
          case "$t" in
            *[!0-9]*) ;;
            *) if [ "$t" -ge 100 ] && [ "$t" -lt 1100 ]; then ip -4 route flush table "$t"; fi ;;
          esac
        done
        ${tableLines}
        ${ruleLines}
      '';
    };
  };

  # ip, for checking the tables and rules.
  environment.systemPackages = [ pkgs.iproute2 ];
}
