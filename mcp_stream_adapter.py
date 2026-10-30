"""
MCP Stream 轉接層 - Realtime event → SSE JSON 轉換
"""
import json
from logger import log


class RealtimeToSSEAdapter:
    """Realtime MCP 事件轉 SSE 格式"""

    @staticmethod
    def convert_mcp_to_sse(mcp_event: dict) -> dict:
        """
        將 mcp_client yield 的 MCP 事件轉成 SSE JSON 格式（前端可識別）。
        
        Input:
            - { "event_type": "text_delta", "content": "..." }
            - { "event_type": "tool_call", "tool_id": "...", "tool_name": "...", "arguments": {...} }
            - { "event_type": "done", "final_text": "...", "tool_calls_map": {...} }
            - { "event_type": "error", "error": "..." }
        
        Output:
            - { "type": "text_delta", "content": "..." }
            - { "type": "tool_start", "content": "..." }
            - { "type": "tool_call", "name": "...", "arguments": {...} }
            - { "type": "done" }
            - { "type": "error", "content": "..." }
        """
        event_type = mcp_event.get("event_type")

        if event_type == "text_delta":
            return {
                "type": "text_delta",
                "content": mcp_event.get("content", "")
            }

        elif event_type == "tool_call":
            return {
                "type": "tool_call",
                "name": mcp_event.get("tool_name", ""),
                "tool_id": mcp_event.get("tool_id", ""),
                "arguments": mcp_event.get("arguments", {})
            }

        elif event_type == "tool_result":
            return {
                "type": "tool_result",
                "tool_id": mcp_event.get("tool_id", ""),
                "content": mcp_event.get("content", "")
            }

        elif event_type == "done":
            return {
                "type": "done",
                "final_text": mcp_event.get("final_text", "")
            }

        elif event_type == "error":
            return {
                "type": "error",
                "content": f"API 呼叫失敗：{mcp_event.get('error', '')}"
            }

        elif event_type == "fallback":
            return {
                "type": "fallback",
                "from_provider": mcp_event.get("from_provider", ""),
                "from_model": mcp_event.get("from_model", ""),
                "to_provider": mcp_event.get("to_provider", ""),
                "to_model": mcp_event.get("to_model", ""),
                "label": mcp_event.get("label", ""),
                "reason": mcp_event.get("reason", ""),
            }

        else:
            log.warning(f"未知 MCP 事件類型：{event_type}")
            return {
                "type": "unknown",
                "data": mcp_event
            }

    @staticmethod
    def format_sse_line(sse_json: dict) -> str:
        """將 SSE JSON 轉成 SSE 格式的單行"""
        return f"data: {json.dumps(sse_json, ensure_ascii=False)}\n\n"
