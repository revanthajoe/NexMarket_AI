import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("react-hot-toast", () => ({ default: Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() }) }));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getApiOrigin: () => "http://127.0.0.1:8020",
    api: {
      campaigns: { list: vi.fn() },
      brandKit: { get: vi.fn().mockRejectedValue(new Error("no kit")) },
      posters: { getByCampaign: vi.fn(), getEvaluations: vi.fn().mockResolvedValue([]) },
    },
  };
});

import { api } from "@/lib/api";
import PosterGalleryPage from "./page";

const campaign = { id: "c1", name: "Camp One" } as never;
const poster = {
  id: "p1", campaign_id: "c1", image_url: "http://localhost:8000/static/posters/a.png",
  provider: "local", variation_index: 0, version: 1, created_at: "2026-12-01T10:00:00",
  prompt_used: "seeded poster",
} as never;

describe("PosterGalleryPage", () => {
  it("opens the lightbox with the same normalised URL the thumbnail uses", async () => {
    vi.mocked(api.campaigns.list).mockResolvedValue([campaign]);
    vi.mocked(api.posters.getByCampaign).mockResolvedValue([poster]);
    render(<PosterGalleryPage />);
    const thumb = await screen.findByAltText("seeded poster");
    expect((thumb as HTMLImageElement).src).toBe("http://127.0.0.1:8020/static/posters/a.png");
    fireEvent.click(thumb);
    const full = screen.getByAltText("Full resolution") as HTMLImageElement;
    expect(full.src).toBe("http://127.0.0.1:8020/static/posters/a.png");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByAltText("Full resolution")).toBeNull();
  });

  it("reports a failed campaign list instead of 'No campaigns available'", async () => {
    vi.mocked(api.campaigns.list).mockRejectedValue(new Error("Internal Server Error"));
    render(<PosterGalleryPage />);
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByRole("alert").textContent).toContain("Internal Server Error");
    expect(screen.queryByText(/No campaigns available/)).toBeNull();
  });
});
