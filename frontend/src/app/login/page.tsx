"use client";

import { FormEvent, useState } from "react";
import { Zap } from "lucide-react";

/** Only same-site relative paths; anything else falls back to the dashboard. */
function safeNext(raw: string | null): string {
  if (!raw?.startsWith("/")) return "/";
  try {
    const destination = new URL(raw, window.location.origin);
    if (destination.origin === window.location.origin) {
      return destination.href;
    }
  } catch {
    return "/";
  }
  return "/";
}

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      if (res.ok) {
        const next = safeNext(new URLSearchParams(window.location.search).get("next"));
        window.location.assign(next);
        return;
      }
      const data = await res.json().catch(() => ({}));
      setError(data?.detail || "Sign-in failed.");
    } catch {
      setError("Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-canvas p-6">
      <form
        onSubmit={onSubmit}
        className="w-full max-w-sm rounded-xl border border-line bg-panel p-8 shadow-card"
      >
        <div className="mb-6 flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary-strong">
            <Zap size={16} className="text-white" />
          </div>
          <div>
            <p className="text-sm font-bold leading-none text-ink">NexMarket</p>
            <p className="mt-0.5 text-[11px] font-medium text-ink-muted">Sign in</p>
          </div>
        </div>

        <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="username">
          Username
        </label>
        <input
          id="username"
          autoComplete="username"
          className="input-dark mb-4"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          required
        />

        <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="password">
          Password
        </label>
        <input
          id="password"
          type="password"
          autoComplete="current-password"
          className="input-dark mb-4"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />

        {error && (
          <p role="alert" className="mb-4 text-sm text-danger-text">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={busy}
          className="w-full btn-brand px-4 py-2.5 text-sm disabled:opacity-60"
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
