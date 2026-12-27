import { describe, expect, it } from "vitest";
import type { Schemas } from "./api";
import { pgSuggestions } from "./forms";

const entry = (packages: string[], sql: Record<string, string[]>) => ({ packages, contrib: ["pg_stat_statements", "plpgsql"], sql });
const schemas = {
  host_types: ["postgres"], settings: {}, next_vm_id: 100, default_template: "nixos-2605",
  templates: [{ name: "nixos-2605", release: "26.05" }, { name: "nixos-2611", release: "26.11" }],
  postgres_extensions: {
    "26.05": { "17": entry(["pgvector", "postgis"], { pgvector: ["vector"], postgis: ["postgis", "postgis_topology"] }),
               "18": entry(["pgvector"], { pgvector: ["vector"] }) },
    "26.11": { "17": entry(["pgvector", "pg_new"], { pgvector: ["vector"] }) },
  },
} as unknown as Schemas;
const props = { version: { type: "integer", default: 17 } };

describe("postgres extension suggestions", () => {
  it("offers the release's packages and the listed packages' SQL names", () => {
    const found = pgSuggestions(schemas, { extensions: ["pgvector"] }, props);
    expect(found["postgres-packages"]).toEqual(["pgvector", "postgis"]);
    expect(found["postgres-sql"]).toEqual(["pg_stat_statements", "vector"]);
  });
  it("follows the host's template and major version", () => {
    expect(pgSuggestions(schemas, {}, props, "nixos-2611")["postgres-packages"]).toEqual(["pgvector", "pg_new"]);
    expect(pgSuggestions(schemas, { version: 18 }, props)["postgres-packages"]).toEqual(["pgvector"]);
  });
  it("falls back to the newest release, and offers nothing for an unknown version", () => {
    expect(pgSuggestions(schemas, {}, props, "nixos-3505")["postgres-packages"]).toEqual(["pgvector", "pg_new"]);
    expect(pgSuggestions(schemas, { version: 15 }, props)).toEqual({});
    expect(pgSuggestions({ ...schemas, postgres_extensions: undefined }, {}, props)).toEqual({});
  });
});
