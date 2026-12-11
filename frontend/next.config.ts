import type { NextConfig } from "next";

import { apiProxyRewrite } from "./src/lib/api-proxy";
import { httpsOnlyBuild, securityHeaderRules } from "./src/lib/security-headers";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  // Do not advertise the framework in every response.
  poweredByHeader: false,
  reactStrictMode: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  headers() {
    // Security headers and the partial CSP for every page (src/lib/security-headers.ts, P2-T7.2).
    // Static configuration: pages stay prerendered. `/api/*` (the backend proxy) is excluded.
    // HSTS and upgrade-insecure-requests only on HTTPS-only builds (httpsOnlyBuild, Phase 13).
    return Promise.resolve(
      securityHeaderRules({
        dev: process.env.NODE_ENV === "development",
        https: httpsOnlyBuild(process.env),
      }),
    );
  },
  rewrites() {
    // `beforeFiles`: the proxy owns `/api/*`. No Next.js page or route handler can shadow it.
    return Promise.resolve({
      beforeFiles: [apiProxyRewrite(process.env.RESOLVEAI_API_URL)],
      afterFiles: [],
      fallback: [],
    });
  },
};

export default nextConfig;
