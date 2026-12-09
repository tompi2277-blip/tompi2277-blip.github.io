# Blogger MathJax 發文模板

## 用途
Blogger 文章若含 LaTeX 公式，一律把「MathJax 開頭」貼在文章最前面，再放正文。
效果：載入 MathJax 3，啟用 `\[ \]`（顯示式）與 `\(...\)`（行內式），公式自動渲染成數學排版。

## 固定 MathJax 開頭（複製貼到文章最頂端）

```html
<script async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml.js" id="MathJax-script"></script>
<script>
window.MathJax = {
  tex: {
    inlineMath: [['\\(', '\\)']],
    displayMath: [['\\[', '\\]']],
    processEscapes: true
  },
  chtml: {
    scale: 1.05
  },
  startup: {
    typeset: true
  }
};
</script>
```

## 使用規則
1. 含公式的文章：MathJax 開頭 + 正文（公式用 `\( ... \)` 行內、`\[ ... \]` 顯示式）。
2. 純文字文章：可不加，避免多載一個 script。
3. 目前 MathJax 是「每篇各自附」，非全站版面層級（Blogger API 的版面端點在此環境回 404，暫無法一次設定全站）。
4. 驗證方式：發布後開啟頁面，確認 `mjx-container` 出現（代表公式已渲染）才算完成。

## 注意事項
- Blogger 有時會過濾 `<script>`；若某篇未渲染，改試 KaTeX，或改由版面層級載入 MathJax。
- 量化／臨界波動等常含公式的內容，預設都走此模板。
