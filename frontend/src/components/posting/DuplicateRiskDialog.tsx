"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";

interface Props {
  platform: string;
  detail: string;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** Explicit acknowledgement before re-sending a post whose delivery could not be confirmed. */
export function DuplicateRiskDialog({ platform, detail, pending, onConfirm, onCancel }: Props) {
  const [understood, setUnderstood] = useState(false);
  useEffect(() => setUnderstood(false), [platform, detail]);

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="duplicate-risk-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4"
    >
      <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl">
        <div className="flex items-start gap-3">
          <AlertTriangle className="mt-0.5 flex-shrink-0 text-amber-500" size={20} />
          <div>
            <h2 id="duplicate-risk-title" className="text-base font-semibold text-slate-900">
              This {platform} post may already be live
            </h2>
            <p className="mt-2 text-sm text-slate-600">
              The platform may have accepted this post even though NexMarket did not receive a confirmation.
              Sending it again can publish a duplicate. Check {platform} first.
            </p>
            <p className="mt-2 rounded-lg bg-slate-50 p-2 text-xs text-slate-500">{detail}</p>
          </div>
        </div>

        <label className="mt-4 flex items-start gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={understood}
            disabled={pending}
            onChange={(event) => setUnderstood(event.target.checked)}
          />
          <span>I checked the platform and understand this may create a duplicate post.</span>
        </label>

        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            disabled={pending}
            className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={!understood || pending}
            className="flex items-center gap-2 rounded-lg bg-amber-600 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
          >
            {pending && <Loader2 size={14} className="animate-spin" />}
            Retry anyway
          </button>
        </div>
      </div>
    </div>
  );
}
