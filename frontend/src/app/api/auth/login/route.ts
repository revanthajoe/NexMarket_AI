import { NextRequest, NextResponse } from "next/server";

import { getClientIp, parseTrustedProxies } from "@/lib/auth/clientIp";
import { sessionCookieOptions, sessionTtlSeconds } from "@/lib/auth/cookie";
import { attemptLogin } from "@/lib/auth/loginFlow";
import { SESSION_COOKIE } from "@/lib/auth/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  let body: { username?: unknown; password?: unknown } = {};
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }

  const ttl = sessionTtlSeconds(process.env.SESSION_TTL_SECONDS);
  const outcome = await attemptLogin(
    {
      username: typeof body.username === "string" ? body.username : "",
      password: typeof body.password === "string" ? body.password : "",
      // Only an address added by a trusted proxy hop is used; see lib/auth/clientIp.ts.
      clientIp: getClientIp(request.headers, parseTrustedProxies(process.env.TRUSTED_PROXY_COUNT)),
    },
    {
      ADMIN_USERNAME: process.env.ADMIN_USERNAME,
      ADMIN_PASSWORD_HASH: process.env.ADMIN_PASSWORD_HASH,
      SESSION_SECRET: process.env.SESSION_SECRET,
      APP_API_KEY: process.env.APP_API_KEY,
      BACKEND_API_URL: process.env.BACKEND_API_URL,
    },
    ttl,
  );

  if (outcome.status !== 200) {
    return NextResponse.json(
      { detail: outcome.detail },
      {
        status: outcome.status,
        headers: outcome.retryAfter ? { "Retry-After": String(outcome.retryAfter) } : undefined,
      },
    );
  }

  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, outcome.token, sessionCookieOptions(process.env, ttl));
  return response;
}
