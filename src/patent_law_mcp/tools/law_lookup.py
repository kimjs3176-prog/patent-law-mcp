"""법령 조문 조회

- search_laws: 법령(target=law)·행정규칙(target=admrul) 목록 검색
- get_law_article: 법령명 + 조문 번호로 현행 조문 원문(항·호 포함) 조회

인증키(LAW_OC)가 없으면 법제처 국가법령정보 MCP(https://www.law.go.kr/lawmcp)를 경유합니다 — 법령은 키 없이 조회됩니다.
LAW_OC가 있으면 국가법령정보 공동활용 Open API를 씁니다. 행정규칙(고시 등) 검색은 Open API에만 있어 LAW_OC가 필요합니다.
OC는 open.law.go.kr에서 Open API 사용 신청 후 받은 아이디이며, 신청 시 호출할 서버의 IP·도메인을 등록해야 합니다.
"""

import os
import re
from typing import Annotated, Any, Dict, List, Literal, Optional

import httpx
from pydantic import Field

from patent_law_mcp import cache, law_mcp, net
from patent_law_mcp.config import settings

LAW_API = "https://www.law.go.kr/DRF"
LAW_SITE = "https://www.law.go.kr"


def _oc() -> str:
    return os.environ.get("LAW_OC", "").strip()


def _need_oc() -> Dict[str, Any]:
    return {
        "found": False,
        "error": "행정규칙(고시·훈령·예규) 검색에는 국가법령정보 공동활용 OC가 필요합니다 (환경변수 LAW_OC). 법령(kind='law')은 키 없이 조회됩니다.",
        "how_to": "open.law.go.kr에서 회원가입 후 Open API 사용 신청(무료) 시 호출 서버의 IP·도메인을 등록하고, 받은 아이디를 LAW_OC로 설정하십시오.",
    }


def _public_law_link(mst: Any) -> str:
    """API가 주는 상세링크에는 서버의 OC가 들어 있어 응답에 노출되므로, OC가 없는 공개 원문 주소를 만든다."""
    return f"{LAW_SITE}/LSW/lsInfoP.do?lsiSeq={mst}" if str(mst or "").strip() else ""


def _public_admrul_link(seq: Any) -> str:
    return f"{LAW_SITE}/LSW/admRulInfoP.do?admRulSeq={seq}" if str(seq or "").strip() else ""


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _get_json(endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
    try:
        resp = net.http_get(f"{LAW_API}/{endpoint}", params={"OC": _oc(), "type": "JSON", **params},
                            timeout=settings.request_timeout_seconds)
    except httpx.HTTPError as e:
        raise LookupError(f"법령 API 접속 실패 ({type(e).__name__})")
    if resp.status_code != 200:
        raise LookupError(f"법령 API 응답 오류 (HTTP {resp.status_code})")
    try:
        data = resp.json()
    except ValueError:
        raise LookupError("법령 API 응답을 JSON으로 해석하지 못했습니다.")
    if isinstance(data, dict) and "result" in data and "msg" in data:
        raise LookupError(f"{data['result']} {data['msg']}")
    return data


def _search(query: str, target: str, display: int) -> List[Dict[str, Any]]:
    data = _get_json("lawSearch.do", {"target": target, "query": query, "display": display})
    if target == "law":
        rows = _as_list((data.get("LawSearch") or {}).get("law"))
        return [{
            "name": r.get("법령명한글", ""),
            "kind": r.get("법령구분명", ""),
            "mst": r.get("법령일련번호", ""),
            "law_id": r.get("법령ID", ""),
            "effective_date": r.get("시행일자", ""),
            "promulgation_date": r.get("공포일자", ""),
            "ministry": r.get("소관부처명", ""),
            "link": _public_law_link(r.get("법령일련번호")),
        } for r in rows]
    rows = _as_list((data.get("AdmRulSearch") or {}).get("admrul"))
    return [{
        "name": r.get("행정규칙명", ""),
        "kind": r.get("행정규칙종류", ""),
        "id": r.get("행정규칙일련번호", ""),
        "issued_date": r.get("발령일자", ""),
        "effective_date": r.get("시행일자", ""),
        "ministry": r.get("소관부처명", ""),
        "link": _public_admrul_link(r.get("행정규칙일련번호")),
    } for r in rows]


def _normalize_law_name(name: str) -> str:
    """법령명의 가운뎃점은 공식 표기 'ㆍ'(U+318D)로 맞춘다: '처분·관리'로 적어도 '처분ㆍ관리'와 같은 법령으로 찾는다."""
    name = re.sub(r"[·・‧•･]", "ㆍ", name.strip()).strip("「」『』<> ")
    compact = re.sub(r"\s+", "", name)
    for short, full in _LAW_ABBREVIATIONS.items():
        for suffix in ("", "시행령", "시행규칙"):
            if compact == short + suffix:
                return f"{full} {suffix}".strip()
    return re.sub(r"(?<=[법률정])(시행령|시행규칙)$", r" \1", name)  # '발명진흥법시행령'


_INVENTION_REGULATION = "국가공무원 등 직무발명의 처분ㆍ관리 및 보상 등에 관한 규정"
# 실무에서 줄여 부르는 법령명 → 정식 명칭 (줄임말로는 법제처가 정확히 찾지 못함)
_LAW_ABBREVIATIONS = {
    "기술이전법": "기술의 이전 및 사업화 촉진에 관한 법률",
    "기술이전촉진법": "기술의 이전 및 사업화 촉진에 관한 법률",
    "국가계약법": "국가를 당사자로 하는 계약에 관한 법률",
    "지방계약법": "지방자치단체를 당사자로 하는 계약에 관한 법률",
    "부정경쟁방지법": "부정경쟁방지 및 영업비밀보호에 관한 법률",
    "직무발명규정": _INVENTION_REGULATION,
    "국가직무발명규정": _INVENTION_REGULATION,
    "공무원직무발명규정": _INVENTION_REGULATION,
    "국가공무원직무발명규정": _INVENTION_REGULATION,
}


def search_laws(
    query: Annotated[str, Field(min_length=1, max_length=100)],
    kind: Literal["law", "admrul"] = "law",
    page_size: Annotated[int, Field(ge=1, le=50)] = 10,
) -> Dict[str, Any]:
    """국가법령정보센터에서 법령 또는 행정규칙(고시·훈령·예규)을 검색합니다.

    Args:
        query: 법령명 검색어 (예: "특허법", "직무발명", "기술의 이전")
        kind: "law"(법률·대통령령·부령) 또는 "admrul"(행정규칙: 고시 등)
        page_size: 결과 건수
    """
    query = _normalize_law_name(query)
    if not _oc():
        if kind != "law":
            return _need_oc()
        return _search_via_law_mcp(query, page_size)
    try:
        rows = _search(query, kind, page_size)
    except LookupError as e:
        if kind == "law":  # 인증키 거부·접속 실패 시 인증키 없는 법제처 MCP로 한 번 더 찾는다
            fallback = _search_via_law_mcp(query, page_size)
            if fallback.get("found"):
                return fallback | {"note": f"Open API 조회 실패({e})로 법제처 국가법령정보 MCP 결과를 보여 줍니다."}
        return {"found": False, "error": str(e)}
    return {"found": bool(rows), "source": "국가법령정보 공동활용 Open API", "query": query, "kind": kind, "results": rows}


def _search_via_law_mcp(query: str, page_size: int) -> Dict[str, Any]:
    try:
        data = law_mcp.call("search_law_name", {"query": query, "display": page_size})
    except law_mcp.LawMcpError as e:
        return {"found": False, "error": str(e)}
    rows = [{
        "name": r.get("법령명", ""),
        "kind": r.get("법령구분", ""),
        "mst": r.get("MST", ""),
        "effective_date": r.get("시행일자", ""),
        "promulgation_date": r.get("공포일자", ""),
        "ministry": r.get("소관부처", ""),
        "link": _public_law_link(r.get("MST")),
    } for r in _as_list(data.get("결과")) if isinstance(r, dict)]
    compact = re.sub(r"\s+", "", query)
    rows.sort(key=lambda r: re.sub(r"\s+", "", r["name"]) != compact)  # 이름이 정확히 같은 법령을 맨 앞에
    return {"found": bool(rows), "source": law_mcp.SOURCE_NAME, "query": query, "kind": "law", "results": rows}


def _format_mcp_article(data: Dict[str, Any]) -> str:
    lines = [str(data.get("본문") or "").strip()]
    for hang in _as_list(data.get("항")):
        if not isinstance(hang, dict):
            continue
        lines.append(str(hang.get("내용") or "").strip())
        for ho in _as_list(hang.get("호")):
            if isinstance(ho, dict):
                lines.append("  " + str(ho.get("내용") or "").strip())
                lines += ["    " + str(m.get("내용") or "").strip() for m in _as_list(ho.get("목")) if isinstance(m, dict)]
    return "\n".join(x for x in lines if x.strip())


_ARTICLE_HEADER_RE = re.compile(r"^\s*(제\s*\d{1,4}\s*조(?:\s*의\s*\d{1,2})?)(?!\d|\s*의)")


def _returned_article_codes(data: Dict[str, Any], text: str) -> List[str]:
    """법제처의 조문 표기와 본문 머리말을 각각 검증에 사용한다."""
    identities = []
    for key in ("조문", "조문번호"):
        raw = data.get(key)
        if raw is None or raw == "":
            continue
        label = str(raw).strip()
        # 법제처 MCP는 '가지번호', Open API는 '조문가지번호'로 준다
        branch = str(data.get("조문가지번호") or data.get("가지번호") or "").strip()
        if key == "조문번호" and branch.isdigit() and int(branch) and "의" not in label:
            label += f"의{branch}"
        identities.append(label)
    header = _ARTICLE_HEADER_RE.match(text)
    if header:
        identities.append(header[1])
    return [article_code(label) for label in identities]


def _article_via_law_mcp(law_name: str, jo: str) -> Dict[str, Any]:
    no, branch = int(jo[:4]), int(jo[4:])
    label = f"제{no}조" + (f"의{branch}" if branch else "")
    compact_name = re.sub(r"\s+", "", law_name)
    cache_key = f"mcp:v2:{compact_name}:{jo}"  # 조문 번호를 확인하지 않은 이전 캐시는 사용하지 않음
    if hit := cache.get("law", cache_key, ttl_hours=24):
        return hit
    args: Dict[str, Any] = {"law_name": law_name, "no": no}
    if branch:
        args["branch"] = str(branch)
    try:
        data = law_mcp.call("get_article", args)
    except law_mcp.LawMcpError as e:
        return {"found": False, "error": str(e)}
    got_name = str(data.get("법령명") or "")
    if not got_name or data.get("법령명_주의") or re.sub(r"\s+", "", got_name) != compact_name:
        return {
            "found": False,
            "error": f"'{law_name}'과(와) 정확히 일치하는 법령을 찾지 못했습니다." + (f" (조회된 법령: {got_name})" if got_name else ""),
            "hint": "search_laws로 정확한 법령명을 확인하십시오.",
            "detail": str(data.get("법령명_주의") or data.get("안내") or "")[:300],
        }
    text = _format_mcp_article(data)
    if not text:
        return {"found": False, "error": f"{got_name}에서 {label}를 찾지 못했습니다.", "detail": str(data.get("안내") or "")[:300]}
    try:
        returned = _returned_article_codes(data, text)
    except ValueError:
        returned = []
    if not returned or any(code != jo for code in returned):
        return {"found": False, "source": law_mcp.SOURCE_NAME,
                "error": f"{got_name} {label}: 응답 조문 번호가 다르거나 확인되지 않아 본문을 제공하지 않습니다."}
    result = {
        "found": True,
        "source": law_mcp.SOURCE_NAME,
        "law_name": got_name,
        "article": label,
        "article_title": data.get("제목", ""),
        "text": text,
        "effective_date": data.get("법령_시행일자") or data.get("시행일자", ""),
        "article_effective_date": data.get("시행일자", ""),
        "notes": data.get("참고자료", ""),
        "deleted": bool(re.match(r"제\s*\d+\s*조(?:\s*의\s*\d+)?\s*삭제", text)),
        "link": data.get("출처", ""),
    }
    cache.put("law", cache_key, result)
    return result


def article_code(article: str) -> str:
    """'제15조의2' / '15의2' / '100' / '제83조 제1항 제1호' -> JO 6자리 ('001502', '010000', '008300'). 항·호는 조문 전체로 조회합니다."""
    m = re.fullmatch(r"\s*(?:제)?\s*(\d{1,4})\s*(?:조)?\s*(?:의\s*(\d{1,2}))?(?:\s*제?\s*\d+\s*항)?(?:\s*제?\s*\d+\s*호(?:\s*의\s*\d+)?)?(?:\s*[가-하]\s*목)?\s*", article)
    if not m and re.search(r"별표|별지", article):
        raise ValueError("별표·별지 서식은 조문이 아닙니다. law_attached_form으로 조회하십시오.")
    if not m:
        raise ValueError(f"조문 번호 형식이 아닙니다: '{article}' (예: '제100조', '15의2')")
    return f"{int(m.group(1)):04d}{int(m.group(2) or 0):02d}"


def _format_article(unit: Dict[str, Any]) -> str:
    lines = []

    def visit(node: Any, kind: str, indent: str) -> None:
        if not isinstance(node, dict):
            return
        if node.get(f"{kind}내용"):
            lines.append(indent + str(node[f"{kind}내용"]).strip())
        for child_kind, child_indent in (("항", ""), ("호", "  "), ("목", "    ")):
            for child in _as_list(node.get(child_kind)):
                visit(child, child_kind, child_indent)

    visit(unit, "조문", "")
    return "\n".join(lines)


def get_law_article(
    law_name: Annotated[str, Field(min_length=1, max_length=100)],
    article: Annotated[str, Field(min_length=1, max_length=20)],
) -> Dict[str, Any]:
    """법령명과 조문 번호로 현행 조문 원문(항·호·목 포함)과 시행일을 조회합니다.

    Args:
        law_name: 정식 법령명 (예: "특허법", "발명진흥법", "기술의 이전 및 사업화 촉진에 관한 법률")
        article: 조문 번호 (예: "제100조", "15의2", "88")
    """
    jo = article_code(article)
    law_name = _normalize_law_name(law_name)
    if not _oc():
        return _article_via_law_mcp(law_name, jo)
    compact_name = re.sub(r"\s+", "", law_name)
    cache_key = f"v2:{compact_name}:{jo}"  # v2: OC 없는 공개 링크 (이전 캐시의 OC 포함 링크를 쓰지 않음)
    if hit := cache.get("law", cache_key, ttl_hours=24):
        return hit
    try:
        candidates = _search(law_name, "law", 20)
        if not candidates:
            return {"found": False, "error": f"'{law_name}'에 해당하는 법령을 찾지 못했습니다."}
        compact = re.sub(r"\s+", "", law_name)
        law = next((c for c in candidates if re.sub(r"\s+", "", c["name"]) == compact), None)
        if law is None:
            return {
                "found": False,
                "error": "정확히 일치하는 법령명이 없습니다. 후보에서 법령명을 확인하십시오.",
                "candidates": candidates,
            }
        data = _get_json("lawService.do", {"target": "law", "MST": law["mst"], "JO": jo})
    except LookupError as e:
        # 인증키 거부·접속 실패 시 인증키 없는 법제처 MCP로 한 번 더 찾는다
        fallback = _article_via_law_mcp(law_name, jo)
        if fallback.get("found"):
            return fallback | {"note": f"Open API 조회 실패({e})로 법제처 국가법령정보 MCP 결과를 보여 줍니다."}
        return {"found": False, "error": str(e)}

    body = data.get("법령") or {}
    info = body.get("기본정보") or {}
    units = [u for u in _as_list((body.get("조문") or {}).get("조문단위")) if isinstance(u, dict) and u.get("조문여부", "조문") == "조문"]
    want_no, want_branch = int(jo[:4]), int(jo[4:])
    unit = next((u for u in units if int(u.get("조문번호") or 0) == want_no and int(u.get("조문가지번호") or 0) == want_branch), None)
    label = f"제{want_no}조" + (f"의{want_branch}" if want_branch else "")
    if not unit:
        return {"found": False, "error": f"{law['name']}에서 {label}를 찾지 못했습니다.", "law": law}

    result = {
        "found": True,
        "source": "국가법령정보 공동활용 Open API",
        "law_name": info.get("법령명_한글") or law["name"],
        "article": label,
        "article_title": unit.get("조문제목", ""),
        "text": _format_article(unit),
        "effective_date": info.get("시행일자") or law["effective_date"],
        "article_effective_date": unit.get("조문시행일자", ""),
        "link": law["link"],
        "other_matches": [c["name"] for c in candidates if c is not law][:5],
    }
    cache.put("law", cache_key, result)
    return result

