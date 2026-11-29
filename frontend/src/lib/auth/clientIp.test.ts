// @vitest-environment node
import { describe, expect, it } from "vitest";

import { getClientIp, parseTrustedProxies } from "./clientIp";

const headers = (value?: string) => ({
  get: (name: string) => (name.toLowerCase() === "x-forwarded-for" ? (value ?? null) : null),
});

describe("getClientIp", () => {
  it("ignores X-Forwarded-For entirely when no proxy is trusted", () => {
    expect(getClientIp(headers("1.2.3.4"), 0)).toBeNull();
    expect(getClientIp(headers("1.2.3.4, 5.6.7.8"), 0)).toBeNull();
  });

  it("takes the address the single trusted proxy appended, not what the client sent", () => {
    // The attacker pre-fills "6.6.6.6"; the proxy appends the real peer 203.0.113.9.
    expect(getClientIp(headers("6.6.6.6, 203.0.113.9"), 1)).toBe("203.0.113.9");
    expect(getClientIp(headers("6.6.6.6, 7.7.7.7, 203.0.113.9"), 1)).toBe("203.0.113.9");
  });

  it("skips exactly the trusted hops when several proxies are chained", () => {
    expect(getClientIp(headers("6.6.6.6, 203.0.113.9, 10.0.0.2"), 2)).toBe("203.0.113.9");
  });

  it("rotating the spoofed leftmost values never changes the result", () => {
    const seen = new Set(
      ["1.1.1.1", "2.2.2.2", "3.3.3.3", "evil"].map((spoof) =>
        getClientIp(headers(`${spoof}, 203.0.113.9`), 1),
      ),
    );
    expect(seen).toEqual(new Set(["203.0.113.9"]));
  });

  it("returns null for a missing header, too few hops or a non-IP value", () => {
    expect(getClientIp(headers(undefined), 1)).toBeNull();
    expect(getClientIp(headers("203.0.113.9"), 2)).toBeNull();
    expect(getClientIp(headers("not-an-ip"), 1)).toBeNull();
    expect(getClientIp(headers("1.2.3.4, <script>"), 1)).toBeNull();
  });

  it("accepts IPv6", () => {
    expect(getClientIp(headers("x, 2001:db8::1"), 1)).toBe("2001:db8::1");
  });
});

describe("parseTrustedProxies", () => {
  it("defaults to 0 and clamps bad values", () => {
    expect(parseTrustedProxies(undefined)).toBe(0);
    expect(parseTrustedProxies("")).toBe(0);
    expect(parseTrustedProxies("abc")).toBe(0);
    expect(parseTrustedProxies("-3")).toBe(0);
    expect(parseTrustedProxies("2")).toBe(2);
    expect(parseTrustedProxies("999")).toBe(10);
  });
});
