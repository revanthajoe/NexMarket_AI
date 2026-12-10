"use client";

import { useEffect } from "react";
import { theme } from "@/lib/theme";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("Global Layout Error:", error);
  }, [error]);

  return (
    <html lang="en">
      <head>
        <title>Application Error — NexMarket AI</title>
      </head>
      <body style={{ margin: 0, fontFamily: "system-ui, -apple-system, sans-serif", background: theme.canvas, color: theme.ink, display: "flex", alignItems: "center", justifyContent: "center", minHeight: "100vh" }}>
        <div style={{ maxWidth: 480, margin: "0 auto", padding: 32, background: theme.panel, borderRadius: 12, border: `1px solid ${theme.line}`, boxShadow: "0 1px 2px rgba(23,25,35,0.05)", textAlign: "center" }}>
          <div style={{ width: 48, height: 48, borderRadius: 12, background: theme.dangerSoft, color: theme.danger, display: "inline-flex", alignItems: "center", justifyContent: "center", fontSize: 24, marginBottom: 16 }}>
            ⚠️
          </div>
          <h1 style={{ fontSize: 20, fontWeight: 700, margin: "0 0 8px 0" }}>Application Error</h1>
          <p style={{ fontSize: 14, color: theme.inkMuted, margin: "0 0 24px 0", lineHeight: 1.5 }}>
            {error.message || "An unexpected error occurred in the application shell."}
          </p>
          <div style={{ display: "flex", gap: 12, justifyContent: "center" }}>
            <button
              onClick={() => reset()}
              style={{ background: theme.primaryStrong, color: theme.panel, border: "none", borderRadius: 8, padding: "10px 20px", fontSize: 14, fontWeight: 600, cursor: "pointer" }}
            >
              Try Again
            </button>
            <button
              onClick={() => window.location.reload()}
              style={{ background: theme.panel, color: theme.ink, border: `1px solid ${theme.line}`, borderRadius: 8, padding: "10px 20px", fontSize: 14, fontWeight: 600, cursor: "pointer" }}
            >
              Reload Page
            </button>
          </div>
        </div>
      </body>
    </html>
  );
}
