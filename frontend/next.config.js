/** @type {import('next').NextConfig} */
const nextConfig = {
  // FastAPI routes use trailing slashes (e.g. /campaigns/). Next would 308 them
  // away before proxying, and FastAPI would then redirect to its own origin,
  // bypassing the key-injecting proxy.
  skipTrailingSlashRedirect: true,
  // Keep the login redirect on the incoming origin, including 127.0.0.1.
  skipProxyUrlNormalize: true,

  // Poster assets are delivered directly from FastAPI.
  images: {
    unoptimized: true,
  },
};

module.exports = nextConfig;
