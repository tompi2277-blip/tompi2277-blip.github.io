"""
Blogger 工具（Google Blogger API v3）

用途：
    - 讓 Agent 直接讀取 / 新增 / 修改 / 刪除 Blogger 文章
    - 憑證：
        * client secret：certs/client_secret_*.json（可用環境變數 BLOGGER_CLIENT_SECRET 覆寫）
        * OAuth token：data/blogger_token.json（首次需執行 action="authorize" 授權）
    - token 過期時會自動用 refresh token 更新並寫回。

注意：
    - create_post / update_post 的 content 必須是 HTML（Blogger API 規格）。
    - labels 可傳 list 或逗號分隔字串。
"""

import base64
import difflib
import glob
import json
import os
import re
from datetime import datetime, timedelta, timezone

from config import BASE_DIR

try:
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    _GOOGLE_OK = True
    _GOOGLE_IMPORT_ERROR = ""
except Exception as _e:  # pragma: no cover - 依賴缺失時降級
    _GOOGLE_OK = False
    _GOOGLE_IMPORT_ERROR = str(_e)

    class HttpError(Exception):
        pass

    class RefreshError(Exception):
        pass


SCOPES = ["https://www.googleapis.com/auth/blogger"]
TOKEN_PATH = os.path.join(BASE_DIR, "data", "blogger_token.json")
CERTS_DIR = os.path.join(BASE_DIR, "certs")
POST_INDEX_PATH = os.path.join(BASE_DIR, "output", "blogger_export", "posts_index.json")
DELETE_AUDIT_PATH = os.path.join(BASE_DIR, "logs", "blogger_delete_audit.jsonl")
DEFAULT_MAX_CONTENT_CHARS = 12000
_MAX_LIST_RESULTS = 50

# 防呆：避免「修改文章」被做成「刪除 + 重建」
DUPLICATE_LOOKBACK_DAYS = 7      # create_post 相似標題檢查範圍
DUPLICATE_TITLE_RATIO = 0.90     # 標題相似度門檻（幾乎相同）
DUPLICATE_FUZZY_RATIO = 0.70     # 標題略為相似 + 標籤重疊時的門檻
DUPLICATE_LABEL_OVERLAP = 3      # 標籤重疊數量門檻
RECENT_POST_GUARD_SECONDS = 600  # 建立未滿 10 分鐘禁止刪除（除非 force_delete_recent）


# ────────────────────────────────────────────────────────────
# 憑證 / token
# ────────────────────────────────────────────────────────────

def _find_client_secret() -> str:
    """找出 client secret JSON：環境變數優先，其次 certs/ 與專案根目錄。"""
    env = (os.getenv("BLOGGER_CLIENT_SECRET") or "").strip()
    if env:
        return env if os.path.isabs(env) else os.path.join(BASE_DIR, env)

    for pattern in (
        os.path.join(CERTS_DIR, "client_secret_*.json"),
        os.path.join(BASE_DIR, "client_secret_*.json"),
    ):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[0]
    return ""


def _default_blog_id() -> str:
    """從環境變數讀預設 blog_id，讓 Agent 不必每次傳。"""
    return (os.getenv("BLOGGER_BLOG_ID") or "").strip()


def _resolve_local_path(path: str) -> str:
    """把相對路徑解析到專案根目錄；絕對路徑原樣回傳。"""
    if not path:
        return ""
    return path if os.path.isabs(path) else os.path.join(BASE_DIR, path)


def _upload_image(image_path: str) -> str:
    """把本機圖片上傳到 imgbb，回傳可直接內嵌的 URL。"""
    key = (os.getenv("IMGBB_API_KEY") or "").strip()
    if not key:
        return (
            "❌ 未設定 IMGBB_API_KEY，無法上傳圖片。\n"
            "請到 https://api.imgbb.com/ 申請免費 API key，寫入 .env：\n"
            "IMGBB_API_KEY=你的key"
        )
    if not image_path:
        return "❌ upload_image 需要 image_path（例如 output/chart.png）。"

    full_path = _resolve_local_path(image_path)
    if not os.path.exists(full_path):
        return f"❌ 找不到圖片：{full_path}"

    try:
        with open(full_path, "rb") as f:
            encoded = base64.b64encode(f.read()).decode("ascii")
    except Exception as e:
        return f"❌ 讀取圖片失敗：{e}"

    try:
        import requests

        resp = requests.post(
            "https://api.imgbb.com/1/upload",
            data={
                "key": key,
                "image": encoded,
                "name": os.path.splitext(os.path.basename(full_path))[0],
            },
            timeout=60,
        )
        payload = resp.json()
        if resp.status_code != 200 or not payload.get("success"):
            err = payload.get("error", {}).get("message") or resp.text[:300]
            return f"❌ imgbb 上傳失敗（HTTP {resp.status_code}）：{err}"
        data = payload.get("data", {})
        return "✅ 圖片已上傳\n" + json.dumps(
            {
                "url": data.get("url"),
                "display_url": data.get("display_url"),
                "thumb_url": (data.get("thumb") or {}).get("url"),
                "delete_url": data.get("delete_url"),
            },
            ensure_ascii=False,
            indent=2,
        )
    except Exception as e:
        return f"❌ imgbb 上傳失敗：{type(e).__name__}: {e}"


def _save_credentials(creds) -> None:
    os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
    with open(TOKEN_PATH, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    try:
        os.chmod(TOKEN_PATH, 0o600)
    except Exception:
        pass


def _load_credentials(allow_missing: bool = False):
    """載入 token；必要時自動 refresh。allow_missing=True 時，沒有 token 回傳 None。"""
    if not _GOOGLE_OK:
        raise RuntimeError(f"Google API 套件匯入失敗：{_GOOGLE_IMPORT_ERROR}")

    creds = None
    if os.path.exists(TOKEN_PATH):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
        except Exception:
            creds = None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_credentials(creds)
        except RefreshError as e:
            raise RuntimeError(
                "token 更新失敗（可能已過期或被撤銷），請重新執行 action='authorize'。"
                f" 原始錯誤：{e}"
            ) from e

    if creds and creds.valid:
        return creds

    if allow_missing:
        return None
    raise RuntimeError(
        "尚未完成 Blogger 授權。請先執行 blogger_manager(action='authorize')，"
        "在瀏覽器登入並允許存取。"
    )


def _service():
    return build("blogger", "v3", credentials=_load_credentials())


# ────────────────────────────────────────────────────────────
# 共用小工具
# ────────────────────────────────────────────────────────────

def _normalize_labels(labels):
    if labels is None:
        return None
    if isinstance(labels, (list, tuple)):
        cleaned = [str(x).strip() for x in labels if str(x).strip()]
        return cleaned or None
    cleaned = [x.strip() for x in str(labels).split(",") if x.strip()]
    return cleaned or None


def _post_summary(post: dict, include_content: bool = False,
                  max_chars: int = DEFAULT_MAX_CONTENT_CHARS) -> dict:
    summary = {
        "id": post.get("id"),
        "title": post.get("title"),
        "url": post.get("url"),
        "status": post.get("status"),
        "published": post.get("published"),
        "updated": post.get("updated"),
        "labels": post.get("labels") or [],
        "author": (post.get("author") or {}).get("displayName"),
        "comment_count": (post.get("replies") or {}).get("totalItems", 0),
    }
    if include_content:
        content = post.get("content") or ""
        try:
            limit = max(200, int(max_chars or DEFAULT_MAX_CONTENT_CHARS))
        except Exception:
            limit = DEFAULT_MAX_CONTENT_CHARS
        if len(content) > limit:
            summary["content"] = content[:limit]
            summary["content_truncated"] = True
            summary["content_full_length"] = len(content)
        else:
            summary["content"] = content
    return summary


# ────────────────────────────────────────────────────────────
# 發布索引 / 刪除稽核 / 重複偵測
# ────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _normalize_title(text: str) -> str:
    """去掉空白與標點，讓「同一篇文章」的標題比對不受格式影響。"""
    text = (text or "").lower()
    text = re.sub(r"[\s\u3000]+", "", text)
    text = re.sub(r"[「」『』【】\[\]（）()〈〉《》<>\"'`~!@#$%^&*_+=|\\/:;,.?，。、；：！？…—–\-]", "", text)
    return text


def _title_similarity(a: str, b: str) -> float:
    na, nb = _normalize_title(a), _normalize_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _post_age_seconds(post: dict):
    dt = _parse_dt(post.get("published") or post.get("updated"))
    if not dt:
        return None
    return (datetime.now(timezone.utc) - dt).total_seconds()


def _read_index() -> dict:
    try:
        if os.path.exists(POST_INDEX_PATH):
            with open(POST_INDEX_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_index(index: dict) -> None:
    try:
        os.makedirs(os.path.dirname(POST_INDEX_PATH), exist_ok=True)
        with open(POST_INDEX_PATH, "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _sync_index_many(posts) -> None:
    """把 create/update/list/get 的文章寫進 posts_index.json，供新對話查 post_id。"""
    index = _read_index()
    changed = False
    for post in posts or []:
        pid = str(post.get("id") or "").strip()
        if not pid:
            continue
        index[pid] = {
            "title": post.get("title"),
            "published": post.get("published"),
            "updated": post.get("updated"),
            "labels": post.get("labels") or [],
            "url": post.get("url"),
            "status": post.get("status"),
        }
        changed = True
    if changed:
        _write_index(index)


def _sync_index(post: dict) -> None:
    _sync_index_many([post])


def _remove_from_index(post_id: str) -> None:
    index = _read_index()
    if str(post_id) in index:
        index.pop(str(post_id), None)
        _write_index(index)


def _audit_delete(entry: dict) -> None:
    try:
        os.makedirs(os.path.dirname(DELETE_AUDIT_PATH), exist_ok=True)
        with open(DELETE_AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _find_duplicate_post(service, blog_id: str, title: str, labels):
    """在近 N 天文章中找出與 title 高度相似的一篇，避免重複建立。"""
    title = (title or "").strip()
    if not title:
        return None
    labels = set(labels or [])
    cutoff = datetime.now(timezone.utc) - timedelta(days=DUPLICATE_LOOKBACK_DAYS)
    resp = service.posts().list(
        blogId=blog_id,
        maxResults=_MAX_LIST_RESULTS,
        fetchBodies=False,
        orderBy="PUBLISHED",
        view="ADMIN",
    ).execute()
    best = None
    for post in resp.get("items", []) or []:
        dt = _parse_dt(post.get("published") or post.get("updated"))
        if dt and dt < cutoff:
            continue
        ratio = _title_similarity(title, post.get("title") or "")
        overlap = len(labels & set(post.get("labels") or []))
        is_dup = ratio >= DUPLICATE_TITLE_RATIO or (
            ratio >= DUPLICATE_FUZZY_RATIO and overlap >= DUPLICATE_LABEL_OVERLAP
        )
        if is_dup and (best is None or ratio > best[1]):
            best = (post, ratio, overlap)
    return best


def _format_http_error(e: Exception) -> str:
    resp = getattr(e, "resp", None)
    status = getattr(resp, "status", None)
    try:
        body = e.content.decode("utf-8", "replace")  # type: ignore[attr-defined]
    except Exception:
        body = str(e)

    if "has not been used in project" in body or "accessNotConfigured" in body:
        return (
            "❌ Blogger API 尚未在 Google Cloud 專案中啟用。\n"
            "請到 GCP Console →「API 和服務」→「媒體庫」搜尋 Blogger API v3 並啟用，"
            "等待幾分鐘後再試。\n"
            f"原始錯誤：{body[:600]}"
        )
    if status == 401 or "invalid_grant" in body:
        return (
            "❌ 授權失效（invalid_grant / 401）。請刪除 "
            f"{TOKEN_PATH} 後重新執行 action='authorize'。\n"
            f"原始錯誤：{body[:600]}"
        )
    if status == 403 and "insufficientPermissions" in body:
        return (
            "❌ 權限不足：目前 token 沒有完整的 Blogger 權限。"
            "請重新執行 action='authorize'（scope: .../auth/blogger）。\n"
            f"原始錯誤：{body[:600]}"
        )
    if status == 404:
        return (
            "❌ 找不到資源：blog_id 或 post_id 可能錯誤，或該文章已被刪除。\n"
            f"原始錯誤：{body[:600]}"
        )
    return f"❌ Blogger API 錯誤（HTTP {status}）：{body[:900]}"


# ────────────────────────────────────────────────────────────
# 動作
# ────────────────────────────────────────────────────────────

def _status() -> str:
    info = {
        "client_secret": _find_client_secret() or None,
        "token_path": TOKEN_PATH,
        "token_exists": os.path.exists(TOKEN_PATH),
        "default_blog_id": _default_blog_id() or None,
        "imgbb_configured": bool((os.getenv("IMGBB_API_KEY") or "").strip()),
        "authorized": False,
    }
    if info["token_exists"]:
        try:
            creds = _load_credentials(allow_missing=True)
            if creds:
                info["authorized"] = bool(creds.valid)
                info["has_refresh_token"] = bool(getattr(creds, "refresh_token", None))
                expiry = getattr(creds, "expiry", None)
                info["expiry"] = expiry.isoformat() if expiry else None
                info["scopes"] = getattr(creds, "scopes", None)
        except Exception as e:
            info["error"] = str(e)
    if not info["client_secret"]:
        info["hint"] = "找不到 client secret，請放到 certs/client_secret_*.json 或設定 BLOGGER_CLIENT_SECRET。"
    elif not info["authorized"]:
        info["hint"] = "尚未授權，請執行 action='authorize'。"
    return "ℹ️ Blogger 授權狀態\n" + json.dumps(info, ensure_ascii=False, indent=2)


def _authorize() -> str:
    if not _GOOGLE_OK:
        return f"❌ Google API 套件匯入失敗：{_GOOGLE_IMPORT_ERROR}"
    secret = _find_client_secret()
    if not secret:
        return (
            "❌ 找不到 client secret。請將 client_secret_*.json 放入 "
            f"{CERTS_DIR}，或設定環境變數 BLOGGER_CLIENT_SECRET。"
        )
    flow = InstalledAppFlow.from_client_secrets_file(secret, SCOPES)
    creds = flow.run_local_server(
        port=0,
        open_browser=True,
        authorization_prompt_message="請在瀏覽器完成 Google 授權（登入並按「允許」）…",
        success_message="授權完成，可以關閉這個頁面回到 Agent。",
    )
    _save_credentials(creds)
    return f"✅ Blogger 授權完成，token 已儲存：{TOKEN_PATH}"


def blogger_manager(
    action: str = "status",
    blog_id: str = "",
    post_id: str = "",
    title: str = "",
    content: str = "",
    labels=None,
    max_results: int = 10,
    page_token: str = "",
    status: str = "",
    order_by: str = "published",
    is_draft: bool = False,
    max_chars: int = DEFAULT_MAX_CONTENT_CHARS,
    view: str = "ADMIN",
    publish_at: str = "",
    image_path: str = "",
    confirm_delete: bool = False,
    force_delete_recent: bool = False,
    allow_duplicate: bool = False,
) -> str:
    """Blogger 網誌管理：status / authorize / list_blogs / list_posts /
    get_post / create_post / update_post / delete_post / upload_image。"""
    if not _GOOGLE_OK:
        return (
            "❌ Google API 套件未安裝或匯入失敗："
            f"{_GOOGLE_IMPORT_ERROR}\n"
            "請先 install_package('google-api-python-client') 與 "
            "install_package('google-auth-oauthlib')。"
        )

    action = (action or "status").strip().lower()
    blog_id = (blog_id or _default_blog_id()).strip()

    try:
        if action == "status":
            return _status()

        if action == "authorize":
            return _authorize()

        if action == "upload_image":
            return _upload_image(image_path)

        service = _service()

        if action == "list_blogs":
            resp = service.blogs().listByUser(userId="self").execute()
            blogs = [
                {
                    "id": b.get("id"),
                    "name": b.get("name"),
                    "url": b.get("url"),
                    "description": b.get("description"),
                    "post_count": (b.get("posts") or {}).get("totalItems", 0),
                    "published": b.get("published"),
                    "updated": b.get("updated"),
                }
                for b in resp.get("items", [])
            ]
            return (
                f"✅ 找到 {len(blogs)} 個網誌\n"
                + json.dumps(blogs, ensure_ascii=False, indent=2)
            )

        if action in ("list_posts", "posts"):
            if not blog_id:
                return "❌ list_posts 需要 blog_id（可先用 action='list_blogs' 取得）。"
            try:
                limit = min(max(int(max_results or 10), 1), _MAX_LIST_RESULTS)
            except Exception:
                limit = 10
            order_value = str(order_by or "published").strip().upper()
            if order_value not in ("PUBLISHED", "UPDATED", "ORDER_BY_UNSPECIFIED"):
                order_value = "PUBLISHED"
            view_value = str(view or "ADMIN").strip().upper()
            if view_value not in ("READER", "AUTHOR", "ADMIN"):
                view_value = "ADMIN"
            kwargs = {
                "blogId": blog_id,
                "maxResults": limit,
                "fetchBodies": False,
                "orderBy": order_value,
                "view": view_value,
            }
            if page_token:
                kwargs["pageToken"] = page_token
            if status:
                status_value = str(status).strip().upper()
                if status_value in ("LIVE", "DRAFT", "SCHEDULED", "SOFT_TRASHED"):
                    kwargs["status"] = status_value
            lbl = _normalize_labels(labels)
            if lbl:
                kwargs["labels"] = ",".join(lbl)

            resp = service.posts().list(**kwargs).execute()
            items = resp.get("items", []) or []
            _sync_index_many(items)
            posts = [_post_summary(p) for p in items]
            payload = {
                "blog_id": blog_id,
                "count": len(posts),
                "next_page_token": resp.get("nextPageToken"),
                "posts": posts,
            }
            return "✅ 文章列表\n" + json.dumps(payload, ensure_ascii=False, indent=2)

        if action == "get_post":
            if not blog_id or not post_id:
                return "❌ get_post 需要 blog_id 與 post_id。"
            view_value = str(view or "ADMIN").strip().upper()
            if view_value not in ("READER", "AUTHOR", "ADMIN"):
                view_value = "ADMIN"
            post = service.posts().get(
                blogId=blog_id, postId=post_id, view=view_value
            ).execute()
            _sync_index(post)
            payload = _post_summary(post, include_content=True, max_chars=max_chars)
            return "✅ 文章內容\n" + json.dumps(payload, ensure_ascii=False, indent=2)

        if action == "create_post":
            if not blog_id:
                return "❌ create_post 需要 blog_id。"
            if not title.strip():
                return "❌ create_post 需要 title。"
            if not content.strip():
                return "❌ create_post 需要 content（HTML）。"
            lbl = _normalize_labels(labels)
            if not allow_duplicate:
                try:
                    dup = _find_duplicate_post(service, blog_id, title, lbl)
                except Exception as e:
                    # 查重失敗不阻擋發布，但要在回覆中註明，方便追查
                    dup = None
                    dup_check_error = str(e)
                else:
                    dup_check_error = ""
                if dup:
                    dup_post, ratio, overlap = dup
                    return (
                        "⚠️ 已阻止建立重複文章：近 7 天內已有高度相似的文章。\n"
                        f"post_id: {dup_post.get('id')}\n"
                        f"標題: {dup_post.get('title')}\n"
                        f"網址: {dup_post.get('url')}\n"
                        f"相似度: {ratio:.2f}；共同標籤數: {overlap}\n\n"
                        "請改用 blogger_manager(action='update_post', post_id='...', "
                        "title=..., content=..., labels=...) 更新原文章，保留原網址。\n"
                        "若確定要建立另一篇重複文章，請帶 allow_duplicate=true。"
                    )
            else:
                dup_check_error = ""
            body = {"title": title, "content": content}
            if lbl:
                body["labels"] = lbl
            if publish_at and not is_draft:
                try:
                    dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt <= datetime.now(timezone.utc):
                        return (
                            "❌ publish_at 必須是未來時間（RFC3339，例如 "
                            "2026-12-07T08:00:00+08:00）。"
                        )
                    body["published"] = dt.isoformat()
                except ValueError:
                    return (
                        "❌ publish_at 格式錯誤，請用 RFC3339，例如 "
                        "2026-12-07T08:00:00+08:00。"
                    )
            created = service.posts().insert(
                blogId=blog_id, body=body, isDraft=bool(is_draft)
            ).execute()
            _sync_index(created)
            payload = _post_summary(created)
            warnings = []
            if dup_check_error:
                warnings.append(
                    f"⚠️ 重複文章檢查失敗，已跳過查重直接建立：{dup_check_error[:300]}"
                )
            prefix = ("\n".join(warnings) + "\n") if warnings else ""
            return prefix + "✅ 文章已建立\n" + json.dumps(payload, ensure_ascii=False, indent=2)

        if action == "update_post":
            if not blog_id or not post_id:
                return "❌ update_post 需要 blog_id 與 post_id。"
            body = {}
            if title.strip():
                body["title"] = title
            if content.strip():
                body["content"] = content
            lbl = _normalize_labels(labels)
            if lbl is not None:
                body["labels"] = lbl
            if not body:
                return "❌ update_post 沒有提供任何要更新的欄位（title / content / labels）。"
            updated = service.posts().patch(
                blogId=blog_id, postId=post_id, body=body
            ).execute()
            _sync_index(updated)
            payload = _post_summary(updated)
            return "✅ 文章已更新\n" + json.dumps(payload, ensure_ascii=False, indent=2)

        if action == "delete_post":
            if not blog_id or not post_id:
                return "❌ delete_post 需要 blog_id 與 post_id。"
            post = service.posts().get(
                blogId=blog_id, postId=post_id, view="ADMIN"
            ).execute()
            age = _post_age_seconds(post)
            audit_base = {
                "timestamp": _now_iso(),
                "action": "delete_post",
                "blog_id": blog_id,
                "post_id": post_id,
                "title": post.get("title"),
                "url": post.get("url"),
                "published": post.get("published"),
                "age_seconds": int(age) if age is not None else None,
            }
            if not confirm_delete:
                _audit_delete({**audit_base, "result": "refused",
                               "reason": "missing_confirm_delete"})
                return (
                    "❌ 已阻止刪除：delete_post 需要使用者明確確認。\n"
                    "若只是要修改內容，請改用 blogger_manager(action='update_post', "
                    "post_id='...', ...)，會保留原網址與 post_id。\n"
                    "若確定要永久刪除這篇文章，請先向使用者確認，"
                    "再以 confirm_delete=true 重新呼叫。"
                )
            if (age is not None and age < RECENT_POST_GUARD_SECONDS
                    and not force_delete_recent):
                _audit_delete({**audit_base, "result": "refused",
                               "reason": "recently_created"})
                return (
                    "❌ 已阻止刪除：這篇文章建立未滿 10 分鐘。\n"
                    "若是要修正內容，請改用 update_post（保留 URL 與 post_id）；"
                    "禁止用「刪除 + 重建」的方式改文章。\n"
                    "若確定要刪除剛建立的文章，請帶 force_delete_recent=true。"
                )
            service.posts().delete(blogId=blog_id, postId=post_id).execute()
            _remove_from_index(post_id)
            _audit_delete({**audit_base, "result": "deleted"})
            return f"✅ 文章已刪除（blog_id={blog_id}, post_id={post_id}）"

        return (
            f"❌ 不支援的 action：{action}。"
            "可用：status / authorize / list_blogs / list_posts / get_post / "
            "create_post / update_post / delete_post / upload_image"
        )

    except HttpError as e:
        return _format_http_error(e)
    except RuntimeError as e:
        return f"❌ {e}"
    except Exception as e:
        return f"❌ Blogger 工具執行失敗：{type(e).__name__}: {e}"
