// The network's own parts on the topology (docs/plans/NETWORK-FEATURES-UI.md):
// the DMZ group and the VPN node can be selected like a host, and open a
// panel of their own. Their selection is "<network>/dmz" or "<network>/vpn":
// a host ID is "<network>.<host>", and a host may be named dmz or vpn, but
// no name has a "/". Pure functions, no DOM.

export type Part = "dmz" | "vpn";

export const partId = (network: string, part: Part) => `${network}/${part}`;

/** The part a selection names on this network, or null for a host or nothing. */
export function partOf(selected: string | null, network: string): Part | null {
  if (selected === partId(network, "dmz")) return "dmz";
  if (selected === partId(network, "vpn")) return "vpn";
  return null;
}

/** Whether a selection is a host ID, not a part. */
export const isHostSelection = (selected: string | null): selected is string => !!selected && !selected.includes("/");
