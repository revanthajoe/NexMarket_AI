/**
 * Owner-login decision logic (Node runtime), kept free of Next.js types so it
 * can be unit tested.
 *
 * Lockout state lives in the backend database (see backend/app/services/
 * auth_attempts.py), so it survives restarts and is shared by every frontend
 * instance. If the backend cannot be reached the login FAILS CLOSED (503):
 * without the counters we cannot enforce the lockout.
 */
import { createHash } from "node:crypto";

import { safeEqual, verifyPassword } from "./password";
import { createSessionToken, isStrongSecret } from "./session";

export interface LoginEnv {
  ADMIN_USERNAME?: string;
  ADMIN_PASSWORD_HASH?: string;
  SESSION_SECRET?: string;
  APP_API_KEY?: string;
  BACKEND_API_URL?: string;
}

export type LoginOutcome =
  | { status: 200; token: string }
  | { status: 400 | 401 | 429 | 503; detail: string; retryAfter?: number };

interface AttemptStatus {
  locked: boolean;
  retry_after: number;
}

class BackendUnavailable extends Error {}

export function accountKey(supplied: string, configured: string): string {
  const normalised = supplied.trim().toLowerCase();
  // Only the configured account gets its own row; every other name shares one,
  // so an attacker cannot create unbounded rows by guessing usernames.
  if (safeEqual(normalised, configured.trim().toLowerCase())) {
    return `acct:${createHash("sha256").update(normalised).digest("hex").slice(0, 32)}`;
  }
  return "acct:other";
}

async function backendCall(
  action: "check" | "failure" | "success",
  keys: string[],
  env: LoginEnv,
  fetchImpl: typeof fetch,
): Promise<AttemptStatus> {
  const base = (env.BACKEND_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
  let response: Response;
  try {
    response = await fetchImpl(`${base}/api/v1/auth/attempts/${action}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(env.APP_API_KEY ? { "X-App-API-Key": env.APP_API_KEY } : {}),
      },
      body: JSON.stringify({ keys }),
      signal: AbortSignal.timeout(5000),
    });
  } catch {
    throw new BackendUnavailable("backend unreachable");
  }
  if (!response.ok) throw new BackendUnavailable(`backend answered ${response.status}`);
  return (await response.json()) as AttemptStatus;
}

export async function attemptLogin(
  input: { username: string; password: string; clientIp: string | null },
  env: LoginEnv,
  ttlSeconds: number,
  deps: { fetchImpl?: typeof fetch; delay?: (ms: number) => Promise<void> } = {},
): Promise<LoginOutcome> {
  const fetchImpl = deps.fetchImpl ?? fetch;
  const delay = deps.delay ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));

  const { ADMIN_USERNAME, ADMIN_PASSWORD_HASH, SESSION_SECRET } = env;
  if (!ADMIN_USERNAME || !ADMIN_PASSWORD_HASH || !isStrongSecret(SESSION_SECRET)) {
    return { status: 503, detail: "Authentication is not configured on this server." };
  }

  const keys = [accountKey(input.username, ADMIN_USERNAME), "global"];
  if (input.clientIp) keys.push(`ip:${input.clientIp}`);

  const tooMany = (retryAfter: number): LoginOutcome => ({
    status: 429,
    detail: "Too many failed attempts. Try again later.",
    retryAfter,
  });
  const unavailable: LoginOutcome = {
    status: 503,
    detail: "Sign-in is temporarily unavailable. Try again shortly.",
  };

  try {
    const before = await backendCall("check", keys, env, fetchImpl);
    if (before.locked) return tooMany(before.retry_after);

    // Always run both checks so a wrong username costs the same as a wrong password.
    const userOk = safeEqual(input.username, ADMIN_USERNAME);
    const passwordOk = verifyPassword(input.password, ADMIN_PASSWORD_HASH);

    if (!(userOk && passwordOk)) {
      const after = await backendCall("failure", keys, env, fetchImpl);
      if (after.locked) return tooMany(after.retry_after);
      await delay(300);
      return { status: 401, detail: "Invalid username or password." };
    }
  } catch (error) {
    if (error instanceof BackendUnavailable) return unavailable;
    throw error;
  }

  // Credentials are valid. Clearing the counters is best effort: failing to do
  // so must not turn a correct login into an error.
  await backendCall("success", keys, env, fetchImpl).catch(() => undefined);

  const token = await createSessionToken(ADMIN_USERNAME, SESSION_SECRET, ttlSeconds);
  return { status: 200, token };
}
