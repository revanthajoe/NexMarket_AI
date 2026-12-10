"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Link2, RefreshCw, ShieldAlert, ShieldCheck, XCircle } from "lucide-react";
import { api, type IntegrationDetails, type IntegrationStatus, type LiveGateStatus } from "@/lib/api";

const PLATFORMS: { id: string; label: string }[] = [
  { id: "instagram", label: "Instagram" },
  { id: "facebook", label: "Facebook" },
  { id: "telegram", label: "Telegram" },
  { id: "whatsapp", label: "WhatsApp" },
];

/** Meta reports `expires_at` as a unix timestamp in seconds; 0 / null means the token does not expire. */
export function describeExpiry(token: NonNullable<IntegrationDetails["token"]>, now: Date = new Date()): string {
  if (token.never_expires || !token.expires_at) return "does not expire";
  const expires = new Date(token.expires_at * 1000);
  const days = Math.ceil((expires.getTime() - now.getTime()) / 86_400_000);
  if (days < 0) return "expired";
  const date = expires.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  return days <= 7 ? `expires ${date} (${days} day${days === 1 ? "" : "s"} left)` : `expires ${date}`;
}

function Badge({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
        ok ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"
      }`}
    >
      {ok ? <CheckCircle2 size={11} /> : <XCircle size={11} />}
      {children}
    </span>
  );
}

function Details({ details }: { details: IntegrationDetails }) {
  const who = details.account?.username ? `@${details.account.username}` : details.account?.name;
  return (
    <dl className="mt-3 grid gap-x-6 gap-y-1.5 text-xs text-slate-600 sm:grid-cols-2">
      {who && (
        <div>
          <dt className="inline text-slate-400">Account: </dt>
          <dd className="inline font-medium text-slate-800">{who}</dd>
        </div>
      )}
      {details.token && (
        <div>
          <dt className="inline text-slate-400">Token: </dt>
          <dd className={`inline font-medium ${details.token.valid ? "text-slate-800" : "text-red-600"}`}>
            {details.token.valid ? "valid" : "invalid"}, {describeExpiry(details.token)}
          </dd>
        </div>
      )}
      {details.token && details.token.scopes.length > 0 && (
        <div className="sm:col-span-2">
          <dt className="inline text-slate-400">Permissions: </dt>
          <dd className="inline">{details.token.scopes.join(", ")}</dd>
        </div>
      )}
      {details.publishing_quota && details.publishing_quota.total != null && (
        <div>
          <dt className="inline text-slate-400">Instagram publishing today: </dt>
          <dd className="inline font-medium text-slate-800">
            {details.publishing_quota.used ?? 0} of {details.publishing_quota.total}
          </dd>
        </div>
      )}
      {details.token_note && <div className="sm:col-span-2 text-slate-500">{details.token_note}</div>}
      {(details.error || details.token_error || details.quota_error) && (
        <div className="sm:col-span-2 flex items-start gap-1.5 text-red-600">
          <AlertTriangle size={13} className="mt-0.5 shrink-0" />
          <span>{details.error ?? details.token_error ?? details.quota_error}</span>
        </div>
      )}
    </dl>
  );
}

export default function ConnectedAccounts() {
  const [status, setStatus] = useState<Record<string, IntegrationStatus> | null>(null);
  const [gate, setGate] = useState<LiveGateStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    Promise.all([api.posting.integrationsStatus(), api.posting.liveGate()])
      .then(([integrations, liveGate]) => {
        setStatus(integrations);
        setGate(liveGate);
      })
      .catch((e: unknown) => {
        setStatus(null);
        setGate(null);
        setError(e instanceof Error ? e.message : "Could not load connected accounts.");
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(load, [load]);

  return (
    <section className="bg-panel border border-slate-200 rounded-2xl p-6 space-y-4" aria-labelledby="connected-accounts">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 id="connected-accounts" className="text-sm font-semibold text-slate-800 flex items-center gap-2">
            <Link2 size={15} /> Connected accounts
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Read-only. Tokens live in the server configuration and are never shown here.
          </p>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-60"
        >
          <RefreshCw size={12} className={loading ? "animate-spin" : ""} /> Refresh
        </button>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          Could not load connected accounts: {error}
        </div>
      )}

      {gate && (
        <div
          className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-xs ${
            gate.social_mode === "mock"
              ? "border-slate-200 bg-slate-50 text-slate-600"
              : gate.live_publishing_enabled
                ? "border-amber-200 bg-amber-50 text-amber-800"
                : "border-slate-200 bg-slate-50 text-slate-600"
          }`}
        >
          {gate.live_publishing_enabled && gate.social_mode === "live" ? (
            <ShieldAlert size={14} className="mt-0.5 shrink-0" />
          ) : (
            <ShieldCheck size={14} className="mt-0.5 shrink-0" />
          )}
          <span>
            {gate.social_mode === "mock"
              ? "Mock mode: nothing is sent to any platform."
              : gate.live_publishing_enabled
                ? `Live publishing is ON. Posts are public.${gate.auto_publish_live ? " Unattended n8n publishing is also ON." : " Unattended n8n publishing is off."}`
                : "Live mode, but publishing is switched off on the server, so nothing will be sent."}
          </span>
        </div>
      )}

      {loading && !status && !error && <p className="text-xs text-slate-500">Loading…</p>}

      {status && (
        <ul className="divide-y divide-slate-100">
          {PLATFORMS.map(({ id, label }) => {
            const s = status[id];
            if (!s) return null;
            return (
              <li key={id} className="py-3 first:pt-0 last:pb-0" data-testid={`account-${id}`}>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-slate-800">{label}</span>
                  <Badge ok={s.configured}>{s.configured ? "configured" : "not configured"}</Badge>
                  {s.configured && <Badge ok={s.healthy}>{s.healthy ? "healthy" : "unhealthy"}</Badge>}
                  <span className="text-[11px] uppercase tracking-wide text-slate-400">{s.mode}</span>
                </div>
                {s.details && <Details details={s.details} />}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
