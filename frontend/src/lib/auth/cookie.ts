/**
 * Session cookie policy. No Node-only imports: safe anywhere.
 *
 * Secure cookies: always on in production. Browsers also accept a Secure cookie
 * on http://localhost (Chrome, Firefox) but NOT on a plain-HTTP LAN address or
 * in Safari, where login would appear to loop. SESSION_COOKIE_SECURE lets a
 * deliberate plain-HTTP deployment opt out; production should terminate TLS in
 * front of the app instead.
 */
import { SESSION_TTL_SECONDS } from "./session";

const MIN_TTL = 5 * 60;
const MAX_TTL = 30 * 24 * 60 * 60;

export function sessionTtlSeconds(raw: string | undefined): number {
  const n = Number.parseInt(raw ?? "", 10);
  if (!Number.isFinite(n)) return SESSION_TTL_SECONDS;
  return Math.min(MAX_TTL, Math.max(MIN_TTL, n));
}

export function cookieSecure(env: { SESSION_COOKIE_SECURE?: string; NODE_ENV?: string }): boolean {
  const setting = (env.SESSION_COOKIE_SECURE ?? "auto").trim().toLowerCase();
  if (setting === "true") return true;
  if (setting === "false") return false;
  return env.NODE_ENV === "production";
}

export function sessionCookieOptions(
  env: { SESSION_COOKIE_SECURE?: string; NODE_ENV?: string },
  maxAge: number,
) {
  return {
    httpOnly: true,
    sameSite: "lax" as const,
    secure: cookieSecure(env),
    path: "/",
    maxAge,
  };
}
