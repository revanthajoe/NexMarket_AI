import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { PostingTab, AdCopyTab } from "./CampaignTabs";
import type { SocialPost, AdCopy } from "@/lib/api";

// AdCopyTab's mount effect calls api.brandKit.get(campaignId), which goes
// through the real fetch-based api client. Reject it so the effect's own
// .catch() swallows it silently, exactly like a campaign with no brand kit yet.
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("no backend in tests")));
});

function makePost(overrides: Partial<SocialPost> = {}): SocialPost {
  return {
    id: "post-1",
    campaign_id: "c1",
    platform: "instagram",
    status: "posted",
    retry_count: 0,
    is_mock: false,
    created_at: new Date().toISOString(),
    ...overrides,
  };
}

function makeAdCopy(overrides: Partial<AdCopy> = {}): AdCopy {
  return {
    id: "copy-1",
    campaign_id: "c1",
    platform: "instagram",
    body: "Great product, get yours today!",
    cta_variants: [],
    hashtags: [],
    created_at: new Date().toISOString(),
    ...overrides,
  };
}

describe("PostingTab", () => {
  it("renders a checkbox for every supported platform, instagram checked by default", () => {
    render(
      <PostingTab posts={[]} campaignId="c1" copies={[]} posters={[]} selectedPosterId={null} onPost={vi.fn()} loading={false} />
    );
    for (const label of ["Instagram", "Facebook", "Telegram", "Whatsapp"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    const checkboxes = screen.getAllByRole("checkbox") as HTMLInputElement[];
    expect(checkboxes.filter(c => c.checked)).toHaveLength(1);
    expect(screen.getByText("Instagram").closest("label")?.querySelector("input")).toHaveProperty("checked", true);
  });

  it("calls onPost with every selected platform when Post Now is clicked", () => {
    const onPost = vi.fn();
    render(
      <PostingTab posts={[]} campaignId="c1" copies={[]} posters={[]} selectedPosterId="poster-v2" onPost={onPost} loading={false} />
    );
    fireEvent.click(screen.getByText("Telegram"));
    fireEvent.click(screen.getByText(/Post Now/));
    // Publishing needs an explicit confirmation (live mode posts publicly).
    expect(onPost).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Confirm"));
    expect(onPost).toHaveBeenCalledTimes(1);
    const [platforms] = onPost.mock.calls[0];
    expect(platforms).toEqual(expect.arrayContaining(["instagram", "telegram"]));
    expect(platforms).toHaveLength(2);
  });

  it("disables Post Now once every platform is deselected", () => {
    render(
      <PostingTab posts={[]} campaignId="c1" copies={[]} posters={[]} selectedPosterId={null} onPost={vi.fn()} loading={false} />
    );
    fireEvent.click(screen.getByText("Instagram")); // deselect the only checked platform
    expect(screen.getByText(/Post Now/).closest("button")).toBeDisabled();
  });

  it("renders each post's status independently — one platform's failure doesn't hide another's success", () => {
    const posts = [
      makePost({ id: "p1", platform: "instagram", status: "posted" }),
      makePost({ id: "p2", platform: "telegram", status: "failed" }),
    ];
    render(
      <PostingTab posts={posts} campaignId="c1" copies={[]} posters={[]} selectedPosterId={null} onPost={vi.fn()} loading={false} />
    );
    expect(screen.getByText("instagram")).toBeInTheDocument();
    expect(screen.getByText("telegram")).toBeInTheDocument();
    expect(screen.getByText("posted")).toBeInTheDocument();
    expect(screen.getByText("failed")).toBeInTheDocument();
  });

  it("shows a mock badge for posts made in mock mode", () => {
    const posts = [makePost({ is_mock: true })];
    render(
      <PostingTab posts={posts} campaignId="c1" copies={[]} posters={[]} selectedPosterId={null} onPost={vi.fn()} loading={false} />
    );
    expect(screen.getByText(/mock/i)).toBeInTheDocument();
  });

  it("publishes the selected poster version", () => {
    const onPost = vi.fn();
    render(
      <PostingTab posts={[]} campaignId="c1" copies={[]} posters={[]}
        selectedPosterId="poster-v2" onPost={onPost} loading={false} />
    );
    fireEvent.click(screen.getByText(/Post Now/));
    fireEvent.click(screen.getByText("Confirm"));
    expect(onPost).toHaveBeenCalledWith(["instagram"], undefined, "poster-v2", undefined);
  });

  it("allows text-only posting without a poster", () => {
    const onPost = vi.fn();
    render(
      <PostingTab posts={[]} campaignId="c1" copies={[]} posters={[]}
        selectedPosterId={null} onPost={onPost} loading={false} />
    );
    const button = screen.getByText(/Post Now/).closest("button");
    expect(button).not.toBeDisabled();
    fireEvent.click(button!);
    fireEvent.click(screen.getByText("Confirm"));
    expect(onPost).toHaveBeenCalledWith(["instagram"], undefined, undefined, undefined);
  });
});

describe("AdCopyTab", () => {
  it("shows the fallback badge when the selected copy failed generation", () => {
    const copies = [makeAdCopy({ fallback: true })];
    render(<AdCopyTab copies={copies} campaignId="c1" onGenerate={vi.fn()} loading={false} />);
    expect(screen.getByText(/fallback/i)).toBeInTheDocument();
  });

  it("does not show the fallback badge for a real generation result", () => {
    const copies = [makeAdCopy({ fallback: false })];
    render(<AdCopyTab copies={copies} campaignId="c1" onGenerate={vi.fn()} loading={false} />);
    expect(screen.queryByText("fallback")).not.toBeInTheDocument();
  });
});

describe("PostingTab queued rows", () => {
  it("does not label a scheduled row LIVE before it has been sent", () => {
    const posts = [makePost({ id: "s1", status: "scheduled", is_mock: false, scheduled_at: "2026-12-05T15:30:00" })];
    render(
      <PostingTab posts={posts} campaignId="c1" copies={[]} posters={[]} selectedPosterId={null} onPost={vi.fn()} loading={false} />
    );
    expect(screen.getByText("NOT SENT YET")).toBeInTheDocument();
    expect(screen.queryByText("LIVE")).toBeNull();
  });
});

describe("PostingTab publishing choices", () => {
  const copy = (id: string, extra: object) => ({
    id, campaign_id: "c1", platform: "telegram", body: "body " + id, cta_variants: [], hashtags: [],
    created_at: "2026-11-29T10:00:00", ...extra,
  });

  it("defaults to the newest model-written ad copy, not a template", () => {
    const onPost = vi.fn();
    const copies = [
      copy("old", { headline: "Old", created_at: "2026-11-28T10:00:00" }),
      copy("template", { headline: "Template", fallback: true, created_at: "2026-11-30T10:00:00" }),
      copy("new", { headline: "New", created_at: "2026-11-29T10:00:00" }),
    ];
    render(<PostingTab posts={[]} campaignId="c1" copies={copies as never} posters={[]} selectedPosterId={null} onPost={onPost} loading={false} />);
    fireEvent.click(screen.getByText(/Post Now/));
    fireEvent.click(screen.getByText("Confirm"));
    expect(onPost.mock.calls[0][1]).toBe("new");
    expect(onPost.mock.calls[0][3]).toBeUndefined();
  });

  it("cancelling the confirmation posts nothing", () => {
    const onPost = vi.fn();
    render(<PostingTab posts={[]} campaignId="c1" copies={[]} posters={[]} selectedPosterId={null} onPost={onPost} loading={false} />);
    fireEvent.click(screen.getByText(/Post Now/));
    fireEvent.click(screen.getByText("Cancel"));
    expect(onPost).not.toHaveBeenCalled();
  });
});

describe("PostingTab connected platforms", () => {
  it("preselects a connected platform and marks the others as not connected", async () => {
    const { api } = await import("@/lib/api");
    const spy = vi.spyOn(api.posting, "healthCheck").mockResolvedValue({
      instagram: false, facebook: false, telegram: true, whatsapp: false,
    });
    const onPost = vi.fn();
    render(<PostingTab posts={[]} campaignId="c1" copies={[]} posters={[]} selectedPosterId={null} onPost={onPost} loading={false} />);
    expect(await screen.findAllByText("(not connected)")).toHaveLength(3);
    fireEvent.click(screen.getByText(/Post Now/));
    fireEvent.click(screen.getByText("Confirm"));
    expect(onPost.mock.calls[0][0]).toEqual(["telegram"]);
    spy.mockRestore();
  });
});

describe("PostingTab human review of machine-written non-English copy", () => {
  const hindi = () => makeAdCopy({ id: "hi-1", headline: "मधुर भोजन के लिए", body: "संतर्याळी फिल्टर", language: "hi", needs_human_review: true });

  it("needs an extra acknowledgement before Hindi copy can be confirmed", () => {
    const onPost = vi.fn();
    render(<PostingTab posts={[]} campaignId="c1" copies={[hindi()]} posters={[]} selectedPosterId={null} onPost={onPost} loading={false} />);
    fireEvent.click(screen.getByText(/Post Now/));
    expect(screen.getByText(/have a fluent reader review it/i)).toBeInTheDocument();
    const confirm = screen.getByRole("button", { name: "Confirm" });
    expect(confirm).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/fluent reader has reviewed/i));
    expect(confirm).not.toBeDisabled();
    fireEvent.click(confirm);
    expect(onPost).toHaveBeenCalledTimes(1);
  });

  it("asks for nothing extra for English copy", () => {
    render(<PostingTab posts={[]} campaignId="c1" copies={[makeAdCopy({ language: "en" })]} posters={[]} selectedPosterId={null} onPost={vi.fn()} loading={false} />);
    fireEvent.click(screen.getByText(/Post Now/));
    expect(screen.queryByText(/fluent reader/i)).toBeNull();
    expect(screen.getByRole("button", { name: "Confirm" })).not.toBeDisabled();
  });

  it("detects non-Latin script even when the language is unknown", () => {
    render(<PostingTab posts={[]} campaignId="c1" copies={[makeAdCopy({ body: "இது ஒரு விளம்பரம்" })]} posters={[]} selectedPosterId={null} onPost={vi.fn()} loading={false} />);
    fireEvent.click(screen.getByText(/Post Now/));
    expect(screen.getByRole("button", { name: "Confirm" })).toBeDisabled();
  });

  it("shows the notice on the ad copy tab for Hindi copy only", () => {
    const { unmount } = render(<AdCopyTab copies={[hindi()]} campaignId="c1" onGenerate={vi.fn()} loading={false} />);
    expect(screen.getByText(/have a fluent reader review it/i)).toBeInTheDocument();
    unmount();
    render(<AdCopyTab copies={[makeAdCopy({ language: "en" })]} campaignId="c1" onGenerate={vi.fn()} loading={false} />);
    expect(screen.queryByText(/fluent reader/i)).toBeNull();
  });
});
