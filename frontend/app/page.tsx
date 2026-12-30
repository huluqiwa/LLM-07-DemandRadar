import { SitePortals } from "@/components/SitePortals";
import { getHomeHtml } from "@/lib/home-html-cache";

// 每次请求现做 SSR（保持“数据截止日来自实时接口返回”的语义）；页面级 HTML 缓存由
// lib/home-html-cache.ts 单飞刷新，避免 200 并发下每个请求都重做 React 渲染。
export const dynamic = "force-dynamic";

export default async function Home() {
  const html = await getHomeHtml();
  return (
    <>
      <div dangerouslySetInnerHTML={{ __html: html }} />
      <SitePortals />
    </>
  );
}