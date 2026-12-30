import { NextRequest, NextResponse } from "next/server";

import { ownerAccess } from "@/lib/auth/ownerAccess";

export async function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (pathname === "/login" || pathname === "/login/") return NextResponse.next();

  const access = await ownerAccess(request);
  if (access === "unconfigured") {
    return new NextResponse("Run scripts/setup-owner.ps1 to configure the NexMarket owner.", { status: 503 });
  }
  if (access === "unauthenticated") {
    // Next may fill X-Forwarded-Host from its listening address in development.
    // Use Host first so a loopback request never changes origins during login.
    const host = request.headers.get("host") ?? request.headers.get("x-forwarded-host");
    const proto = request.headers.get("x-forwarded-proto") ?? request.nextUrl.protocol.replace(":", "");
    const login = new URL("/login", host ? `${proto}://${host}` : request.url);
    if (pathname !== "/") login.searchParams.set("next", `${pathname}${search}`);
    return NextResponse.redirect(login);
  }

  return NextResponse.next();
}

export const config = {
  // Everything except Next internals and static assets.
  matcher: ["/((?!api(?:/|$)|_next/static|_next/image|favicon.svg|favicon.ico).*)"],
};
