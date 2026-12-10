import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({
  api: { campaigns: { list: vi.fn() } },
}));

import { api } from "@/lib/api";
import { RecentCampaigns } from "./RecentCampaigns";

describe("RecentCampaigns", () => {
  it("says the list could not be loaded instead of claiming there are no campaigns", async () => {
    vi.mocked(api.campaigns.list).mockRejectedValue(new Error("Internal Server Error"));
    render(<RecentCampaigns />);
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByRole("alert").textContent).toContain("Internal Server Error");
    expect(screen.queryByText(/no campaigns found/i)).toBeNull();
  });

  it("still shows the real empty state for an empty list", async () => {
    vi.mocked(api.campaigns.list).mockResolvedValue([]);
    render(<RecentCampaigns />);
    await waitFor(() => expect(screen.getByText(/no campaigns found/i)).toBeTruthy());
  });
});
