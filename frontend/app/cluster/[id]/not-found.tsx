import Link from "next/link";

/** `/cluster/{id}` 找不到已发布需求卡或编号非法时的 404 页面。 */
export default function ClusterNotFound() {
  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center px-4 py-16 sm:px-6">
      <p className="text-sm font-semibold tracking-wide text-slate-500">
        需求雷达 Demand Radar
      </p>
      <h1 className="mt-3 text-2xl font-bold tracking-tight text-slate-900">
        未找到这张需求卡
      </h1>
      <p className="mt-2 text-sm leading-relaxed text-slate-600">
        链接里的需求卡编号不存在，或这张需求卡尚未发布。可以先回到榜单首页继续浏览。
      </p>
      <div className="mt-6">
        <Link
          href="/"
          className="inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
        >
          返回榜单首页
        </Link>
      </div>
    </main>
  );
}