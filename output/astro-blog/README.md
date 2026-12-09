# 大湯姆的量化投資筆記

基於 Astro + Tailwind CSS 建立的靜態部落格，部署於 GitHub Pages。

## 專案結構

```
astro-blog/
├── src/
│   ├── components/     # 可重用元件
│   ├── content/        # 文章內容
│   ├── layouts/        # 頁面佈局
│   ├── pages/          # 頁面路由
│   └── styles/         # 全域樣式
├── public/             # 靜態資源
├── .github/workflows/  # GitHub Actions
├── astro.config.mjs
├── tailwind.config.mjs
└── package.json
```

## 開發指令

```bash
# 安裝依賴
npm install

# 本地開發
npm run dev

# 建置生產版本
npm run build

# 預覽建置結果
npm run preview
```

## 部署

推送到 `main` 分支會自動觸發 GitHub Actions 建置並部署到 GitHub Pages。

## 文章格式

文章放在 `src/content/posts/` 目錄下，使用 Markdown + Frontmatter：

```markdown
---
title: "文章標題"
description: "文章描述（用於 SEO 與列表頁）"
pubDate: "2026-12-08"
updatedDate: "2026-12-08"
tags: ["標籤1", "標籤2"]
author: "大湯姆"
canonicalURL: "https://shropi.blogspot.com/2026/12/xxx.html"
ogImage: "/images/og-image.png"
readingTime: "10 分鐘"
---

文章內容（支援 Markdown、數學公式、表格、代碼區塊）
```

## 功能特色

- 🎨 **美觀現代**：Tailwind CSS + 深色模式 + 響應式設計
- ⚡ **極速載入**：Astro 靜態生成，預設零 JS
- 📐 **數學支援**：KaTeX 渲染 LaTeX 數學公式
- 🏷️ **標籤系統**：完整的標籤分類與標籤雲
- 📑 **文章目錄**：自動生成右側固定目錄導航
- 🔍 **SEO 優化**：完整的 Open Graph、Twitter Card、Schema.org
- 📡 **RSS 訂閱**：自動生成 RSS 2.0 Feed
- 🌙 **深色模式**：系統偏好 + 手動切換 + 本地儲存
- 📱 **行動優先**：完整的行動裝置體驗

## 遷移來源

文章遷移自 [Blogger 部落格](https://shropi.blogspot.com)，共 17 篇量化投資研究文章。

## 授權

MIT License - 歡迎參考學習，請註明出處。