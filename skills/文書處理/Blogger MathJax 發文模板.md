---
name: Blogger MathJax 發文模板 v1.1
description: "Blogger 文章含 LaTeX 公式時的 MathJax 設定規範。預設由版面主題一次性載入，文章不再貼 script；避免文章層重複載入與 JS 反斜線轉義錯誤（雙反斜線被吃成單反斜線）導致公式不渲染。觸發關鍵字：Blogger、MathJax、LaTeX、公式不渲染、LaTeX 定界符。"
changelog:
- 'v1.1: 修正 v1.0 會導致公式不渲染的錯誤：①config 必須在 loader 之前（v1.0 順序顛倒）；②預設改為「版面層一次性載入」，不再每篇各自附；③新增 JS 字串反斜線陷阱（`\\(` 或被吃成 `(`），建議改用 `\u005c`；④新增「版面層與文章層只能擇一、禁止重複載入 tex-chtml 與 tex-mml-chtml」；⑤刪除「Blogger 會過濾 script」錯誤說法；⑥新增 mjx-container 驗證與排錯表。'
- 'v1.0: 初版，每個含公式文章頂端貼 MathJax 開頭'
license: MIT
compatibility:
- opencode>=1.0
allowed-tools:
- read
- write
- web_search
- fetch_webpage
metadata:
  version: '1.1'
version: '1.1'
---

# Blogger MathJax 發文模板 v1.1

## 用途

Blogger 文章若含 LaTeX 公式，需要 MathJax 3 才能渲染成數學排版。
**本技能預設採「版面層一次性載入」**：主題 HTML 的 `</head>` 前貼一次，之後所有文章都不加任何 `<script>`，只寫公式。

## 核心原則（先看這個，v1.1 重點）

1. **一頁只能有一份 MathJax 設定**。版面層與文章層同時存在時，後載入的 `window.MathJax` 會覆蓋前一份，常造成「公式原樣印出」。
2. **config 必須在 loader 之前**。MathJax 3 讀取 `window.MathJax` 的時機是載入 script 時，順序顛倒會拿到預設值或半套設定。
3. **JS 字串裡的反斜線會過兩層解析**：`'\('` 在 JS 裡等於 `'('`（無效轉義會丟掉反斜線）。要得到 `\(`，JS 字串必須寫 `'\\('` 或 `'\u005c('`。
4. **只挑一種 bundler**：`tex-chtml.js` 或 `tex-mml-chtml.js`，不要兩個都載。
5. Blogger **不會**過濾文章或主題裡的 `<script>`（已實測：頁面原始碼完整保留）。公式沒渲染一律先查「重複設定／反斜線」這兩件事，不要先怪 Blogger。

## 模式 A（預設，推薦）：版面層一次性載入

在 Blogger「主題 → 編輯 HTML」把下面整段貼在 `</head>` 之前，**只做一次**，之後所有文章都不必再貼。建議用 `\u005c`（反斜線的 unicode 跳脫）寫定界符，避免任何中間環節把 `\\` 吃成 `\`。

```html
<script>
window.MathJax = {
  tex: {
    inlineMath: [['\u005c(', '\u005c)']],
    displayMath: [['\u005c[', '\u005c]']],
    processEscapes: true
  },
  chtml: { scale: 1.05 },
  startup: { typeset: true }
};
</script>
<script async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-mml-chtml.js" id="MathJax-script"></script>
```

採用此模式時，**文章 HTML 內禁止再出現任何 MathJax 的 `<script>` 或 `window.MathJax =`**。

## 模式 B（備用）：文章層各自載入

僅在「版面層無法修改」時使用。每個含公式文章的最頂端貼下面整段（config 先、loader 後），並確認版面層**沒有**另一份 MathJax：

```html
<script>
window.MathJax = {
  tex: {
    inlineMath: [['\u005c(', '\u005c)']],
    displayMath: [['\u005c[', '\u005c]']],
    processEscapes: true
  },
  chtml: { scale: 1.05 },
  startup: { typeset: true }
};
</script>
<script async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-mml-chtml.js" id="MathJax-script"></script>
```

## 反斜線陷阱（最常見的失敗原因）

| 寫法（原始碼） | JS 解讀後 | MathJax 認得的定界符 | 結果 |
|---|---|---|---|
| `'\('` | `'('` | `(` `)` | ❌ `\[ \]` 完全不理 |
| `'\\('` | `'\('` | `\(` `\)` | ✅ 正確 |
| `'\u005c('` | `'\('` | `\(` `\)` | ✅ 最安全（原始碼無反斜線） |

推理：`\[` 就算 config 壞掉也不會渲染，因為 `\[` 不是預設定界符；畫面上會直接看到 `\[ ... \]` 與 `\frac`。

## 使用規則

1. **先確認站上採用哪種模式**：模式 A 已在版面層載入 → 文章零 script；只有模式 B 才在文章頂端貼片段。
2. 公式寫法固定：行內 `\( ... \)`、顯示式 `\[ ... \]`；不要用 `$...$`（未設定）。
3. 一篇文章只能有一份設定；修改舊文章時，先檢查是否殘留舊版 MathJax 片段（`id="MathJax-script"`、`window.MathJax`），有就整段刪掉。
4. 發布前後都要驗證（見下節），不能只看「儲存成功」。

## 驗證方式（取代「看起來正常」）

1. 頁面原始碼檢查：`head` 內只有一份 MathJax，`window.MathJax` 只出現一次。
2. 瀏覽器 Console 執行：`document.querySelectorAll('mjx-container').length`，> 0 才代表公式已渲染。
3. 再執行 `window.MathJax && window.MathJax.version`，有版本號代表程式已載入。
4. 目視：頁面不應出現 `\[`、`\frac`、`K_{sat}` 這類原始字串。

## 排錯表

| 現象 | 可能原因 | 修法 |
|---|---|---|
| 公式原樣印出、看到 `\[ ... \]` | 文章層第二份 config 覆蓋版面層；或定界符寫成單反斜線 | 刪掉文章內重複的 MathJax 片段，只留版面層 |
| 看到 `( ... )` 被當公式 | config 寫成 `'\('` 被吃成 `'('` | 改 `'\u005c('` 或 `'\\(` |
| Console 沒有 `MathJax` | loader 未載入（CDN 被封、script 被主題模板吃掉） | 檢查 Network 是否 200；確認貼在 `</head>` 前而非 widget 內 |
| 公式閃一下又變回原始碼 | 兩份設定互相覆蓋／重複載入兩支 bundler | 只留一份設定與一支 `tex-*-chtml.js` |
| 只有部分公式渲染 | 混用 `$...$` 或 `\[` 未閉合 | 統一 `\( \)`、`\[ \]`，檢查括號配對 |

## 注意事項

- 量化／臨界波動等常含公式的內容，預設都走本模板（模式 A）。
- 版面層設定改動會影響全站文章，改完至少抽查一篇新文與一篇舊文。
- 若日後需要 KaTeX 替代，仍需遵守「一頁一份設定」原則。
