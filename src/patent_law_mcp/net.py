"""외부 HTTP 호출 단일 지점 (테스트에서 교체)."""

import logging
import time
from typing import Any, Callable

import httpx

from patent_law_mcp.config import remaining_budget

# httpx는 INFO 로그에 요청 URL 전체를 남긴다. KIPRIS ServiceKey·법령 OC가 쿼리에 들어가므로
# 서버 로그(예: Claude Desktop 로그 파일)에 인증키가 남지 않도록 WARNING 이상만 기록한다.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

USER_AGENT = "Mozilla/5.0 (compatible; patent-law-mcp/0.3; +https://github.com/kimjs3176-prog/patent-law-mcp)"


class BudgetExceeded(httpx.TimeoutException):
    """원격 요청 처리 시간 예산이 떨어져 외부 조회를 시작·계속하지 않음 (시간 초과로 보아 '확인 불가'로 처리)."""


DEFAULT_TIMEOUT = 20.0


def _clamp_timeout(kwargs: dict) -> float:
    """요청 전체에 쓸 수 있는 시간(초)을 돌려주고, 단계별 timeout도 그 안으로 줄입니다."""
    total = float(kwargs.get("timeout") or DEFAULT_TIMEOUT)
    left = remaining_budget()
    if left is not None:
        if left < 2:
            raise BudgetExceeded("요청 처리 시간 한도에 가까워 외부 조회를 생략했습니다", request=None)
        total = min(total, left - 1)
    kwargs["timeout"] = total
    return total


def _send(method: str, url: str, kwargs: dict) -> httpx.Response:
    """본문을 조각 단위로 읽으면서 전체 경과 시간을 확인합니다.

    httpx의 timeout은 연결·읽기 단계마다 따로 적용되어, 조금씩 흘려보내는 응답은 한도를 넘겨도 끊기지 않는다.
    """
    total = _clamp_timeout(kwargs)
    deadline = time.monotonic() + total
    headers = {"User-Agent": USER_AGENT, **(kwargs.pop("headers", None) or {})}
    with httpx.stream(method, url, headers=headers, **kwargs) as r:
        chunks = []
        for chunk in r.iter_bytes():
            chunks.append(chunk)
            if time.monotonic() > deadline:
                raise BudgetExceeded(f"응답이 {total:.0f}초 안에 끝나지 않았습니다", request=r.request)
        r._content = b"".join(chunks)  # noqa: SLF001 — 읽은 본문을 일반 Response처럼 쓰게 한다
    return r


def http_get(url: str, **kwargs: Any) -> httpx.Response:
    return _send("GET", url, kwargs)


def http_post(url: str, **kwargs: Any) -> httpx.Response:
    return _send("POST", url, kwargs)


RETRY_DELAYS = (1.0, 3.0)  # 일시적 오류 시 재시도 간격(초) — 시도는 최대 len+1회
TRANSIENT_STATUS = {429, 500, 502, 503, 504}


def is_transient(exc: BaseException) -> bool:
    """연결 끊김·시간 초과·일시적 응답 오류(429·5xx)만 재시도 대상으로 봅니다."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in TRANSIENT_STATUS
    return isinstance(exc, httpx.TransportError)


def request_with_retry(fn: Callable[[], httpx.Response], sleep: Callable[[float], None] = time.sleep) -> str:
    """fn()을 호출해 본문을 돌려주되, 일시적 오류면 RETRY_DELAYS 간격으로 다시 시도합니다."""
    for delay in (*RETRY_DELAYS, None):
        try:
            r = fn()
            r.raise_for_status()
            return r.text
        except Exception as e:  # noqa: BLE001
            if delay is None or not is_transient(e):
                raise
            left = remaining_budget()
            if left is not None and left < delay + 5:  # 다시 시도할 시간이 없으면 지금 실패로 끝낸다
                raise
            sleep(delay)
    raise AssertionError("unreachable")
