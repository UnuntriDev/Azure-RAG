import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Emit a fully static build to `out/` for Azure Static Web Apps. `next dev` is unaffected.
  output: "export",
  // Every page is a folder with an index.html, which web servers find with and without the slash.
  trailingSlash: true,
  images: { unoptimized: true },
};

export default nextConfig;
