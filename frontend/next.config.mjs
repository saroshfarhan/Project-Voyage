/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",

  // deck.gl and its GL dependencies are ESM-only; Next.js needs to
  // transpile them so both the dev server and production build work.
  transpilePackages: [
    "deck.gl",
    "@deck.gl/core",
    "@deck.gl/react",
    "@deck.gl/layers",
    "@deck.gl/mesh-layers",
    "@luma.gl/core",
    "@luma.gl/webgl",
    "@math.gl/core",
  ],

  // Turbopack is enabled via `next dev --turbopack` (the CLI flag).
  // No experimental config needed for Next.js 16+.
};

export default nextConfig;
