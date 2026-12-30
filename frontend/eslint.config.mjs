import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = [
  // 构建产物与自动生成文件不参与 lint，否则 next build 之后 lint 会报上千条噪音
  {
    ignores: [".next/**", "node_modules/**", "out/**", "next-env.d.ts"],
  },
  // Next.js 16 的 eslint-config-next 直接导出扁平配置，不再经 FlatCompat 转换
  ...nextVitals,
  ...nextTs,
  // 档案页 / 需求卡页的视图由页面级 HTML 缓存（lib/page-html-cache.ts）用
  // renderToStaticMarkup 渲染后注入，不走 Next 客户端路由，因此这些组件里的链接
  // 刻意使用原生 <a>（与首页 HomePageView / ClusterCard 同一做法，Hotfix C）。
  {
    files: [
      "components/ProductProfileView.tsx",
      "components/ProductEvidencePanel.tsx",
      "components/ThemeStackedBar.tsx",
      "components/ClusterDetailView.tsx",
      "components/ClusterEvidenceChain.tsx",
      "components/ReferenceProducts.tsx",
    ],
    rules: {
      "@next/next/no-html-link-for-pages": "off",
    },
  },
];

export default eslintConfig;