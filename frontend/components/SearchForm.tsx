import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/** 全局搜索框：原生 GET 表单，提交到 /search?q=...（搜索逻辑在 DR-034）。 */
export function SearchForm() {
  return (
    <form action="/search" method="get" role="search" className="flex w-full gap-2">
      <label htmlFor="global-search-q" className="sr-only">
        搜索痛点、产品或关键词
      </label>
      <Input
        id="global-search-q"
        name="q"
        type="search"
        maxLength={100}
        placeholder="搜痛点、产品名或关键词"
        autoComplete="off"
      />
      <Button type="submit" className="shrink-0">
        搜索
      </Button>
    </form>
  );
}