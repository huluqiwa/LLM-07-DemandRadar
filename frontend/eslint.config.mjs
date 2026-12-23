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
];

export default eslintConfig;