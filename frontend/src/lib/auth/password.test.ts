// @vitest-environment node
import { execFileSync } from "node:child_process";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { hashPassword, safeEqual, verifyPassword } from "./password";

describe("password hashing", () => {
  it("verifies the right password and rejects the wrong one", () => {
    const stored = hashPassword("correct horse battery staple");
    expect(stored.startsWith("scrypt$")).toBe(true);
    expect(verifyPassword("correct horse battery staple", stored)).toBe(true);
    expect(verifyPassword("wrong", stored)).toBe(false);
  });

  it("uses a fresh salt each time", () => {
    expect(hashPassword("same")).not.toBe(hashPassword("same"));
  });

  it("rejects missing or malformed stored hashes", () => {
    for (const bad of [undefined, "", "plain", "scrypt$$", "bcrypt$aa$bb", "scrypt$zz$zz"]) {
      expect(verifyPassword("x", bad)).toBe(false);
    }
  });

  it("accepts hashes produced by scripts/hash-password.mjs", () => {
    const script = path.resolve(__dirname, "../../../scripts/hash-password.mjs");
    const stored = execFileSync(process.execPath, [script, "from the script"], { encoding: "utf8" }).trim();
    expect(verifyPassword("from the script", stored)).toBe(true);
    expect(verifyPassword("other", stored)).toBe(false);
  });

  it("safeEqual compares without length leaks", () => {
    expect(safeEqual("owner", "owner")).toBe(true);
    expect(safeEqual("owner", "owne")).toBe(false);
    expect(safeEqual("", "x")).toBe(false);
  });
});
