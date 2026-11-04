import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Off on purpose: every page here is client-rendered behind a token in sessionStorage, so there is no server
  // data to cache, and Cache Components' instant-navigation checks would flag every page.
  cacheComponents: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
