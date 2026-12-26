/** 可切入角度：展示主题级配置模板，固定标明不是结论。 */
export function AngleList({ angles }: { angles: string[] }) {
  return (
    <section
      data-testid="cluster-angles"
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lg font-semibold tracking-tight text-slate-900">可切入角度</h2>
        <span
          data-testid="angles-disclaimer"
          className="rounded-full bg-slate-100 px-2.5 py-1 text-xs text-slate-600"
        >
          方向提示（配置模板，不是结论）
        </span>
      </div>
      {angles.length === 0 ? (
        <p
          data-testid="angles-empty"
          className="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500"
        >
          暂无切入角度（待运营补充）
        </p>
      ) : (
        <ul className="mt-4 space-y-2">
          {angles.map((angle, index) => (
            <li
              key={`${index}-${angle}`}
              data-testid="angle-item"
              className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm leading-relaxed text-slate-800"
            >
              {angle}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}