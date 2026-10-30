---
name: Lasso ARX-GARCH 學術來源
description: Lasso ARX-GARCH 建模技能所引用的學術論文與套件文獻。
type: reference
license: MIT
compatibility:
- opencode>=1.0
---

# Lasso ARX-GARCH 學術來源

## 方法論文獻

| 方法 | 文獻 | 出處 |
|------|------|------|
| **Lasso** (變數篩選) | Tibshirani, R. (1996). Regression Shrinkage and Selection via the Lasso. | *Journal of the Royal Statistical Society Series B*, 58(1), 267-288. |
| **GARCH** (一般化自我迴歸條件異質性) | Bollerslev, T. (1986). Generalized Autoregressive Conditional Heteroskedasticity. | *Journal of Econometrics*, 31(3), 307-327. |
| **GJR-GARCH** (槓桿效應) | Glosten, L.R., Jagannathan, R. & Runkle, D.E. (1993). On the Relation between the Expected Value and the Volatility of the Nominal Excess Return on Stocks. | *Journal of Finance*, 48(5), 1779-1801. |
| **EGARCH** (指數 GARCH) | Nelson, D.B. (1991). Conditional Heteroskedasticity in Asset Returns: A New Approach. | *Econometrica*, 59(2), 347-370. |
| **ARCH LM 檢定** | Engle, R.F. (1982). Autoregressive Conditional Heteroscedasticity with Estimates of the Variance of United Kingdom Inflation. | *Econometrica*, 50(4), 987-1007. |

## 套件參照

| 套件 | 用途 | 文獻 |
|------|------|------|
| `arch` (Python) | GARCH 模型估計 | Sheppard, K. (2022). *arch: Univariate Volatility Modeling in Python*. https://github.com/bashtage/arch |
| `scikit-learn` (LassoCV) | Lasso 變數篩選 | Pedregosa et al. (2011). Scikit-learn: Machine Learning in Python. *JMLR*, 12, 2825-2830. |

## 擴展閱讀

- Akaike, H. (1974). A new look at the statistical model identification. *IEEE Trans. Automatic Control*, 19(6), 716-723. [AIC]
- Schwarz, G. (1978). Estimating the dimension of a model. *Annals of Statistics*, 6(2), 461-464. [SIC/BIC]
- Brooks, C. (2019). *Introductory Econometrics for Finance* (4th ed.). Cambridge University Press.
- Tsay, R.S. (2010). *Analysis of Financial Time Series* (3rd ed.). Wiley.
