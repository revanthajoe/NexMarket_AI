import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DuplicateRiskDialog } from "./DuplicateRiskDialog";

function setup(pending = false) {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  render(
    <DuplicateRiskDialog
      platform="instagram"
      detail="Delivery unconfirmed: check the platform"
      pending={pending}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />,
  );
  return { onConfirm, onCancel };
}

describe("DuplicateRiskDialog", () => {
  it("explains the risk and names the platform", () => {
    setup();
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    expect(screen.getByText(/instagram post may already be live/i)).toBeTruthy();
    expect(screen.getByText(/can publish a duplicate/i)).toBeTruthy();
    expect(screen.getByText(/delivery unconfirmed/i)).toBeTruthy();
  });

  it("keeps Retry anyway disabled until the user ticks the acknowledgement", () => {
    const { onConfirm } = setup();
    const button = screen.getByRole("button", { name: /retry anyway/i }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(onConfirm).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("checkbox"));
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("cancel never confirms", () => {
    const { onConfirm, onCancel } = setup();
    fireEvent.click(screen.getByRole("button", { name: /cancel/i }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("blocks everything while the retry is in flight, so a repeat click cannot resend", () => {
    const { onConfirm, onCancel } = setup(true);
    expect((screen.getByRole("checkbox") as HTMLInputElement).disabled).toBe(true);
    const retry = screen.getByRole("button", { name: /retry anyway/i }) as HTMLButtonElement;
    const cancel = screen.getByRole("button", { name: /cancel/i }) as HTMLButtonElement;
    expect(retry.disabled).toBe(true);
    expect(cancel.disabled).toBe(true);
    fireEvent.click(retry);
    fireEvent.click(cancel);
    expect(onConfirm).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
  });
});
