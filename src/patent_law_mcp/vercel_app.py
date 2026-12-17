"""Vercel(서버리스) 배포용 ASGI 앱 — 저장소 맨 위 app.py가 이 모듈의 app을 내보냅니다.

서버리스 함수는 요청 사이에 프로세스 상태가 유지된다는 보장이 없으므로
요청마다 상태 없는(stateless) MCP 세션 관리자를 새로 띄워 처리하고, 응답은 JSON으로 돌려줍니다.
lifespan 이벤트에 의존하지 않습니다.

환경변수
- PATENT_LAW_MCP_TOKEN: 설정하면 모든 요청에 'Authorization: Bearer <토큰>'을 요구 (권장)
- PATENT_LAW_MCP_ALLOW_ANONYMOUS=1: 토큰 없이 공개 운영 (토큰을 설정하지 않았을 때 명시적으로 켜야 함)
- KIPRIS_API_KEY, LAW_OC, PATENT_LAW_MCP_PROFILE: 로컬 실행과 같음
- PATENT_LAW_MCP_CACHE: 비우면 Vercel에서는 /tmp/patent-law-mcp/cache.sqlite3 (쓰기 가능한 유일한 위치)
"""

import json
import time
import os
from pathlib import Path

if os.environ.get("VERCEL"):  # Vercel이 자동으로 넣는 변수. 함수 파일시스템은 /tmp만 쓸 수 있다
    os.environ.setdefault("PATENT_LAW_MCP_CACHE", "/tmp/patent-law-mcp/cache.sqlite3")

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

from patent_law_mcp.config import REQUEST_BUDGET_SECONDS, request_deadline, request_kipris_key  # noqa: E402
from patent_law_mcp.http_app import BearerAuthMiddleware  # noqa: E402
from patent_law_mcp.server import DISPLAY_NAME, mcp  # noqa: E402

MCP_PATHS = ("/mcp", "/mcp/")
PUBLIC_PATHS = ("", "/", "/status", "/status/")  # 토큰 없이 열리는 안내·상태 경로 (도구 실행 없음)
INDEX_HTML = (Path(__file__).parent / "web" / "index.html").read_bytes()
# 공개 HTTPS 배포에서는 DNS rebinding 보호(로컬 서버용)가 필요 없고, Vercel 도메인이 배포마다 달라 Host 검사를 끕니다.
_SECURITY = TransportSecuritySettings(enable_dns_rebinding_protection=False)


def _status() -> dict:
    from patent_law_mcp.policies.policy_manager import _baseline_verified_on

    token_set = bool(os.environ.get("PATENT_LAW_MCP_TOKEN", "").strip())
    anonymous = os.environ.get("PATENT_LAW_MCP_ALLOW_ANONYMOUS", "").strip().lower() in ("1", "true", "yes")
    return {
        "name": DISPLAY_NAME,
        "mcp_endpoint": "/mcp",
        "auth": "Bearer 토큰" if token_set else ("없음 (공개)" if anonymous else "미설정 — /mcp 요청이 거부됩니다"),
        "kipris_api_key": bool(os.environ.get("KIPRIS_API_KEY", "").strip()),
        "law_oc": bool(os.environ.get("LAW_OC", "").strip()),
        "profile": _effective_profile(),
        "tool_count": _tool_count(),
        "source_text_verified_on": _baseline_verified_on(),
    }


def _tool_count():
    tools = getattr(getattr(mcp, "_tool_manager", None), "_tools", None)  # FastMCP 내부 구조가 바뀌면 None
    return len(tools) if isinstance(tools, dict) else None


def _wants_html(scope) -> bool:
    accept = dict(scope.get("headers") or []).get(b"accept", b"").decode("latin-1")
    return "text/html" in accept


async def _send_html(send) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": [
        (b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"public, max-age=300"),
        (b"vary", b"Accept"),  # '/'는 Accept에 따라 HTML·JSON이 갈리므로 캐시가 둘을 섞지 않게
    ]})
    await send({"type": "http.response.body", "body": INDEX_HTML})


def _effective_profile() -> str:
    """정책 파일 덮어쓰기(PATENT_LAW_MCP_POLICY_FILE)까지 반영한 실제 적용 프로파일."""
    from patent_law_mcp.policies.policy_manager import policy_manager

    try:
        return policy_manager.profile
    except Exception as e:  # noqa: BLE001
        return f"설정 오류 ({type(e).__name__}) — PATENT_LAW_MCP_PROFILE·PATENT_LAW_MCP_POLICY_FILE 확인"


async def _send_json(send, status: int, body: dict, headers: list | None = None) -> None:
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json; charset=utf-8"), (b"cache-control", b"no-store"), (b"vary", b"Accept"),
        *(headers or []),
    ]})
    await send({"type": "http.response.body", "body": json.dumps(body, ensure_ascii=False).encode()})


async def mcp_app(scope, receive, send):
    if scope["type"] == "lifespan":  # 상태를 들고 있지 않으므로 할 일이 없다
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] != "http":
        return
    path = scope.get("path", "")
    if path in ("", "/") and _wants_html(scope):  # 브라우저: 주요 기능·사용 안내 페이지
        await _send_html(send)
        return
    if path in PUBLIC_PATHS:  # 프로그램·배포 확인: 설정 상태 JSON (토큰·키 값은 넣지 않음)
        await _send_json(send, 200, _status())
        return
    if path not in MCP_PATHS:
        await _send_json(send, 404, {"error": "not found", "mcp_endpoint": "/mcp"})
        return
    if scope.get("method") == "GET":
        # 무상태(stateless) 모드에는 서버→클라이언트 SSE 스트림이 없다. 응답 없이 60초를 기다리지 않게 바로 405를 준다
        await _send_json(send, 405, {"error": "method not allowed", "hint": "MCP 요청은 POST로 보내십시오"}, headers=[(b"allow", b"POST, DELETE")])
        return
    # 사용자가 커넥터 요청 헤더(x-api-key)로 보낸 본인 KIPRIS 키는 이 요청 처리 동안만 쓴다 (저장·기록하지 않음)
    user_key = dict(scope.get("headers") or []).get(b"x-api-key", b"").decode("latin-1").strip()
    token = request_kipris_key.set(user_key[:200])
    deadline_token = request_deadline.set(time.monotonic() + REQUEST_BUDGET_SECONDS)
    try:
        manager = StreamableHTTPSessionManager(app=mcp._mcp_server, json_response=True, stateless=True, security_settings=_SECURITY)
        async with manager.run():
            await manager.handle_request(scope, receive, send)
    finally:
        request_kipris_key.reset(token)
        request_deadline.reset(deadline_token)


def _public_status_or(protected):
    """안내 페이지·상태(/ , /status)는 토큰 없이 열어 두고, 나머지 경로만 보호한다."""

    async def app(scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "") in PUBLIC_PATHS:
            return await mcp_app(scope, receive, send)
        return await protected(scope, receive, send)

    return app


def build_app():
    token = os.environ.get("PATENT_LAW_MCP_TOKEN", "").strip()
    if token:
        return _public_status_or(BearerAuthMiddleware(mcp_app, token))
    if os.environ.get("PATENT_LAW_MCP_ALLOW_ANONYMOUS", "").strip().lower() in ("1", "true", "yes"):
        return mcp_app

    async def refuse(scope, receive, send):  # 설정 누락을 조용히 공개 운영으로 넘기지 않는다
        if scope["type"] == "lifespan" or (scope["type"] == "http" and scope.get("path", "") in PUBLIC_PATHS):
            return await mcp_app(scope, receive, send)
        if scope["type"] == "http":
            await _send_json(send, 503, {
                "error": "서버 설정 필요",
                "detail": "Vercel 환경변수에 PATENT_LAW_MCP_TOKEN을 설정하거나, 토큰 없이 공개하려면 PATENT_LAW_MCP_ALLOW_ANONYMOUS=1을 설정한 뒤 다시 배포하십시오.",
            })

    return refuse


app = build_app()
