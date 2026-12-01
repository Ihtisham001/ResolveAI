import type { NextConfig } from "next";

import { apiProxyRewrite } from "./src/lib/api-proxy";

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
