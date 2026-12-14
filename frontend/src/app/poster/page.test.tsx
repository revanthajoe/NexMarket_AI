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
      posters: {
        getByCampaign: vi.fn(), getEvaluations: vi.fn().mockResolvedValue([]),
        generate: vi.fn(), regenerate: vi.fn(),
      },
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

  it("sends the latest format, platform and edited copy when generating", async () => {
    vi.mocked(api.campaigns.list).mockResolvedValue([campaign]);
    vi.mocked(api.posters.getByCampaign).mockResolvedValue([]);
    vi.mocked(api.posters.generate).mockResolvedValue([]);
    render(<PosterGalleryPage />);
    await screen.findByText("Camp One");
    fireEvent.change(screen.getByLabelText("Poster platform"), { target: { value: "telegram" } });
    fireEvent.change(screen.getByLabelText("Poster format"), { target: { value: "story" } });
    fireEvent.change(screen.getByLabelText("Poster format"), { target: { value: "landscape" } });
    fireEvent.click(screen.getByText("Customize poster copy"));
    fireEvent.change(screen.getByLabelText("Subheadline"), { target: { value: "Earlier copy" } });
    fireEvent.change(screen.getByLabelText("Subheadline"), { target: { value: "Latest copy" } });
    fireEvent.click(screen.getByRole("button", { name: "Generate New Visual" }));
    await waitFor(() => expect(api.posters.generate).toHaveBeenCalledWith(
      "c1", 1, "en", "landscape", { subheadline: "Latest copy" }, "telegram",
    ));
  });

  it("sends only changed copy when revising a poster", async () => {
    const local = {
      ...(poster as object),
      provider: "local-sdxl-designed",
      creative_copy: { headline: "Old headline", cta: "Buy now" },
    } as typeof poster;
    vi.mocked(api.campaigns.list).mockResolvedValue([campaign]);
    vi.mocked(api.posters.getByCampaign).mockResolvedValue([local]);
    vi.mocked(api.posters.regenerate).mockResolvedValue({
      ...(local as object), id: "p2",
    } as typeof poster);
    render(<PosterGalleryPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Revise poster" }));
    const ctaFields = screen.getAllByLabelText("CTA");
    fireEvent.change(ctaFields[ctaFields.length - 1], { target: { value: "Shop the offer" } });
    fireEvent.click(screen.getByRole("button", { name: "Save revision" }));
    await waitFor(() => expect(api.posters.regenerate).toHaveBeenCalledWith("p1", { cta: "Shop the offer" }));
  });
});
