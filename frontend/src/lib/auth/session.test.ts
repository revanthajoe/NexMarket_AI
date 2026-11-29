// @vitest-environment node
import { describe, expect, it } from "vitest";

import { createSessionToken, verifySessionToken } from "./session";

const SECRET = "s".repeat(40);
const NOW = 1_700_000_000;

describe("session tokens", () => {
  it("round-trips a valid token", async () => {
    const token = await createSessionToken("owner", SECRET, 3600, NOW);
    const payload = await verifySessionToken(token, SECRET, NOW + 10);
    expect(payload?.sub).toBe("owner");
    expect(payload?.exp).toBe(NOW + 3600);
  });

  it("rejects an expired token", async () => {
    const token = await createSessionToken("owner", SECRET, 3600, NOW);
    expect(await verifySessionToken(token, SECRET, NOW + 3600)).toBeNull();
    expect(await verifySessionToken(token, SECRET, NOW + 99999)).toBeNull();
  });

  it("rejects a token signed with a different secret", async () => {
    const token = await createSessionToken("owner", SECRET, 3600, NOW);
    expect(await verifySessionToken(token, "t".repeat(40), NOW)).toBeNull();
  });

  it("rejects a tampered payload even when the signature is kept", async () => {
    const token = await createSessionToken("owner", SECRET, 3600, NOW);
    const [body, signature] = token.split(".");
    const forged = btoa(JSON.stringify({ sub: "admin", iat: NOW, exp: NOW + 10 ** 9 }))
      .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    expect(forged).not.toBe(body);
    expect(await verifySessionToken(`${forged}.${signature}`, SECRET, NOW)).toBeNull();
  });

  it("rejects malformed input and weak secrets", async () => {
    for (const bad of ["", "abc", "a.b.c", ".", "!!!.???", undefined, null]) {
      expect(await verifySessionToken(bad as string | undefined, SECRET, NOW)).toBeNull();
    }
    const token = await createSessionToken("owner", SECRET, 3600, NOW);
    expect(await verifySessionToken(token, "short", NOW)).toBeNull();
    await expect(createSessionToken("owner", "short")).rejects.toThrow();
  });
});
