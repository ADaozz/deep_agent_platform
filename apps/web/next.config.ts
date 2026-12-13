import type { NextConfig } from "next";

const apiOrigin = process.env.DAP_API_ORIGIN || "http://127.0.0.1:28000";

const nextConfig: NextConfig = {
  devIndicators: false,
  compress: false,
  experimental: { middlewareClientMaxBodySize: (Number(process.env.DAP_UPLOAD_LIMIT_MIB || 512) + 1) * 1024 ** 2 },
  async rewrites() {
    return {
      beforeFiles: [],
      afterFiles: [],
      fallback: [
        {
          source: "/api/v1/:path*",
          destination: `${apiOrigin}/api/v1/:path*`,
        },
      ],
    };
  },
};

export default nextConfig;
