import { existsSync } from "node:fs";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Resolve at build time. Standalone deployments do not ship the source tree.
  env: { OMNIA_MODULAR_APP: existsSync("src/lib/modular/composition.json") ? "1" : "0" },
  reactStrictMode: true,
  output: "standalone",
  outputFileTracingIncludes: {
    "/api/omnia/owner": ["./.omnia/management.json"],
    "/api/omnia/business/*": ["./.omnia/management.json"],
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
