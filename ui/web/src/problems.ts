// The checks' messages (plugins/filter/network_config.py) name what they're
// about first: "host <name> (network <net>): <message>". These find the
// host, so a problem can link to it.

export interface Problem {
  /** The host it's about, on the given network; null when it's about something else. */
  host: string | null;
  /** The message without its "host … (network …): " prefix when it has one. */
  text: string;
  /** The message as the checks gave it. */
  message: string;
}

const HOST = /^host (\S+) \(network ([^)]+)\): ([\s\S]*)$/;

/** The host on network a check's message is about, or null. */
export function problemHost(message: string, network: string): string | null {
  const m = HOST.exec(message);
  return m && m[2] === network ? m[1] : null;
}

export function parseProblem(message: string, network: string): Problem {
  const m = HOST.exec(message);
  if (m && m[2] === network) return { host: m[1], text: m[3], message };
  return { host: null, text: message, message };
}
