import type { NextRequest } from "next/server";
import { SESSION_COOKIE, isStrongSecret, verifySessionToken } from "@/lib/auth/session";

export async function ownerAccess(request: NextRequest) {
  const { ADMIN_USERNAME, ADMIN_PASSWORD_HASH, SESSION_SECRET } = process.env;
  if (!ADMIN_USERNAME || !ADMIN_PASSWORD_HASH || !isStrongSecret(SESSION_SECRET)) {
    if (process.env.NODE_ENV !== "production" && process.env.ALLOW_INSECURE_DEV_AUTH === "true") {
      return "allowed";
    }
    return "unconfigured";
  }
  const session = await verifySessionToken(request.cookies.get(SESSION_COOKIE)?.value, SESSION_SECRET);
  return session?.sub === ADMIN_USERNAME ? "allowed" : "unauthenticated";
}
