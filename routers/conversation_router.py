"""
routers/conversation_router.py
對話歷史 API：
  GET    /api/conversations/list
  GET    /api/conversations/get
  DELETE /api/conversations/delete
  POST   /api/conversations/restore
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from logger import log
from conversation_manager import ConversationManager

router = APIRouter(tags=["conversations"])

_session_mgr = None

def init(session_mgr):
    global _session_mgr
    _session_mgr = session_mgr


@router.get("/api/conversations/list")
def list_conversations():
    convs = ConversationManager.list_conversations()
    return {"conversations": convs, "count": len(convs)}


@router.get("/api/conversations/get")
def get_conversation(conv_id: str):
    data = ConversationManager.get_conversation(conv_id)
    if data is None:
        return JSONResponse({"error": "對話不存在"}, status_code=404)
    return data


@router.delete("/api/conversations/delete")
def delete_conversation(conv_id: str):
    ok = ConversationManager.delete_conversation(conv_id)
    return {"ok": ok}


@router.post("/api/conversations/restore")
async def restore_conversation(request: Request):
    """
    將指定歷史對話載入到目前 session。
    1. 清空目前 session
    2. 注入歷史對話的 messages
    3. 記錄 saved_conv_id 供後續覆蓋儲存
    """
    body = await request.json()
    sid = body.get("sid", "default")
    conv_id = body.get("conv_id", "")

    data = ConversationManager.get_conversation(conv_id)
    if data is None:
        return JSONResponse({"error": "對話不存在"}, status_code=404)

    sess = _session_mgr.get_session(sid)
    _session_mgr.clear_session(sid)

    sess["messages"] = data.get("messages", [])
    sess["saved_conv_id"] = conv_id
    sess["provider"] = data.get("provider", sess.get("provider", ""))
    sess["model_name"] = data.get("model", sess.get("model_name", ""))
    sess["tool_stats"] = data.get("tool_stats", {})
    sess["start_time"] = data.get("created_at", sess.get("start_time", ""))

    log.info(f"對話已還原 [{conv_id}] 到 session [{sid}], 共 {len(sess['messages'])} 則訊息")

    return {"ok": True, "conv_id": conv_id, "message_count": len(sess["messages"])}
