/** @type {import('next').NextConfig} */
const nextConfig = {
  // SSR 优先（需求卡与竞品档案页要 SEO）；standalone 便于容器化
  output: "standalone",
  reactStrictMode: true,
};

export default nextConfig;