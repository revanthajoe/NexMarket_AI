"use client";

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { HumanReviewNotice } from "@/components/ui/HumanReviewNotice";

interface Props {
  platform: string;
  language: string;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** Extra acknowledgement before sending non-English AI copy. The owner decides; the server does not block. */
export function PublishReviewDialog({ platform, language, pending, onConfirm, onCancel }: Props) {
  const [reviewed, setReviewed] = useState(false);
  useEffect(() => setReviewed(false), [platform, language]);

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="publish-review-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
    >
      <div className="w-full max-w-md rounded-xl bg-panel p-6 shadow-lg border border-line">
        <h2 id="publish-review-title" className="text-base font-semibold text-slate-900">
          Send this {platform} post?
        </h2>
        <HumanReviewNotice language={language} className="mt-3" />
        <label className="mt-4 flex items-start gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={reviewed}
            disabled={pending}
            onChange={(event) => setReviewed(event.target.checked)}
          />
          <span>A fluent reader has reviewed this copy, or I accept publishing it unreviewed.</span>
        </label>
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" onClick={onCancel} disabled={pending} className="btn-secondary px-4 py-2 text-sm disabled:opacity-50">
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={!reviewed || pending}
            className="flex items-center gap-2 rounded-lg bg-amber-700 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-800 disabled:opacity-50"
          >
            {pending && <Loader2 size={14} className="animate-spin" />}
            Confirm
          </button>
        </div>
      </div>
    </div>
  );
}
