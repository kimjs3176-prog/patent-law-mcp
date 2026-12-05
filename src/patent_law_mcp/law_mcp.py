"""법제처 국가법령정보 MCP(https://www.law.go.kr/lawmcp) 호출 — 인증키 없이 법령 원문·시행예정 조회

이 서버는 일반 법령 조회를 직접 구현하지 않고 법제처가 운영하는 공식 MCP를 경유합니다.
- 응답은 MCP tools/call 결과의 첫 text(JSON 문자열)를 그대로 해석합니다.
- 일시적 접속 오류(연결 끊김·429·5xx)는 net.request_with_retry가 다시 시도합니다.
"""

import itertools
import json
from typing import Any, Dict

from patent_law_mcp import net
from patent_law_mcp.config import settings

ENDPOINT = "https://www.law.go.kr/lawmcp"
SOURCE_NAME = "법제처 국가법령정보 MCP"
_ids = itertools.count(1)


class LawMcpError(RuntimeError):
    """법제처 MCP 호출 실패. network=True면 접속 실패(확인 불가), False면 법제처가 답한 오류(찾지 못함·인자 오류 등)"""

    def __init__(self, message: str, network: bool = False):
        super().__init__(message)
        self.network = network


def call(tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    payload = {"jsonrpc": "2.0", "id": next(_ids), "method": "tools/call",
               "params": {"name": tool, "arguments": arguments}}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    try:
        text = net.request_with_retry(lambda: net.http_post(
            ENDPOINT, content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers, timeout=max(settings.request_timeout_seconds, 30)))
    except Exception as e:  # noqa: BLE001
        raise LawMcpError(f"{SOURCE_NAME} 접속 실패 ({type(e).__name__}: {e})"[:200], network=True) from e
    try:
        envelope = json.loads(text)
    except ValueError as e:
        raise LawMcpError(f"{SOURCE_NAME} 응답을 해석하지 못했습니다.", network=True) from e
    if "error" in envelope:
        raise LawMcpError(f"{SOURCE_NAME} 오류: {envelope['error'].get('message', envelope['error'])}")
    result = envelope.get("result") or {}
    content = result.get("content") or []
    body = content[0].get("text", "") if content else ""
    if result.get("isError"):
        raise LawMcpError(f"{SOURCE_NAME} 도구 오류({tool}): {body[:200]}")
    try:
        data = json.loads(body)
    except ValueError:
        raise LawMcpError(f"{SOURCE_NAME} {tool} 응답이 JSON이 아닙니다: {body[:120]}")
    if not isinstance(data, dict):
        raise LawMcpError(f"{SOURCE_NAME} {tool} 응답 형식이 예상과 다릅니다.")
    return data
