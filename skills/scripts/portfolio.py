#!/usr/bin/env python3
"""投組選股與權重（股票池批量評分 v1.10）— 權重與選股政策的唯一實作。

md 內 2-B 的 `build_portfolio` / `normalize_weights` 為此模組的人類可讀對照；
實際計算請呼叫本模組（單一路徑原則同 ledger.py）。

選股政策（v1.10）：
- **唯一絕對門檻**：`tanh > TANH_THRESHOLD`。`Alpha_120D` 自 v1.10 起**不**
  作入選門檻，只經 `alpha_rank` 影響權重（軟權重）。
  理由：v1.9.3 的 `tanh>0.5 且 Alpha>0` 雙硬砍，會用「歷史 look-back alpha」
  否決「前瞻語義看多訊號」（實測台積電 tanh 0.64 但 alpha −0.11 被剔除），
  門檻偏嚴、錯殺強語義檔。軟權重已能讓 alpha 高的加碼、alpha 負的減碼。
- 最少檔數保障：通過數 < MIN_PICKS 時，自動以母體橫截面分位補足
  （tanh 前 MIN_PICKS 名 ∪ alpha 前 MIN_PICKS 名），並在 `audit` 記錄
  `fallback_used` 與原因。**不**靜默放寬門檻數值。

權重公式（v1.10）：
- 原始權重 `raw = t_rank * a_rank / (beta_w * vol_w) * penalty`
  - `tanh_rank` / `alpha_rank` 為**橫截面百分位**（0~1），並夾下限 `RANK_FLOOR`
    - `RANK_FLOOR`：v1.9.3 分位=0 者權重直接歸零，等於隱性硬砍（實測 8 檔
      入選時，tanh 最低者與 alpha 最低者雙雙 0 權重，n_positive 只剩 6，
      eff_cap=1/6 ≥ cap 仍全均等）。夾 floor 後軟權重才真正「軟」。
  - `alpha=None` 者視為分位最低 → 套 floor 得極低權重，**不再剔除**
  - `beta_w` / `vol_w` 為夾值（`BETA_CLAMP` / `VOL_CLAMP`），與指標層分離：
    `risk_metrics.json` 存真實值，夾值只在此處發生並揭露（`beta_clamped` 等）
- 正規化：二分法求縮放因子 λ 使 `Σ min(w_i·λ, cap) = 1`，cap 自動放寬為
  `max(cap, 1/n_positive)`，收尾強制 100%。

用法：
    from portfolio import build_portfolio
    w, audit = build_portfolio(cards, risk_metrics, tanh_threshold=0.5,
                               min_picks=5, cap=0.15)
"""
import numpy as np

TANH_THRESHOLD = 0.5
RANK_FLOOR = 0.10
MIN_PICKS = 5
WEIGHT_CAP = 0.15
BETA_CLAMP = (0.5, 2.0)
VOL_CLAMP = (0.1, 1.0)
USE_CORR_PENALTY = False
SCORING_VERSION = "v1.10"


def _code(code):
    c = str(code).strip().upper()
    for suf in (".TW", ".TWO"):
        if c.endswith(suf):
            c = c[: -len(suf)]
    return c


def _rm_lookup(risk_metrics, code):
    """依代號取 risk_metrics 條目：先試 .TW，再試上櫃 .TWO。

    v1.14.1：原版硬拼 f"{_code}.TW"，上櫃股（5274/6223/6274）在
    risk_metrics 的鍵是 .TWO，會查無資料而被靜默降級成 beta=1.0、
    vol=0.35 的預設值，軟權重失真且無警訊。
    """
    base = _code(code)
    for suf in (".TW", ".TWO"):
        rm = risk_metrics.get(f"{base}{suf}")
        if isinstance(rm, dict):
            return rm
    return {}


def pct_rank(values):
    """橫截面百分位（0~1），回傳與 values 等長的 np.array；NaN 保持 NaN。

    **並列值取平均名次**（average rank）：全體同分時全部得 0.5，不會被硬拆成
    0~1 的全距。舊版用 argsort 逐位排名，同分值會被任意拆開 → 純雜訊進入權重
    （實測 6 檔 tanh 全等 0.9 卻得到 [0,.2,.4,.6,.8,1.]）。

    避免極端值主導：權重改用分位後，單一異常值不會讓其他檔權重被壓到 0。
    n<2 時全為 0.5（無橫截面可比，退回中性）。

    ⚠️ 最低名次會得到 0：`build_portfolio` 以 `RANK_FLOOR` 夾下限後才進權重，
    否則「分位=0」等同隱性硬砍（見模組 docstring）。
    """
    s = np.array(values, dtype=float)
    out = np.full(len(s), np.nan)
    valid = ~np.isnan(s)
    n = int(valid.sum())
    if n == 0:
        return out
    if n == 1:
        out[valid] = 0.5
        return out
    v = s[valid]
    order = v.argsort(kind="stable")
    sorted_v = v[order]
    ranks = np.empty(n, dtype=float)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_v[j + 1] == sorted_v[i]:
            j += 1
        ranks[i:j + 1] = (i + j) / 2.0  # 並列區間取平均名次
        i = j + 1
    rank_pos = np.empty(n)
    rank_pos[order] = ranks
    out[valid] = rank_pos / (n - 1)
    return out


def normalize_weights(raw_weights, cap=WEIGHT_CAP):
    """正規化到合計 1.0，且每檔 <= cap。cap 自動放寬為 `max(cap, 1/n)`。

    v1.9.3 安全網：cap 固定 0.15 時，候選 < 7 檔理論上無法收斂到 100%
    （4 檔上限 60%、6 檔 90%）——舊版即如此。

    演算法（v1.9.3 改）：二分法求縮放因子 λ，使 `Σ min(w_i·λ, cap) = 1`。
    該式對 λ 單調不減，且在 `cap ≥ 1/n` 時必有解：
    λ=1 時 Σmin(w_i,cap) ≤ 1；λ=1/w_min 時每檔皆達 cap，總和 ≥ n·cap ≥ 1。
    舊版用 water-filling 迭代，在 `cap == 1/n` 的退化邊界會震盪不收斂
    （實測 n=6 時最大權重 0.2 > cap=1/6），故改用二分法。

    ⚠️ 必然退化邊界：當 `1/n >= cap`（少數檔，下限主導）且目標權重偏斜時，
    Σw ≤ n·(1/n) = 1 而合計須為 1 ⇒ 每檔都被迫等於 1/n，分位排序資訊全被抹平
    （實測 30 檔母體選 6 檔時全部壓成 16.67%）。
    這是數學必然，非實作缺陷；`build_portfolio` 以 `audit['all_equal_weight']`
    與 `audit['saturated_codes']` 揭露，呼叫端不得靜默輸出此結果。
    """
    keys = list(raw_weights.keys())
    n = len(keys)
    if n == 0:
        return {}
    total = sum(raw_weights.values())
    if total <= 0:
        return {k: 0 for k in keys}
    # 零權重檔不參與 cap 計算：cap 的存在意義是限制「有部位」的集中度。
    # 舊版把 0 也算進 n 與 w_min，使 eff_cap 與二分區間都失真。
    pos = [k for k in keys if raw_weights[k] > 0]
    if not pos:
        return {k: 0 for k in keys}
    eff_cap = max(cap, 1.0 / len(pos))  # 保證 len(pos)*eff_cap >= 1，二分必有解
    w = {k: (raw_weights[k] / total if raw_weights[k] > 0 else 0.0) for k in keys}

    if max(w.values()) <= eff_cap + 1e-12:
        return w  # 已在 cap 內（合計已為 1）

    w_min = min(w[k] for k in pos)
    lo, hi = 1.0, 1.0 / w_min
    for _ in range(200):
        mid = (lo + hi) / 2.0
        s = sum(min(w[k] * mid, eff_cap) for k in pos)
        if s < 1.0:
            lo = mid
        else:
            hi = mid
    lam = hi
    out = {k: (min(w[k] * lam, eff_cap) if raw_weights[k] > 0 else 0.0) for k in keys}
    s = sum(out.values())
    if s > 0:
        out = {k: v / s for k, v in out.items()}
    return out


def _top_n(scored, n):
    """scored: [(code, value)]，取 value 最大的前 n 名（None/NaN 視為無效）。"""
    valid = [(c, v) for c, v in scored if v is not None and not _isnan(v)]
    valid.sort(key=lambda kv: -kv[1])
    return [c for c, _ in valid[:n]]


def _isnan(v):
    try:
        return bool(np.isnan(v))
    except TypeError:
        return False


def select_picks(cards, risk_metrics, tanh_threshold=TANH_THRESHOLD,
                 min_picks=MIN_PICKS):
    """兩階段選股 → (picked:set, audit:dict)。

    階段 1（唯一絕對門檻）：`tanh > tanh_threshold`。
    Alpha 不作去留依據（v1.10 軟權重）；`alpha=None` 也**不**剔除。
    階段 2（分位補足，僅當階段 1 不足 min_picks）：取 tanh 前 min_picks 名
    與 alpha 前 min_picks 名的聯集。
    """
    codes = list(cards)
    tanh_scored = [(c, cards[c].get("tanh")) for c in codes]
    alpha_scored = [(c, _rm_lookup(risk_metrics, c).get("alpha"))
                    for c in codes]

    hard = []
    for c in codes:
        t = cards[c].get("tanh")
        if t is None or _isnan(t) or t <= tanh_threshold:
            continue
        hard.append(c)

    audit = {
        "universe": len(codes),
        "hard_pass": sorted(hard),
        "hard_pass_count": len(hard),
        "tanh_threshold": tanh_threshold,
        "min_picks": min_picks,
        "fallback_used": False,
        "fallback_reason": None,
        "supplemental": [],
    }

    if len(hard) >= min_picks or min_picks <= 0:
        audit["selected"] = sorted(hard)
        return set(hard), audit

    top_tanh = _top_n(tanh_scored, min_picks)
    top_alpha = _top_n(alpha_scored, min_picks)
    picked = set(hard) | set(top_tanh) | set(top_alpha)
    audit["fallback_used"] = True
    audit["fallback_reason"] = (
        f"絕對門檻僅 {len(hard)} 檔 < min_picks={min_picks}，"
        f"已以母體分位補足（tanh 前 {min_picks} ∪ alpha 前 {min_picks}）")
    audit["supplemental"] = sorted(picked - set(hard))
    audit["top_tanh"] = top_tanh
    audit["top_alpha"] = top_alpha
    audit["selected"] = sorted(picked)
    return picked, audit


def build_portfolio(cards, risk_metrics, tanh_threshold=TANH_THRESHOLD,
                    min_picks=MIN_PICKS, cap=WEIGHT_CAP,
                    use_corr_penalty=USE_CORR_PENALTY):
    """回傳 (weights:{code:float}, audit:dict)。weights 合計恆為 1.0。

    cards: {code: ledger 卡片}（需含 'tanh'）
    risk_metrics: {'2330.TW': {alpha,beta,vol,beta_w_clamp,vol_w_clamp,...}}

    v1.10：`require_alpha_positive` 參數已移除（Alpha 僅為軟權重）。
    """
    picked, audit = select_picks(cards, risk_metrics, tanh_threshold,
                                 min_picks)
    audit["scoring_version"] = SCORING_VERSION

    if not picked:
        audit["weights_total"] = 0.0
        audit["no_pick_reason"] = "無任何檔通過絕對門檻且分位補足為空（母體為空或全無資料）"
        return {}, audit

    picked_list = sorted(picked)
    # 橫截面分位：在「被選中的檔」內計算（避免未選檔稀釋分位）
    tanh_rank = pct_rank([cards[c].get("tanh") for c in picked_list])
    alpha_rank = pct_rank([
        _rm_lookup(risk_metrics, c).get("alpha") for c in picked_list])

    raw, clamped = {}, []
    neg_alpha, alpha_none = [], []
    for i, c in enumerate(picked_list):
        rm = _rm_lookup(risk_metrics, c)
        a_raw = rm.get("alpha")
        if a_raw is None or _isnan(a_raw):
            alpha_none.append(c)
        elif a_raw < 0:
            neg_alpha.append(c)
        beta_w = rm.get("beta_w_clamp")
        vol_w = rm.get("vol_w_clamp")
        if beta_w is None or vol_w is None:
            b, v = rm.get("beta"), rm.get("vol")
            b_lo, b_hi = BETA_CLAMP
            v_lo, v_hi = VOL_CLAMP
            beta_w = 1.0 if b is None else min(max(b, b_lo), b_hi)
            vol_w = 0.35 if v is None else min(max(v, v_lo), v_hi)
        if rm.get("beta_clamped") or rm.get("vol_clamped"):
            clamped.append(c)
        if beta_w <= 0 or vol_w <= 0:
            continue
        # 分位夾 RANK_FLOOR 下限：軟權重不得因「分位=0」歸零（v1.9.3 的隱性硬砍）。
        # NaN（含 alpha=None）視為分位最低 → 套 floor 得極低權重。
        a_rank = float(alpha_rank[i]) if not np.isnan(alpha_rank[i]) else 0.0
        t_rank = float(tanh_rank[i]) if not np.isnan(tanh_rank[i]) else 0.0
        a_rank = max(a_rank, RANK_FLOOR)
        t_rank = max(t_rank, RANK_FLOOR)
        raw[c] = t_rank * a_rank / (beta_w * vol_w)

    weights = normalize_weights(raw, cap=cap)
    positive = sorted(k for k, v in weights.items() if v > 0)
    # eff_cap 以「實際拿到權重的檔數」為準：raw 可能因 beta_w/vol_w 異常而少檔，
    # 若用 picked 數算會與 normalize_weights 實際採用的 n 不一致（稽核假性違規）。
    audit["picked"] = picked_list
    audit["raw_weights"] = {k: round(v, 6) for k, v in raw.items()}
    audit["clamped_codes"] = sorted(clamped)
    audit["weights_total"] = round(sum(weights.values()), 9)
    audit["eff_cap"] = max(cap, 1.0 / len(positive)) if positive else cap
    # 稽核欄位保留全精度（四捨五入會讓 max_weight 在 cap==1/n 邊界假性違規）
    audit["max_weight"] = max(weights.values()) if weights else 0.0
    audit["over_cap_codes"] = sorted(k for k, v in weights.items()
                                     if v > audit["eff_cap"] + 1e-9)
    audit["zero_weight_codes"] = sorted(set(picked_list) - set(positive))
    audit["rank_floor"] = RANK_FLOOR
    # v1.10 新增：alpha 不再是去留依據，但負 alpha／缺 alpha 仍入組，必須揭露
    audit["negative_alpha_codes"] = sorted(neg_alpha)
    audit["alpha_none_codes"] = sorted(alpha_none)

    # 退化偵測：當 eff_cap 恰好等於 1/n_positive（少數檔時 cap 下限主導），
    # Σw ≤ n·eff_cap = 1 且須等於 1 ⇒ 偏斜的目標權重只能得到「完全均等權」。
    # 此時 cap 把所有分位排序資訊壓掉，結果等同市值中性，必須揭露而非靜默輸出。
    n_pos = len(positive)
    audit["cap_floor_active"] = bool(n_pos and audit["eff_cap"] > cap + 1e-12)
    audit["saturated_codes"] = sorted(
        k for k in positive if weights[k] >= audit["eff_cap"] - 1e-9)
    audit["all_equal_weight"] = bool(
        n_pos > 1 and len({round(weights[k], 9) for k in positive}) == 1)
    audit["concentration_hhi"] = round(
        sum(weights[k] ** 2 for k in positive), 6) if n_pos else 0.0
    # 排序失效的第二種型態：cap 本身綁死多數檔（≥3/4 檔都等於 eff_cap），
    # 此時 all_equal_weight=false 但分位差異同樣被壓平，必須一起揭露。
    sat_ratio = (len(audit["saturated_codes"]) / n_pos) if n_pos else 0.0
    audit["saturated_ratio"] = round(sat_ratio, 4)
    audit["ordering_collapsed"] = bool(
        audit["all_equal_weight"] or sat_ratio >= 0.75)
    if audit["all_equal_weight"]:
        audit["equal_weight_warning"] = (
            f"cap 下限主導（eff_cap={audit['eff_cap']:.4f} >= 1/{n_pos}）"
            f"且目標權重偏斜，{n_pos} 檔全被壓成均等權 "
            f"{audit['eff_cap'] * 100:.2f}%：分位排序資訊已失效，"
            f"結果等同市值中性。如需區分權重，請提高 cap 或增加入選檔數。")
    elif audit["ordering_collapsed"]:
        audit["equal_weight_warning"] = (
            f"cap 綁死 {len(audit['saturated_codes'])}/{n_pos} 檔"
            f"（{sat_ratio * 100:.0f}% 皆等於 eff_cap={audit['eff_cap']:.4f}）："
            f"分位排序資訊僅在最末檔間殘留，權重差異被壓平，"
            f"不可當成模型高信心結論。建議提高 cap（如 0.25）或擴大入選檔數。")
    return weights, audit
