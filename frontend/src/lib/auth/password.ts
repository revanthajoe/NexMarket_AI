/**
 * Password hashing for the single-owner login (Node runtime only: route
 * handlers and scripts, never the Edge middleware).
 *
 * Stored format: `scrypt$<salt hex>$<hash hex>` (scrypt N=16384, r=8, p=1, 64-byte key).
 * Keep in sync with scripts/hash-password.mjs (a test checks they agree).
 */
import { createHash, randomBytes, scryptSync, timingSafeEqual } from "node:crypto";

const KEY_LENGTH = 64;

export function hashPassword(password: string): string {
  const salt = randomBytes(16);
  const hash = scryptSync(password, salt, KEY_LENGTH);
  return `scrypt$${salt.toString("hex")}$${hash.toString("hex")}`;
}

export function verifyPassword(password: string, stored: string | undefined): boolean {
  if (!stored) return false;
  // Dotenv loaders can require escaped separators for values supplied via the environment.
  const match = /^scrypt\$([0-9a-f]{32})\$([0-9a-f]{128})$/i.exec(stored.replaceAll("\\$", "$"));
  if (!match) return false;
  const [, saltHex, hashHex] = match;
  const expected = Buffer.from(hashHex, "hex");
  if (expected.length !== KEY_LENGTH) return false;
  const actual = scryptSync(password, Buffer.from(saltHex, "hex"), KEY_LENGTH);
  return timingSafeEqual(actual, expected);
}

/** Constant-time string equality (hashes both sides so lengths do not leak). */
export function safeEqual(a: string, b: string): boolean {
  const ha = createHash("sha256").update(a).digest();
  const hb = createHash("sha256").update(b).digest();
  return timingSafeEqual(ha, hb);
}
