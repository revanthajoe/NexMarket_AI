// @vitest-environment node
import { describe, expect, it } from "vitest";

import { cookieSecure, sessionCookieOptions, sessionTtlSeconds } from "./cookie";
import { SESSION_TTL_SECONDS } from "./session";

describe("cookieSecure", () => {
  it("auto: Secure in production only", () => {
    expect(cookieSecure({ NODE_ENV: "production" })).toBe(true);
    expect(cookieSecure({ NODE_ENV: "development" })).toBe(false);
    expect(cookieSecure({ NODE_ENV: "production", SESSION_COOKIE_SECURE: "auto" })).toBe(true);
  });

  it("explicit true/false overrides, case-insensitively", () => {
    expect(cookieSecure({ NODE_ENV: "development", SESSION_COOKIE_SECURE: "TRUE" })).toBe(true);
    expect(cookieSecure({ NODE_ENV: "production", SESSION_COOKIE_SECURE: "false" })).toBe(false);
  });

  it("an unrecognised value behaves like auto (never silently insecure in production)", () => {
    expect(cookieSecure({ NODE_ENV: "production", SESSION_COOKIE_SECURE: "nope" })).toBe(true);
  });
});

describe("sessionCookieOptions", () => {
  it("is HttpOnly, SameSite=Lax, site-wide, with the given lifetime", () => {
    expect(sessionCookieOptions({ NODE_ENV: "production" }, 3600)).toEqual({
      httpOnly: true,
      sameSite: "lax",
      secure: true,
      path: "/",
      maxAge: 3600,
    });
  });
});

describe("sessionTtlSeconds", () => {
  it("defaults to 7 days and clamps to 5 minutes .. 30 days", () => {
    expect(sessionTtlSeconds(undefined)).toBe(SESSION_TTL_SECONDS);
    expect(sessionTtlSeconds("garbage")).toBe(SESSION_TTL_SECONDS);
    expect(sessionTtlSeconds("1")).toBe(300);
    expect(sessionTtlSeconds("43200")).toBe(43200);
    expect(sessionTtlSeconds("99999999")).toBe(30 * 24 * 60 * 60);
  });
});
