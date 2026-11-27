// The server's API (ui/server/app.py). Every call sends the session cookie;
// the server refuses anything without it.

export interface Host {
  name?: string;
  type?: string;
  vm_id?: number;
  ip?: string;
  zone?: string;
}

export interface NetworkSummary {
  name: string;
  file: string;
  valid: boolean;
  errors: string[];
  warnings: string[];
  type: string | null;
  cidr: string | null;
  upstream: string | null;
  hosts: Host[];
}

export interface Overview {
  networks: NetworkSummary[];
  errors: string[];
  warnings: string[];
  valid: boolean;
}

export interface Validation {
  name: string;
  valid: boolean;
  errors: string[];
  warnings: string[];
  other_errors: string[];
}

export interface NetworkFile extends Validation {
  file: string;
  text: string;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { credentials: "same-origin", ...init });
  if (!response.ok) {
    let message = await response.text();
    try {
      message = JSON.parse(message).detail ?? message;
    } catch {
      // plain text from the access checks
    }
    throw new ApiError(response.status, message.trim());
  }
  return response.json() as Promise<T>;
}

export const api = {
  networks: () => call<Overview>("/api/networks"),
  network: (name: string) => call<NetworkFile>(`/api/networks/${encodeURIComponent(name)}`),
  validate: (name: string, text: string) =>
    call<Validation>("/api/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, text }),
    }),
};
