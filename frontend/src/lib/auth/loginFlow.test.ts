// @vitest-environment node
import { describe, expect, it } from "vitest";

import { accountKey, attemptLogin, type LoginEnv } from "./loginFlow";
import { hashPassword } from "./password";
import { verifySessionToken } from "./session";

const SECRET = "s".repeat(40);
const ENV: LoginEnv = {
  ADMIN_USERNAME: "Owner",
  ADMIN_PASSWORD_HASH: hashPassword("correct horse"),
  SESSION_SECRET: SECRET,
  APP_API_KEY: "app-key",
  BACKEND_API_URL: "http://backend.test",
};
const noDelay = async () => undefined;

/** In-memory stand-in for the backend auth-attempts endpoints (shared state, like the database). */
function fakeBackend(limit = 3) {
  const failures = new Map<string, number>();
  const locked = new Set<string>();
  const calls: string[] = [];
  const impl = (async (url: string, init: RequestInit) => {
    const action = String(url).split("/").pop() as string;
    const keys: string[] = JSON.parse(String(init.body)).keys;
    calls.push(`${action}:${keys.join(",")}`);
    if (action === "failure") {
      for (const k of keys) {
        failures.set(k, (failures.get(k) ?? 0) + 1);
        if ((failures.get(k) ?? 0) >= limit) locked.add(k);
      }
    }
    if (action === "success") for (const k of keys) if (k !== "global") failures.delete(k);
    const isLocked = keys.some((k) => locked.has(k));
    return new Response(JSON.stringify({ locked: isLocked, retry_after: isLocked ? 300 : 0 }), { status: 200 });
  }) as unknown as typeof fetch;
  return { impl, calls, locked };
}

const bad = { username: "owner", password: "wrong", clientIp: null };
const good = { username: "Owner", password: "correct horse", clientIp: null };

describe("attemptLogin", () => {
  it("issues a verifiable session token for the right credentials", async () => {
    const backend = fakeBackend();
    const out = await attemptLogin(good, ENV, 3600, { fetchImpl: backend.impl, delay: noDelay });
    expect(out.status).toBe(200);
    if (out.status === 200) {
      expect((await verifySessionToken(out.token, SECRET))?.sub).toBe("Owner");
    }
    expect(backend.calls.some((c) => c.startsWith("success:"))).toBe(true);
  });

  it("rejects bad credentials with 401, then locks the account with 429 and Retry-After", async () => {
    const backend = fakeBackend(3);
    const statuses: number[] = [];
    for (let i = 0; i < 3; i++) {
      const out = await attemptLogin(bad, ENV, 3600, { fetchImpl: backend.impl, delay: noDelay });
      statuses.push(out.status);
    }
    expect(statuses).toEqual([401, 401, 429]);

    // Locked: even the CORRECT password is refused.
    const out = await attemptLogin(good, ENV, 3600, { fetchImpl: backend.impl, delay: noDelay });
    expect(out).toMatchObject({ status: 429, retryAfter: 300 });
  });

  it("the lock is backend state, so a fresh call with no shared memory still sees it", async () => {
    const backend = fakeBackend(2);
    await attemptLogin(bad, ENV, 3600, { fetchImpl: backend.impl, delay: noDelay });
    await attemptLogin(bad, ENV, 3600, { fetchImpl: backend.impl, delay: noDelay });
    const other = await attemptLogin(good, ENV, 3600, { fetchImpl: backend.impl, delay: noDelay });
    expect(other.status).toBe(429);
  });

  it("changing the claimed client address does not dodge the account lock", async () => {
    const backend = fakeBackend(2);
    for (const ip of ["1.1.1.1", "2.2.2.2"]) {
      await attemptLogin({ ...bad, clientIp: ip }, ENV, 3600, { fetchImpl: backend.impl, delay: noDelay });
    }
    const out = await attemptLogin({ ...good, clientIp: "3.3.3.3" }, ENV, 3600, {
      fetchImpl: backend.impl,
      delay: noDelay,
    });
    expect(out.status).toBe(429);
  });

  it("fails closed (503) when the backend is unreachable or errors", async () => {
    const down = (async () => {
      throw new Error("ECONNREFUSED");
    }) as unknown as typeof fetch;
    expect((await attemptLogin(good, ENV, 3600, { fetchImpl: down, delay: noDelay })).status).toBe(503);

    const broken = (async () => new Response("nope", { status: 500 })) as unknown as typeof fetch;
    expect((await attemptLogin(good, ENV, 3600, { fetchImpl: broken, delay: noDelay })).status).toBe(503);
  });

  it("503s when authentication is not configured", async () => {
    const out = await attemptLogin(good, { ...ENV, SESSION_SECRET: "short" }, 3600, {
      fetchImpl: fakeBackend().impl,
      delay: noDelay,
    });
    expect(out.status).toBe(503);
  });

  it("a backend failure while clearing counters after a valid login does not block the login", async () => {
    let n = 0;
    const flaky = (async (url: string) => {
      if (String(url).endsWith("/success")) throw new Error("boom");
      n++;
      return new Response(JSON.stringify({ locked: false, retry_after: 0 }), { status: 200 });
    }) as unknown as typeof fetch;
    expect((await attemptLogin(good, ENV, 3600, { fetchImpl: flaky, delay: noDelay })).status).toBe(200);
    expect(n).toBe(1);
  });

  it("only the configured account gets its own row; every other name shares one", () => {
    expect(accountKey("owner", "Owner")).toBe(accountKey("OWNER", "owner"));
    expect(accountKey("owner", "Owner")).toMatch(/^acct:[0-9a-f]{32}$/);
    expect(accountKey("mallory", "Owner")).toBe("acct:other");
    expect(accountKey("eve", "Owner")).toBe("acct:other");
  });
});
