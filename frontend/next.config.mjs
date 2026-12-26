/** @type {import('next').NextConfig} */
const nextConfig = {
  // SSR 优先（需求卡与竞品档案页要 SEO）；standalone 便于容器化
  output: "standalone",
  reactStrictMode: true,
  // 关闭 Next 每请求 gzip：200 VU 压测下 CPU 主要耗在实时压缩首页 HTML；
  // 一期为内网部署，带宽充足，压缩统一留给层 3 网关/反向代理（登记 TD）。
  compress: false,
};

export default nextConfig;