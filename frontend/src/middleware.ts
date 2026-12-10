import { NextRequest, NextResponse } from "next/server";

import { SESSION_COOKIE, isStrongSecret, verifySessionToken } from "@/lib/auth/session";

/**
 * Owner login + server-side API key injection.
 *
 * 1. Every page and every /api/backend/* call requires a valid signed session
 *    cookie (set by /api/auth/login). Pages redirect to /login; API calls get 401.
 * 2. Only after that check, /api/backend/* requests get the shared app key from
 *    the server-only APP_API_KEY (never NEXT_PUBLIC_*), overwriting anything the
 *    client sent. next.config.js then proxies them to the FastAPI backend.
 *
 * Fail closed: if ADMIN_USERNAME / ADMIN_PASSWORD_HASH / SESSION_SECRET are not
 * configured the app answers 503, unless NODE_ENV is not "production" and
 * ALLOW_INSECURE_DEV_AUTH=true (local development only).
 */

const PUBLIC_PATHS = ["/login", "/api/auth/login", "/api/auth/logout"];

function isPublic(pathname: string): boolean {
  return PUBLIC_PATHS.some((path) => pathname === path || pathname === `${path}/`);
}

function withAppKey(request: NextRequest): NextResponse {
  const headers = new Headers(request.headers);
  const key = process.env.APP_API_KEY;
  if (key) headers.set("X-App-API-Key", key);
  else headers.delete("X-App-API-Key");
  return NextResponse.next({ request: { headers } });
}

export async function middleware(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const isApi = pathname.startsWith("/api/");
  const isBackendProxy = pathname.startsWith("/api/backend/") || pathname === "/api/backend";

  const authConfigured =
    Boolean(process.env.ADMIN_USERNAME) &&
    Boolean(process.env.ADMIN_PASSWORD_HASH) &&
    isStrongSecret(process.env.SESSION_SECRET);
  const insecureDev =
    process.env.NODE_ENV !== "production" && process.env.ALLOW_INSECURE_DEV_AUTH === "true";

  if (!authConfigured) {
    if (insecureDev) return isBackendProxy ? withAppKey(request) : NextResponse.next();
    const detail =
      "Authentication is not configured: set ADMIN_USERNAME, ADMIN_PASSWORD_HASH and SESSION_SECRET.";
    return isApi
      ? NextResponse.json({ detail }, { status: 503 })
      : new NextResponse(detail, { status: 503 });
  }

  if (isPublic(pathname)) return NextResponse.next();

  const session = await verifySessionToken(
    request.cookies.get(SESSION_COOKIE)?.value,
    process.env.SESSION_SECRET,
  );
  if (!session) {
    if (isApi) return NextResponse.json({ detail: "Not authenticated" }, { status: 401 });
    // Next may fill X-Forwarded-Host from its listening address in development.
    // Use Host first so a loopback request never changes origins during login.
    const host = request.headers.get("host") ?? request.headers.get("x-forwarded-host");
    const proto = request.headers.get("x-forwarded-proto") ?? request.nextUrl.protocol.replace(":", "");
    const login = new URL("/login", host ? `${proto}://${host}` : request.url);
    if (pathname !== "/") login.searchParams.set("next", `${pathname}${search}`);
    return NextResponse.redirect(login);
  }

  return isBackendProxy ? withAppKey(request) : NextResponse.next();
}

export const config = {
  // Everything except Next internals and static assets.
  matcher: ["/((?!_next/static|_next/image|favicon.svg|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)"],
};
