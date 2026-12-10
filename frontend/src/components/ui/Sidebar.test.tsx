import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/poster" }));
vi.mock("next-themes", () => ({ useTheme: () => ({ theme: "light", setTheme: vi.fn() }) }));

import { Sidebar, isActive } from "./Sidebar";

describe("Sidebar mobile drawer", () => {
  it("is closed by default on small screens and toggles from the menu button", () => {
    render(<Sidebar />);
    const toggle = screen.getByRole("button", { name: "Open navigation" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.getElementById("app-sidebar")?.className).toContain("max-md:invisible");
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Close navigation" }).getAttribute("aria-expanded")).toBe("true");
    expect(document.getElementById("app-sidebar")?.className).not.toContain("max-md:invisible");
  });
});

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
