import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({
  api: { posting: { integrationsStatus: vi.fn(), liveGate: vi.fn() } },
}));

import { api } from "@/lib/api";
import ConnectedAccounts, { describeExpiry } from "./ConnectedAccounts";

const GATE_OFF = { social_mode: "live", live_publishing_enabled: false, auto_publish_live: false, publishing_blocked: "off" } as const;

const STATUS = {
  instagram: {
    configured: true, healthy: true, mode: "live",
    details: {
      account: { id: "1", username: "nexmarket_test" },
      token: { valid: true, expires_at: null, never_expires: true, scopes: ["instagram_content_publish", "pages_manage_posts"] },
      publishing_quota: { used: 3, total: 50 },
    },
  },
  facebook: {
    configured: true, healthy: false, mode: "live",
    details: { account: { id: "2", name: "NexMarket Test Page" }, error: "page lookup: Invalid OAuth access token" },
  },
  telegram: { configured: false, healthy: false, mode: "live" },
  whatsapp: { configured: false, healthy: false, mode: "live" },
} as const;

describe("ConnectedAccounts", () => {
  beforeEach(() => {
    vi.mocked(api.posting.integrationsStatus).mockReset();
    vi.mocked(api.posting.liveGate).mockReset();
  });

  it("shows each platform, the account it reaches, token facts and the Instagram quota", async () => {
    vi.mocked(api.posting.integrationsStatus).mockResolvedValue(STATUS as never);
    vi.mocked(api.posting.liveGate).mockResolvedValue(GATE_OFF as never);
    render(<ConnectedAccounts />);

    const ig = await screen.findByTestId("account-instagram");
    expect(ig.textContent).toContain("@nexmarket_test");
    expect(ig.textContent).toContain("valid, does not expire");
    expect(ig.textContent).toContain("instagram_content_publish");
    expect(ig.textContent).toContain("3 of 50");

    const fb = screen.getByTestId("account-facebook");
    expect(fb.textContent).toContain("NexMarket Test Page");
    expect(fb.textContent).toContain("unhealthy");
    expect(fb.textContent).toContain("Invalid OAuth access token");

    expect(screen.getByTestId("account-telegram").textContent).toContain("not configured");
  });

  it("explains that live mode is switched off on the server", async () => {
    vi.mocked(api.posting.integrationsStatus).mockResolvedValue(STATUS as never);
    vi.mocked(api.posting.liveGate).mockResolvedValue(GATE_OFF as never);
    render(<ConnectedAccounts />);
    await screen.findByTestId("account-instagram");
    expect(screen.getByText(/publishing is switched off on the server/i)).toBeTruthy();
  });

  it("warns when live publishing is on and says mock mode sends nothing", async () => {
    vi.mocked(api.posting.integrationsStatus).mockResolvedValue(STATUS as never);
    vi.mocked(api.posting.liveGate).mockResolvedValue({ ...GATE_OFF, live_publishing_enabled: true } as never);
    const { unmount } = render(<ConnectedAccounts />);
    await screen.findByText(/Live publishing is ON/i);
    unmount();

    vi.mocked(api.posting.liveGate).mockResolvedValue({ ...GATE_OFF, social_mode: "mock" } as never);
    render(<ConnectedAccounts />);
    await screen.findByText(/nothing is sent to any platform/i);
  });

  it("shows a real error with a refresh, not an empty list, when loading fails", async () => {
    vi.mocked(api.posting.integrationsStatus).mockRejectedValue(new Error("Internal Server Error"));
    vi.mocked(api.posting.liveGate).mockResolvedValue(GATE_OFF as never);
    render(<ConnectedAccounts />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Internal Server Error");
    expect(screen.queryByTestId("account-instagram")).toBeNull();

    vi.mocked(api.posting.integrationsStatus).mockResolvedValue(STATUS as never);
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(screen.getByTestId("account-instagram")).toBeTruthy());
  });

  it("never renders anything that looks like an access token", async () => {
    vi.mocked(api.posting.integrationsStatus).mockResolvedValue(STATUS as never);
    vi.mocked(api.posting.liveGate).mockResolvedValue(GATE_OFF as never);
    const { container } = render(<ConnectedAccounts />);
    await screen.findByTestId("account-instagram");
    expect(container.textContent).not.toMatch(/EAA[A-Za-z0-9]{10,}/);
    expect(container.textContent).not.toMatch(/access_token/i);
  });
});

describe("describeExpiry", () => {
  const now = new Date("2026-12-01T00:00:00Z");
  const at = (days: number) => Math.floor(now.getTime() / 1000) + days * 86400;

  it("handles tokens that never expire, are expired, or expire soon or later", () => {
    expect(describeExpiry({ valid: true, expires_at: null, never_expires: true, scopes: [] }, now)).toBe("does not expire");
    expect(describeExpiry({ valid: true, expires_at: at(-2), never_expires: false, scopes: [] }, now)).toBe("expired");
    expect(describeExpiry({ valid: true, expires_at: at(3), never_expires: false, scopes: [] }, now)).toMatch(/3 days left/);
    expect(describeExpiry({ valid: true, expires_at: at(1), never_expires: false, scopes: [] }, now)).toMatch(/1 day left/);
    const later = describeExpiry({ valid: true, expires_at: at(40), never_expires: false, scopes: [] }, now);
    expect(later).toMatch(/^expires /);
    expect(later).not.toMatch(/left/);
  });
});
