#!/usr/bin/env node
/**
 * Print an ADMIN_PASSWORD_HASH value for the single-owner login.
 *
 *   node scripts/hash-password.mjs 'my password'
 *
 * Format `scrypt$<salt hex>$<hash hex>` — must match src/lib/auth/password.ts.
 * Or pass it on stdin to keep it out of your shell history:
 *   echo 'my password' | node scripts/hash-password.mjs
 */
import { randomBytes, scryptSync } from "node:crypto";
import { createInterface } from "node:readline";

async function readPassword() {
  if (process.argv[2]) return process.argv[2];
  const rl = createInterface({ input: process.stdin });
  for await (const line of rl) {
    rl.close();
    return line;
  }
  return "";
}

const password = await readPassword();
if (!password) {
  console.error("Provide a password as an argument or on stdin.");
  process.exit(1);
}
const salt = randomBytes(16);
const hash = scryptSync(password, salt, 64);
console.log(`scrypt$${salt.toString("hex")}$${hash.toString("hex")}`);
