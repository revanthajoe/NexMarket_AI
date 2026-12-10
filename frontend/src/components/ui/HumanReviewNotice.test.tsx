import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { HumanReviewNotice } from "./HumanReviewNotice";
import { PublishReviewDialog } from "@/components/posting/PublishReviewDialog";
import { humanReview, languageLabel } from "@/lib/humanReview";

describe("humanReview language logic", () => {
  it("never flags English", () => {
    expect(humanReview({ language: "en" }).needed).toBe(false);
    expect(humanReview({ language: "EN-IN" }).needed).toBe(false);
    expect(humanReview({ language: "en", needsReview: true }).needed).toBe(false);
    expect(humanReview({ texts: ["Fresh deals today"] }).needed).toBe(false);
  });
  it("flags hi/ta/te and other languages", () => {
    for (const l of ["hi", "ta", "te", "mr", "es", "fr"]) expect(humanReview({ language: l }).needed).toBe(true);
  });
  it("uses the server flag, then script detection, when the language is unknown", () => {
    expect(humanReview({ needsReview: true }).needed).toBe(true);
    expect(humanReview({ needsReview: false, texts: ["नमस्ते"] }).needed).toBe(false);
    expect(humanReview({ texts: ["", null, "ताज़ा ऑफ़र"] }).needed).toBe(true);
    expect(humanReview({ texts: ["வணக்கம்"] }).needed).toBe(true);
  });
  it("names languages", () => {
    expect(languageLabel("hi")).toBe("Hindi");
    expect(languageLabel("ta")).toBe("Tamil");
  });
});

describe("HumanReviewNotice", () => {
  it("renders nothing for English", () => {
    const { container } = render(<HumanReviewNotice language="en" />);
    expect(container.firstChild).toBeNull();
  });
  it("names the language and asks for a fluent reader", () => {
    render(<HumanReviewNotice language="hi" />);
    expect(screen.getByRole("note").textContent).toMatch(/Machine-written copy in Hindi/);
    expect(screen.getByRole("note").textContent).toMatch(/fluent reader review it before publishing/);
  });
});

describe("PublishReviewDialog", () => {
  it("keeps Confirm disabled until the review checkbox is ticked", () => {
    const onConfirm = vi.fn();
    render(<PublishReviewDialog platform="instagram" language="ta" pending={false} onConfirm={onConfirm} onCancel={() => {}} />);
    expect(screen.getByText(/Machine-written copy in Tamil/)).toBeTruthy();
    const confirm = screen.getByRole("button", { name: /confirm/i }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    fireEvent.click(confirm);
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
  it("Cancel works without acknowledging", () => {
    const onCancel = vi.fn();
    render(<PublishReviewDialog platform="instagram" language="hi" pending={false} onConfirm={() => {}} onCancel={onCancel} />);
    fireEvent.click(screen.getByRole("button", { name: /cancel/i }));
    expect(onCancel).toHaveBeenCalled();
  });
});
