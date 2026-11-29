import { describe, expect, it } from "vitest";

import { isActive } from "./Sidebar";

describe("isActive", () => {
  it("highlights only the most specific entry", () => {
    expect(isActive("/campaign/new", "/campaign/new")).toBe(true);
    expect(isActive("/campaign/new", "/campaign")).toBe(false);
  });

  it("still highlights the parent for detail pages and the exact page", () => {
    expect(isActive("/campaign", "/campaign")).toBe(true);
    expect(isActive("/campaign/9f7b", "/campaign")).toBe(true);
    expect(isActive("/campaign/9f7b", "/campaign/new")).toBe(false);
  });

  it("matches the dashboard only on the root path", () => {
    expect(isActive("/", "/")).toBe(true);
    expect(isActive("/poster", "/")).toBe(false);
  });
});
