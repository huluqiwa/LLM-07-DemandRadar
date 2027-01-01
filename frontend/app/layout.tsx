import type { Metadata } from "next";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "需求雷达 Demand Radar",
  description: "面向产品经理的需求情报站：证据可溯源，结论可直接用。",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="cyber-root min-h-screen antialiased">
        <div className="cyber-bg" aria-hidden />
        {children}
      </body>
    </html>
  );
}