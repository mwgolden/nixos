import { describe, expect, it } from "vitest";
import { parseProblem, problemHost } from "./problems";

describe("problemHost", () => {
  it("finds the host a check names", () => {
    expect(problemHost("host spark-w1 (network spark-home): settings.cluster must name the first node", "spark-home"))
      .toBe("spark-w1");
  });
  it("ignores a host on another network", () => {
    expect(problemHost("host gitea (network home): something", "lab")).toBeNull();
  });
  it("ignores messages about no host", () => {
    expect(problemHost("network lab: cidr overlaps home's", "lab")).toBeNull();
    expect(problemHost("Not valid YAML: mapping values are not allowed here", "lab")).toBeNull();
  });
});

describe("parseProblem", () => {
  it("splits off the host's prefix", () => {
    expect(parseProblem("host a (network lab): port 80 is taken.", "lab"))
      .toEqual({ host: "a", text: "port 80 is taken.", message: "host a (network lab): port 80 is taken." });
  });
  it("keeps a message about something else whole", () => {
    expect(parseProblem("network lab: no router", "lab")).toEqual({ host: null, text: "network lab: no router", message: "network lab: no router" });
  });
  it("keeps a message spread over lines", () => {
    expect(parseProblem("host a (network lab): one\ntwo", "lab").text).toBe("one\ntwo");
  });
});
