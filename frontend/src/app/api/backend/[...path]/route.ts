import { request as requestHttp } from "node:http";
import { request as requestHttps } from "node:https";
import { Readable } from "node:stream";
import type { ReadableStream as NodeReadableStream } from "node:stream/web";
import { type NextRequest, NextResponse } from "next/server";
import { ownerAccess } from "@/lib/auth/ownerAccess";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

type Context = { params: Promise<{ path: string[] }> };
const responseHeaders = ["content-type", "content-disposition", "retry-after", "www-authenticate"];
const backendTimeoutMs = 7_200_000;

async function forward(request: NextRequest, context: Context) {
  const access = await ownerAccess(request);
  if (access === "unconfigured") {
    return NextResponse.json({ detail: "Owner authentication is not configured." }, { status: 503 });
  }
  if (access === "unauthenticated") {
    return NextResponse.json({ detail: "Not authenticated" }, { status: 401 });
  }

  const origin = request.headers.get("origin");
  if (origin && request.method !== "GET" && request.method !== "HEAD") {
    const host = request.headers.get("host");
    const expected = `${request.nextUrl.protocol}//${host ?? request.nextUrl.host}`;
    if (origin !== expected) return NextResponse.json({ detail: "Origin rejected." }, { status: 403 });
  }

  const { path } = await context.params;
  if (!path?.length || path.some((part) => !/^[\w.-]+$/.test(part) || part === "." || part === "..")) {
    return NextResponse.json({ detail: "Invalid API path." }, { status: 400 });
  }

  const appKey = process.env.APP_API_KEY;
  if (!appKey && !(process.env.NODE_ENV !== "production" && process.env.ALLOW_INSECURE_DEV_AUTH === "true")) {
    return NextResponse.json({ detail: "The backend app key is not configured." }, { status: 503 });
  }

  const originUrl = new URL(process.env.BACKEND_API_URL || "http://127.0.0.1:8000");
  const url = new URL(`/api/v1/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`, originUrl);
  const send = url.protocol === "https:" ? requestHttps : requestHttp;
  const headers = new Headers();
  for (const name of ["accept", "content-type", "content-length"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  if (appKey) headers.set("x-app-api-key", appKey);

  try {
    return await new Promise<NextResponse>((resolve, reject) => {
      const outgoing = send(url, {
        method: request.method,
        headers: Object.fromEntries(headers),
        signal: request.signal,
        timeout: backendTimeoutMs,
      }, (response) => {
        const headers = new Headers({ "cache-control": "no-store" });
        for (const name of responseHeaders) {
          const value = response.headers[name];
          if (typeof value === "string") headers.set(name, value);
        }
        const status = response.statusCode ?? 502;
        const hasBody = request.method !== "HEAD" && ![204, 205, 304].includes(status);
        if (!hasBody) response.resume();
        resolve(new NextResponse(hasBody ? Readable.toWeb(response) as ReadableStream : null, { status, headers }));
      });
      outgoing.once("error", reject);
      outgoing.once("timeout", () => outgoing.destroy(new Error("Backend request timed out")));
      if (request.body) {
        const stream = Readable.fromWeb(request.body as NodeReadableStream<Uint8Array>);
        stream.once("error", (error) => outgoing.destroy(error));
        outgoing.once("close", () => stream.destroy());
        stream.pipe(outgoing);
      } else {
        outgoing.end();
      }
    });
  } catch {
    return NextResponse.json({ detail: "The backend could not complete the request." }, { status: 502 });
  }
}

export { forward as GET, forward as HEAD, forward as POST, forward as PATCH, forward as PUT, forward as DELETE };
