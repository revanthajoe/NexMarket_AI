/** @type {import('next').NextConfig} */
const nextConfig = {
  // FastAPI routes use trailing slashes (e.g. /campaigns/). Next would 308 them
  // away before proxying, and FastAPI would then redirect to its own origin,
  // bypassing the key-injecting proxy.
  skipTrailingSlashRedirect: true,
  // Keep the login redirect on the incoming origin, including 127.0.0.1.
  skipMiddlewareUrlNormalize: true,

  // ── Tree-shake large icon/chart libraries at build time ──────────────────
  experimental: {
    optimizePackageImports: ["lucide-react", "recharts"],
    // The /api/backend proxy (below) fronts AI endpoints that can run for
    // hours (SDXL generation); Next's default 30s proxy timeout would cut them.
    proxyTimeout: 7_200_000,
  },

  // ── Image optimization ───────────────────────────────────────────────────
  images: {
    remotePatterns: [
      { protocol: "http",  hostname: "localhost" },
      { protocol: "https", hostname: "**" },
    ],
  },

  // ── API proxy to FastAPI backend ─────────────────────────────────────────
  async rewrites() {
    return [
      {
        source:      "/api/backend/:path(.*)",
        destination: `${process.env.BACKEND_API_URL || "http://127.0.0.1:8000"}/api/v1/:path`,
      },
    ];
  },
};

module.exports = nextConfig;
