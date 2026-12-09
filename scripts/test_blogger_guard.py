"""Blogger 防呆回歸測試（不需要 pytest）

驗證重點：
1. create_post 遇到近 7 天相似標題 → 阻止，並提示改用 update_post
2. create_post 帶 allow_duplicate=True → 允許建立
3. delete_post 未帶 confirm_delete → 拒絕
4. delete_post 建立未滿 10 分鐘 → 拒絕（即使 confirm_delete）
5. delete_post 帶 confirm_delete + force_delete_recent → 刪除、寫 audit、移除 index
6. update_post 保留原 post_id / URL，並同步 posts_index.json

執行：
    python scripts/test_blogger_guard.py
"""

import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

_spec = importlib.util.spec_from_file_location(
    "blogger_tool_under_test", os.path.join(BASE, "tools", "blogger_tool.py")
)
bt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bt)


def _now_iso(offset_seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).isoformat()


class _Exec:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class _Posts:
    def __init__(self, store):
        self.store = store
        self.deleted = []
        self.inserted = 0

    def list(self, **kwargs):
        return _Exec(lambda: {"items": list(self.store.values())})

    def get(self, blogId=None, postId=None, view=None):
        def _get():
            post = self.store.get(str(postId))
            if post is None:
                raise RuntimeError("404 Not Found")
            return post

        return _Exec(_get)

    def insert(self, blogId=None, body=None, isDraft=False):
        def _ins():
            self.inserted += 1
            pid = f"90000000000000{self.inserted:04d}"
            post = {
                "id": pid,
                "title": body.get("title"),
                "content": body.get("content"),
                "url": f"https://example.blogspot.com/{pid}.html",
                "status": "DRAFT" if isDraft else "LIVE",
                "published": _now_iso(),
                "updated": _now_iso(),
                "labels": body.get("labels") or [],
            }
            self.store[pid] = post
            return post

        return _Exec(_ins)

    def patch(self, blogId=None, postId=None, body=None):
        def _patch():
            post = self.store[str(postId)]
            post.update(body)
            post["updated"] = _now_iso()
            return post

        return _Exec(_patch)

    def delete(self, blogId=None, postId=None):
        def _del():
            self.deleted.append(str(postId))
            self.store.pop(str(postId), None)
            return {}

        return _Exec(_del)


class _Service:
    def __init__(self):
        self._posts = _Posts({})

    def posts(self):
        return self._posts


def main():
    tmp = tempfile.mkdtemp(prefix="blogger_guard_")
    try:
        bt._GOOGLE_OK = True
        bt.POST_INDEX_PATH = os.path.join(tmp, "posts_index.json")
        bt.DELETE_AUDIT_PATH = os.path.join(tmp, "blogger_delete_audit.jsonl")
        svc = _Service()
        bt._service = lambda: svc

        seed_id = "111"
        svc._posts.store[seed_id] = {
            "id": seed_id,
            "title": "美國未來 2 個月衰退機率 3.1% 續降、10Y-3M 陡峭 61bp",
            "url": "https://example.blogspot.com/old.html",
            "status": "LIVE",
            "published": _now_iso(-300),
            "updated": _now_iso(-300),
            "labels": ["總經", "衰退預測", "Fed", "美債", "ML模型"],
        }

        # 0. list_posts 會同步 index
        r = bt.blogger_manager(action="list_posts", blog_id="b1", max_results=20)
        assert "文章列表" in r, r
        index = json.load(open(bt.POST_INDEX_PATH, encoding="utf-8"))
        assert seed_id in index, index

        # 1. 相似標題 create_post 被阻止
        r = bt.blogger_manager(
            action="create_post",
            blog_id="b1",
            title="美國未來 2 個月衰退機率 3.1% 續降、10Y-3M 陡峭 61bp：ML 模型短期判讀",
            content="<p>x</p>",
            labels="總經, 衰退預測, Fed, 美債, ML模型",
        )
        assert "已阻止建立重複文章" in r, r
        assert "update_post" in r, r
        assert len(svc._posts.store) == 1, svc._posts.store

        # 2. allow_duplicate=True 可建立
        r = bt.blogger_manager(
            action="create_post",
            blog_id="b1",
            title="美國未來 2 個月衰退機率 3.1% 續降、10Y-3M 陡峭 61bp：ML 模型短期判讀",
            content="<p>x</p>",
            labels="總經, 衰退預測, Fed, 美債, ML模型",
            allow_duplicate=True,
        )
        assert "文章已建立" in r, r
        assert len(svc._posts.store) == 2

        # 3. 未帶 confirm_delete → 拒絕
        r = bt.blogger_manager(action="delete_post", blog_id="b1", post_id=seed_id)
        assert "已阻止刪除" in r and "confirm_delete" in r, r
        assert svc._posts.deleted == []

        # 4. 有 confirm_delete 但文章未滿 10 分鐘 → 拒絕
        r = bt.blogger_manager(
            action="delete_post", blog_id="b1", post_id=seed_id, confirm_delete=True
        )
        assert "建立未滿 10 分鐘" in r, r
        assert svc._posts.deleted == []

        # 5. force_delete_recent=True → 真的刪除，並寫 audit / 移除 index
        r = bt.blogger_manager(
            action="delete_post",
            blog_id="b1",
            post_id=seed_id,
            confirm_delete=True,
            force_delete_recent=True,
        )
        assert "文章已刪除" in r, r
        assert seed_id not in svc._posts.store
        audit = [
            json.loads(line)
            for line in open(bt.DELETE_AUDIT_PATH, encoding="utf-8").read().splitlines()
            if line.strip()
        ]
        assert [a["result"] for a in audit] == ["refused", "refused", "deleted"], audit
        index = json.load(open(bt.POST_INDEX_PATH, encoding="utf-8"))
        assert seed_id not in index, index

        # 6. update_post 保留 post_id / URL，並同步 index
        r = bt.blogger_manager(
            action="create_post",
            blog_id="b1",
            title="完全不同的新文章 ABC",
            content="<p>y</p>",
            labels="測試",
        )
        assert "文章已建立" in r, r
        new_id = [pid for pid in svc._posts.store if pid != seed_id][-1]
        old_url = svc._posts.store[new_id]["url"]
        r = bt.blogger_manager(
            action="update_post",
            blog_id="b1",
            post_id=new_id,
            title="完全不同的新文章 ABC（已修正）",
            content="<p>y2</p>",
            labels="測試, 更新",
        )
        assert "文章已更新" in r, r
        assert svc._posts.store[new_id]["url"] == old_url
        index = json.load(open(bt.POST_INDEX_PATH, encoding="utf-8"))
        assert index[new_id]["title"] == "完全不同的新文章 ABC（已修正）", index

        # 7. 查重失敗時仍可發布，但回覆要帶警告
        _orig_find = bt._find_duplicate_post

        def _boom(*args, **kwargs):
            raise RuntimeError("list API 暫時失敗")

        bt._find_duplicate_post = _boom
        try:
            r = bt.blogger_manager(
                action="create_post",
                blog_id="b1",
                title="查重失敗時的新文章 XYZ",
                content="<p>z</p>",
                labels="測試",
            )
        finally:
            bt._find_duplicate_post = _orig_find
        assert "重複文章檢查失敗" in r and "文章已建立" in r, r

        print("✅ Blogger 防呆回歸測試全部通過")
        print(f"   audit: {bt.DELETE_AUDIT_PATH}")
        print(f"   index: {bt.POST_INDEX_PATH}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
