/**
 * Client address from X-Forwarded-For with an explicit trust boundary.
 *
 * `X-Forwarded-For` is a list the client can pre-fill with anything. Each trusted
 * reverse proxy appends the address it saw to the END of the list, so the only
 * entries that can be believed are the last `trustedProxies` ones, and the real
 * client is the entry that the OUTERMOST trusted proxy appended:
 *
 *   header "spoofed, 203.0.113.9"  with 1 trusted proxy  ->  203.0.113.9
 *   header "spoofed, 203.0.113.9, 10.0.0.2" with 2        ->  203.0.113.9
 *
 * With `trustedProxies` = 0 (the default: no proxy in front) the header is
 * ignored entirely and no client address is available.
 */
import { isIP } from "node:net";

export function parseTrustedProxies(raw: string | undefined): number {
  const n = Number.parseInt(raw ?? "", 10);
  if (!Number.isFinite(n) || n < 0) return 0;
  return Math.min(n, 10);
}

export function getClientIp(
  headers: { get(name: string): string | null },
  trustedProxies: number,
): string | null {
  if (trustedProxies <= 0) return null;
  const header = headers.get("x-forwarded-for");
  if (!header) return null;
  const entries = header.split(",").map((part) => part.trim()).filter(Boolean);
  if (entries.length < trustedProxies) return null; // fewer hops than we trust: malformed
  const candidate = entries[entries.length - trustedProxies];
  return isIP(candidate) ? candidate : null;
}
