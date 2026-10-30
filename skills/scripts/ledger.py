#!/usr/bin/env python3
"""個股論述帳本（thesis ledger）— 跨輪連貫評分的狀態層。

設計（股票池批量評分 v1.7.0 Phase 1）：
- 熱檔 `output/state/thesis_current.json`：30 檔當前卡片（論述/強度/近期證據），每輪全讀，約 15KB。
- 冷檔 `output/state/thesis_history.jsonl`：append-only 證據流水，只追加不全讀；追加以 (code, date, title, source) 去重。
- LLM 只判「新增」資訊 4 欄；衰減/合併/翻轉/封存全由本模組執行（防算錯）。
- 半衰期：short 7 天 / mid 30 天 / long 120 天；W_* 預設均等，待 60/120 日回測校準。
- 翻轉採保守遲滯：final Σ 連兩輪 < -0.5 才翻空，避免一日雜訊追殺。
- 短窗傳聞降權 ×0.5（疊加既有傳聞 cap 0.15 之後）。
- 每檔最多保留 N=20 條證據；寫回時自動檢查封存（跨年或冷檔 >2MB 即改名）。

評分口徑 v1.9.3（單一路徑，唯一實作）：
- `blended = Σ(生效窗 W_h · Σ_window) / BLEND_DIVISOR`，分母固定（=3），
  不隨生效窗數變動 → 跨檔、跨輪可比（舊版除以生效窗數造成雙重稀釋）。
- 窗生效條件：衰減後證據質量 `Σ|加權分| ≥ MASS_MIN`（0.05）。
- `tanh = 5 · tanh(blended / 10)`；門檻 tanh>0.5 ⇔ blended>1.00
  ≈ 一則 strength3 × cred1.0 × layer1.0 的官方公告。
- 卡片輸出 `window_sigma`／`window_mass`／`active_windows`／`blend_divisor`
  供報告逐檔揭露，評分過程可稽核。

v1.12 修訂（2026-10-07 稽核）：
- **單一路徑內建去重**：`merge_and_decay` 以 `_ev_key`（正規化標題+date+horizon）
  對舊證據與新證據去重。舊版去重只在技能層 B5（比對欄位還可能拿錯 history），
  實測全池 62 筆重複、鴻海同標題 5 筆，tanh 虛胖 +15%。
- **冷檔全量追加**：`save_cards` 由 `[-5:]` 尾5筆改為當輪全量 evidence 皆落冷檔
  並帶 `run_date`（修「算分依據無可稽核留底」缺口；去重鍵不變，重寫不膨脹）。
- **run 快照**：`save_run_snapshot` 每輪存不可變 `output/state/runs/run_<date>.json`
  （cards+tanh+weights+audit 整包），歷史重現不再依賴報告表殘值。
- **schema 防護**：`load_cards` 檢查 window_sigma/window_mass 必為 dict，
  治 ad-hoc 腳本繞過本模組直寫熱檔造成的型別污染。
- **date=None 不再靜默**：無法解析日期者補 date=today 並標 `published_date_known=false`。
- **v1.12.1 健壯性（同日 conv_e57f94dab2a9 稽核）**：`save_cards`／
  `save_run_snapshot` 原子寫入（整份預序列化＋tmp+`os.replace`），治 json.dump
  中途失敗截斷熱檔；`today`/`_decay` 參數強制正規化為 'YYYY-MM-DD' 字串，治
  傳 `datetime.date` 使 strptime TypeError 被吞、全卡片分數靜默歸零；證據
  `date`/`published_at` 非字串者自動正規化。
"""
import json
import math
import os
import re
from datetime import datetime

STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         "output", "state")
CURRENT_PATH = os.path.join(STATE_DIR, "thesis_current.json")
HISTORY_PATH = os.path.join(STATE_DIR, "thesis_history.jsonl")

HALF_LIFE = {"short": 7, "mid": 30, "long": 120}
W_SHORT, W_MID, W_LONG = 1.0, 1.0, 1.0  # 待回測校準，預設均等
WINDOW_WEIGHTS = {"short": W_SHORT, "mid": W_MID, "long": W_LONG}
# ── v1.9.3 評分口徑（單一路徑；此處為分數的唯一實作來源）──────────────
# 固定分母：不隨「生效窗數」變動，故 blended 與 tanh 在跨檔、跨輪皆可比。
# 舊版（v1.7~v1.9.2）先除以生效窗數、再除以 10，等於雙重稀釋：
# 門檻 tanh>0.5 實際只要 0.2~0.6 則官方公告即可通過，篩選力失效。
BLEND_DIVISOR = W_SHORT + W_MID + W_LONG
MASS_MIN = 0.05           # 窗生效門檻：衰減後證據質量（Σ|加權分|）須達此值
TANH_SCALE = 10.0         # 分數 = TANH_MAX * tanh(blended / TANH_SCALE)
TANH_MAX = 5.0
SCORING_VERSION = "v1.12"
RUMOR_CAP = 0.15
SHORT_RUMOR_DAMP = 0.5
FLIP_THRESHOLD = -0.5  # 連兩輪低於此才翻空
MAX_EVIDENCE = 20
ARCHIVE_BYTES = 2 * 1024 * 1024


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _decay(weight, date_str, half_life, today=None):
    """指數衰減：weight × 0.5^((today-date)/half_life)。

    v1.12.1：today/date_str 強制 str()。實測 2026-10-07 有呼叫端傳入
    `datetime.date` 物件 → strptime 拋 TypeError 被 except 吞掉 → **靜默回
    0.0、全卡片分數歸零且無任何警訊**，誤導診斷 15 則訊息才找到根因。
    date 物件 str() 後即 'YYYY-MM-DD'，正常解析。
    """
    try:
        days = (datetime.strptime(str(today or _today()), "%Y-%m-%d")
                - datetime.strptime(str(date_str), "%Y-%m-%d")).days
    except (ValueError, TypeError):
        return 0.0
    if days < 0:
        days = 0
    return weight * (0.5 ** (days / half_life))


def load_cards(codes=None):
    """讀熱檔，回傳 {code: 卡片}；codes 指定只取 30 檔母體。

    v1.9.3：熱檔 schema 不符時明確報錯。舊版直接 `data.get(c, new_card(c))` 會
    在 `card["code"]` 處炸出難診斷的 AttributeError，或更糟——被非本模組寫入的
    異格式 JSON 靜默通過，讓整套多時間窗評分形同未啟用。
    """
    if not os.path.exists(CURRENT_PATH):
        return {}
    with open(CURRENT_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"熱檔 {CURRENT_PATH} 根節點應為 object，實得 {type(data).__name__}")
    if data:
        sample = next(iter(data.items()))
        if not isinstance(sample[1], dict) or "code" not in sample[1]:
            raise ValueError(
                f"熱檔 {CURRENT_PATH} schema 不符（首鍵 {sample[0]!r} 缺 'code' 欄）。"
                "本模組要求每張卡片含 code/thesis/tanh/evidence。"
                "若此檔為舊版或臨時流程產物，請先移出（改名備份）再重跑，勿沿用。")
        # v1.12：window_sigma/window_mass 型別防護。2026-10-07 有 ad-hoc 腳本
        # 繞過 merge_and_decay 直寫熱檔，把 dict 寫成 list／None（schema 污染）。
        # 污染值會讓報告揭露與 window 判定失真，這裡明確報錯不靜默沿用。
        bad = [k for k, v in data.items()
               if isinstance(v, dict)
               and (v.get("window_sigma") is not None
                    and not isinstance(v.get("window_sigma"), dict)
                    or v.get("window_mass") is not None
                    and not isinstance(v.get("window_mass"), dict))]
        if bad:
            raise ValueError(
                f"熱檔 {CURRENT_PATH} schema 污染：{sorted(bad)[:10]} 等卡片的 "
                "window_sigma/window_mass 非 dict（多半是繞過 ledger 直寫熱檔所致）。"
                "請先對這些卡片執行 ledger.merge_and_decay(card, [], today) 重算修復，"
                "或移出污染卡片後再重跑。")
    if codes is None:
        return data
    return {c: data.get(c, new_card(c)) for c in codes}


def new_card(code):
    return {"code": code, "thesis": 0, "strength": 0.0, "sigma": 0.0, "tanh": None,
            "drivers": [], "evidence": [], "updated": _today(),
            "neg_streak": 0, "scoring_version": SCORING_VERSION}


def _score_evidence(ev):
    """單條證據加權分（含傳聞強制規則；短窗傳聞再 ×0.5）。"""
    cred, layer_w = ev["credibility"], ev["layer_weight"]
    if ev.get("is_rumor"):
        cred, layer_w = 0.2, min(layer_w, 0.3)
    score = ev["direction"] * ev["strength"] * cred * layer_w
    if ev.get("is_rumor") and ev.get("horizon") == "short":
        score *= SHORT_RUMOR_DAMP
    return score


def _parse_pub_date(value):
    """把 published_at / date 解析成 'YYYY-MM-DD'；無法解析回 None。"""
    if not value:
        return None
    s = str(value).strip().replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%Y-%m-%dT%H:%M:%S", "%Y%m%d"):
        try:
            return datetime.strptime(s[:len(fmt) + 6], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _stamp(item, today):
    """新增證據落帳時標記發布日。

    v1.9.3 修正：舊版寫死 `{**it, "date": today}`，完全忽略 `published_at`，
    結果「今天才被搜尋到的三週前新聞」会以滿分新鮮證據進帳，且永不衰減 →
    分數被陳舊訊息灌大。現以 published_at 為準；解析不出才回 today 並標
    `published_date_known=false`，讓報告可揭露（不靜默假裝是今天的訊息）。
    """
    out = dict(item)
    pub = _parse_pub_date(item.get("published_at") or item.get("date"))
    out["date"] = pub or today
    out["published_date_known"] = pub is not None
    # v1.12.1：published_at 非字串（datetime 物件）→ 轉字串，防 save_cards
    # 序列化中途失敗截斷熱檔。
    if out.get("published_at") is not None and not isinstance(out["published_at"], str):
        out["published_at"] = str(out["published_at"])
    return out


def _ev_key(ev):
    """證據去重鍵：正規化標題＋date＋horizon。

    v1.12 新增：去重原本只在技能層 B5（LLM 指揮、且比對欄位可能拿錯 history），
    merge_and_decay 直接 `evidence + dated` 接起來 → 重複證據重複計分。
    實測 2026-10-07 全池 62 筆重複，鴻海 20 筆中同標題 5 筆，tanh 虛胖
    3.1556→去重後 2.7381（+15%）。去重收斂進評分單一路徑。
    正規化：去空白摺疊＋trim＋小寫，容忍來源排版差異。
    """
    title = re.sub(r"\s+", " ", str(ev.get("title") or "")).strip().lower()
    return (title, ev.get("date"), ev.get("horizon", "short"))


def merge_and_decay(card, new_items, today=None):
    """衰減舊證據＋合併新增，回傳更新後卡片（未寫檔）。

    new_items: [{direction, strength, credibility, layer_weight,
                 is_rumor, horizon, source, title, published_at}]，
    LLM 只需給 4 欄＋horizon＋published_at。
    合併：分窗 Σ（舊衰減＋新）→ 除固定 BLEND_DIVISOR → 單次 tanh。
    新證據的衰減基準取 published_at（發布日），不是匯入日。
    """
    # v1.12.1：today 統一正規化為 'YYYY-MM-DD' 字串。實測有呼叫端傳
    # datetime.date 物件 → _decay strptime TypeError → 全 0 無警訊（同日
    # 另有 datetime 物件直寫熱檔使 json.dump 中途炸毀，皆為同一類型別禍害）。
    today = _parse_pub_date(today) or _today()
    # v1.12 去重（單一路徑內建）：舊證據先按 _ev_key 去重（保留先出現者，
    # 同鍵不同 direction 時以既有帳本為準），新證據與舊鍵撞車者不重複計分。
    # date 無法解析者補 date=today 並標 published_date_known=false（衰減行為
    # 不變——原本就 fallback today——但報告可計數揭露，不再靜默 date=None）。
    seen_keys = set()
    old_evidence = []
    for ev in card.get("evidence", []):
        # 先正規化 date（含非字串型別修復），再取去重鍵——否則 datetime 版與
        # 字串版同日會被當成不同鍵、去重漏接。
        ev_date = _parse_pub_date(ev.get("date") or ev.get("published_at"))
        if ev_date is None:
            ev = {**ev, "date": today, "published_date_known": False}
        elif not isinstance(ev.get("date"), str):
            # v1.12.1：date 是 datetime.date 等非字串（ad-hoc 直寫污染）
            # → 正規化，否則 save_cards 序列化會炸。
            ev = {**ev, "date": ev_date}
        k = _ev_key(ev)
        if k in seen_keys:
            continue
        seen_keys.add(k)
        old_evidence.append(ev)
    per_window_old = {"short": 0.0, "mid": 0.0, "long": 0.0}
    per_window_mass = {"short": 0.0, "mid": 0.0, "long": 0.0}
    for ev in old_evidence:
        h = ev.get("horizon", "short")
        sc = _score_evidence(ev)
        # 舊證據同樣優先用 date，其次 published_at（v1.9.3 前只認 date，
        # 導致僅有 published_at 的證據一律視為今日、永不衰減）
        ev_date = (_parse_pub_date(ev.get("date") or ev.get("published_at")) or today)
        per_window_old[h] = per_window_old.get(h, 0.0) + _decay(
            sc, ev_date, HALF_LIFE.get(h, 7), today)
        per_window_mass[h] = per_window_mass.get(h, 0.0) + _decay(
            abs(sc), ev_date, HALF_LIFE.get(h, 7), today)
    per_window_new = {"short": 0.0, "mid": 0.0, "long": 0.0}
    rumor_abs = 0.0
    dated = []
    # v1.12：新證據先 stamp 再以 _ev_key 對 seen_keys 去重——
    # 與既有證據同鍵（同標題/日期/窗）者直接跳過，不重複計分。
    stamped_new = []
    for it in new_items:
        ev = _stamp(it, today)
        k = _ev_key(ev)
        if k in seen_keys:
            continue
        seen_keys.add(k)
        stamped_new.append(ev)
    for ev in stamped_new:
        if ev.get("is_rumor"):
            rumor_abs += abs(_score_evidence(ev))
    # 傳聞 cap：若所有新增傳聞 |score| 總和 > RUMOR_CAP，整批等比縮放（分數與質量同源）
    rumor_scale = RUMOR_CAP / rumor_abs if rumor_abs > RUMOR_CAP else 1.0
    for ev in stamped_new:
        h = ev.get("horizon", "short")
        sc = _score_evidence(ev)
        if ev.get("is_rumor") and rumor_scale < 1.0:
            sc *= rumor_scale
        # v1.9.3：新增證據也要衰減。舊版靠「date 寫死 today」等於跳過衰減，
        # 配合 published_at→date 修正後若不同步衰減，今天才搜到的舊新聞會
        # 以滿分新鮮證據進帳（分數被灌大）。
        new_date = ev["date"]
        per_window_new[h] = per_window_new.get(h, 0.0) + _decay(
            sc, new_date, HALF_LIFE.get(h, 7), today)
        per_window_mass[h] = per_window_mass.get(h, 0.0) + _decay(
            abs(sc), new_date, HALF_LIFE.get(h, 7), today)
        dated.append(ev)
    totals = {h: per_window_old.get(h, 0.0) + per_window_new.get(h, 0.0)
              for h in ("short", "mid", "long")}
    mass = {h: round(per_window_mass.get(h, 0.0), 4) for h in ("short", "mid", "long")}
    # 窗生效條件（v1.9.3）：衰減後證據質量 ≥ MASS_MIN。
    # 舊條件（abs(totals)>0 or 曾有該窗證據）會讓「只含中性證據的窗」永遠算進
    # 平均、把分數往 0 拉；且除以生效窗數造成雙重稀釋。
    active = [h for h in ("short", "mid", "long") if mass[h] >= MASS_MIN]
    if not active:
        blended = 0.0
    else:
        blended = sum(WINDOW_WEIGHTS[h] * totals[h] for h in active) / BLEND_DIVISOR
    final_tanh = TANH_MAX * math.tanh(blended / TANH_SCALE)
    evidence = (old_evidence + dated)[-MAX_EVIDENCE:]
    neg_streak = card.get("neg_streak", 0) + 1 if blended < FLIP_THRESHOLD else 0
    thesis = card.get("thesis", 0)
    if blended > 0.5:
        thesis, neg_streak = 1, 0
    elif neg_streak >= 2:
        thesis = -1
    # 其餘維持原論述（遲滯，避免一日雜訊翻轉）
    drivers = [str(e.get("title") or e.get("summary", ""))[:30] for e in dated[-3:]] or card.get("drivers", [])
    # 保留卡片上本模組不管的欄位（name/layer/status/no_evidence/history…）。
    # v1.9.3 前回傳全新 dict，每輪會靜默抹掉這些欄位 → save_cards 寫回後欄位蒸發。
    _OWNED = {"code", "thesis", "strength", "sigma", "tanh", "window_sigma", "window_mass",
              "active_windows", "blend_divisor", "scoring_version", "drivers",
              "evidence", "updated", "neg_streak"}
    passthrough = {k: v for k, v in card.items() if k not in _OWNED}
    return {**passthrough,
            "code": card["code"], "thesis": thesis, "strength": round(abs(blended), 4),
            "sigma": round(blended, 4),
            "tanh": round(final_tanh, 4),
            "window_sigma": {h: round(totals[h], 4) for h in totals},
            "window_mass": mass,
            "active_windows": active,
            "blend_divisor": BLEND_DIVISOR,
            "scoring_version": SCORING_VERSION,
            "drivers": drivers, "evidence": evidence, "updated": today,
            "neg_streak": neg_streak}


def _history_keys():
    """冷檔既有鍵集合 (code, date, title, source)，供 append 去重。"""
    keys = set()
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    keys.add((e.get("code"), e.get("date"),
                              e.get("title"), e.get("source")))
                except ValueError:
                    continue
    except OSError:
        pass
    return keys


def save_cards(cards, today=None):
    """寫回熱檔＋冷檔全量追加＋自動封存。封存失敗不擋主流程。

    v1.12：冷檔由「每輪只 append evidence 尾 5 筆」改為**當輪卡片全量 evidence
    都過冷檔**，每筆帶 `run_date` 標記該證據在冷檔出現的輪次。舊版 [-5:] 使
    冷檔無法獨立重現當輪算分全量依據（稽核缺口，2026-10-07 討論確認）。
    去重仍以 (code, date, title, source) 為鍵：重複寫入不膨脹，全量補寫只會
    在「首見」時落一行。

    v1.12.1 原子寫入：先整份 `json.dumps` 序列化**預檢**（任何 datetime 等
    不可序列化物件在此就炸、原檔不動），再寫 tmp + `os.replace`。實測
    2026-10-07 舊版 json.dump 中途失敗 → 熱檔被截斷成 corrupt 檔、當場損毀。
    冷檔行也先預序列化完再一次 append，避免半行殘留破壞 JSONL。
    """
    today = str(today or _today())
    os.makedirs(STATE_DIR, exist_ok=True)
    data = {}
    if os.path.exists(CURRENT_PATH):
        with open(CURRENT_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    data.update(cards)
    # --- 預檢：整份序列化（失敗則尚未動任何檔案） ---
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    seen = _history_keys()
    cold_lines = []
    for code, card in cards.items():
        for ev in card.get("evidence", []):
            key = (code, ev.get("date"), ev.get("title"), ev.get("source"))
            if key in seen:
                continue
            seen.add(key)
            cold_lines.append(json.dumps({"code": code, "run_date": today, **ev},
                                         ensure_ascii=False))
    # --- 寫入：熱檔 tmp+replace 原子替換；冷檔一次 append ---
    tmp_path = CURRENT_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp_path, CURRENT_PATH)
    if cold_lines:
        with open(HISTORY_PATH, "a", encoding="utf-8") as f:
            f.write("\n".join(cold_lines) + "\n")
    try:
        _maybe_archive(today)
    except Exception:
        pass


def save_run_snapshot(cards, risk_metrics=None, weights=None, audit=None,
                      run_date=None, extra=None):
    """每輪評分快照：不可變 `output/state/runs/run_<YYYYMMDD>.json`（v1.12）。

    目的：讓「切齊歷史某日重算/稽核」變成讀檔，而不是事後拿報告表 tanh
    峰值＋被覆寫過的 risk_metrics 東拼西湊（2026-10-07 折騰一晚的根源）。

    - cards：**當輪算分後**的 {code: 卡片}（含 tanh/window_* 全欄）。
    - risk_metrics／weights／audit：當輪輸入與 portfolio.build_portfolio 產出。
    - 同日重跑：加時間戳副檔名 `run_<date>_<HHMMSS>.json`，不覆寫舊快照。
    - 快照只讀不寫回：本函式不修改 cards，也不會被 load_cards 讀取。
    """
    run_date = run_date or _today()
    runs_dir = os.path.join(STATE_DIR, "runs")
    os.makedirs(runs_dir, exist_ok=True)
    path = os.path.join(runs_dir, f"run_{run_date.replace('-', '')}.json")
    if os.path.exists(path):
        ts = datetime.now().strftime("%H%M%S")
        path = os.path.join(runs_dir,
                            f"run_{run_date.replace('-', '')}_{ts}.json")
    payload = {
        "run_date": run_date,
        "scoring_version": SCORING_VERSION,
        "snapshot_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "cards": cards,
        "risk_metrics": risk_metrics,
        "weights": weights,
        "audit": audit,
    }
    if extra:
        payload["extra"] = extra
    # v1.12.1：原子寫入（預序列化＋tmp+replace），同熱檔防中途炸毀。
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp_path, path)
    return path


def _maybe_archive(today):
    if not os.path.exists(HISTORY_PATH):
        return
    year = today[:4]
    if os.path.getsize(HISTORY_PATH) > ARCHIVE_BYTES or _archive_year_mismatch(year):
        os.rename(HISTORY_PATH, os.path.join(STATE_DIR, f"thesis_history_{year}.jsonl"))


def _archive_year_mismatch(year):
    # 冷檔首行日期年份與今年不同即跨年
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            first = f.readline()
        if not first:
            return False
        ev = json.loads(first)
        return str(ev.get("date", year))[:4] != year
    except (OSError, ValueError):
        return False


def query_flips(since, to_thesis=-1):
    """查自 since 起翻轉到 to_thesis 的股票（掃熱檔，當前卡片）。"""
    return sorted(c for c, card in load_cards().items()
                  if card.get("thesis") == to_thesis and card.get("updated", "") >= since)
