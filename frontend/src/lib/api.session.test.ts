import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

describe("api client session expiry", () => {
  const assign = vi.fn();
  beforeEach(() => {
    vi.resetModules();
    process.env.NEXT_PUBLIC_API_URL = "/api/backend";
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { pathname: "/poster", search: "?x=1", assign },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "Not authenticated" }), { status: 401, headers: { "content-type": "application/json" } }),
    ));
  });
  afterEach(() => { vi.unstubAllGlobals(); assign.mockReset(); });

  it("sends the user to sign in and throws an honest message on a proxy 401", async () => {
    const { api } = await import("./api");
    await expect(api.campaigns.list()).rejects.toThrow(/session has expired/i);
    expect(assign).toHaveBeenCalledWith("/login?next=%2Fposter%3Fx%3D1");
  });
});
