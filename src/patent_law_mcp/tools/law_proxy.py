"""법제처 국가법령정보 MCP 중계 — 특허 업무에 쓰는 도구만 골라 이 서버 이름(law_ 접두어)으로 노출

사용자는 이 커넥터 하나만 연결해도 행위시법 조문, 개정 비교, 시행예정, 3단 비교, 별표, 인용 검증, 판례를 쓸 수 있습니다.
인자와 결과는 법제처 MCP의 것을 그대로 넘깁니다(빈 인자만 뺌). 결과의 '안내' 항목에 법제처가 붙인 답변 지침이 있습니다.
법제처 MCP를 직접 연결해 쓰는 환경에서는 PATENT_LAW_MCP_LAW_PROXY=off 로 끄면 도구가 중복되지 않습니다.
"""

import os
from typing import Annotated, Any, Dict, Optional

from pydantic import Field

from patent_law_mcp import law_mcp

Str = Optional[str]
LAW_TARGET = "law_id · mst · law_name 중 하나로 법령을 지정"


def enabled() -> bool:
    return os.environ.get("PATENT_LAW_MCP_LAW_PROXY", "on").strip().lower() not in ("off", "0", "false", "no")


def _relay(tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
    clean = {k: v for k, v in args.items() if v is not None and v != ""}
    try:
        data = law_mcp.call(tool, clean)
    except law_mcp.LawMcpError as e:
        if e.network:
            how_to = ("접속 실패는 '확인 불가'입니다 — 내용이 없다는 뜻이 아니니 추측해 답하지 말고, 잠시 후 다시 부르거나 "
                      f"법제처 국가법령정보 MCP({law_mcp.ENDPOINT})를 직접 연결해 확인하십시오.")
        else:
            how_to = ("법제처가 요청을 처리하지 못했다고 답했습니다(찾지 못함·인자 오류 등). 법령명·조 번호·사건번호를 확인하거나 "
                      "검색 도구(search_laws, law_search_precedent)로 다시 찾으십시오. 내용을 추측해 채우지 마십시오.")
        return {"found": False, "error": str(e), "network_error": e.network, "how_to": how_to}
    return {"source": law_mcp.SOURCE_NAME, "relayed_tool": tool, **data}


def law_article_as_of_date(
    date: Annotated[str, Field(description="기준일. 20230510 · 2023-05-10 · 2023년 5월 10일")],
    law_name: Annotated[Str, Field(description="법령명 (예: 발명진흥법). 공식 약칭·옛 제명도 받음")] = None,
    law_id: Annotated[Str, Field(description="법령ID")] = None,
    mst: Annotated[Str, Field(description="법령일련번호 (버전은 date로 정함)")] = None,
    no: Annotated[Str, Field(description="조 번호. 44 · 제44조 · 10의2. 비우면 그 시행본의 조문 목록")] = None,
    hang: Annotated[Str, Field(description="항 (no와 함께). ① · 1 · 제1항")] = None,
    ho: Annotated[Str, Field(description="호 (no와 함께). 2 · 제2호")] = None,
    mok: Annotated[Str, Field(description="목 (ho와 함께). 가 · 가목")] = None,
) -> Dict[str, Any]:
    return _relay("get_law_as_of_date", dict(date=date, law_name=law_name, law_id=law_id, mst=mst, no=no, hang=hang, ho=ho, mok=mok))


def law_compare_versions(
    law_name: Annotated[Str, Field(description="법령명 (예: 특허법)")] = None,
    law_id: Annotated[Str, Field(description="법령ID")] = None,
    mst: Annotated[Str, Field(description="법령일련번호")] = None,
    date: Annotated[Str, Field(description="(한 번의 개정) 이 날짜에 시행 중이던 시행본이 직전 시행본에서 바꾼 내용. 비우면 오늘")] = None,
    from_date: Annotated[Str, Field(description="(두 시점 비교) 앞 날짜")] = None,
    to_date: Annotated[Str, Field(description="(두 시점 비교) 뒤 날짜. 비우면 오늘")] = None,
    no: Annotated[Str, Field(description="조 번호 (선택). 주면 그 조만 비교")] = None,
) -> Dict[str, Any]:
    return _relay("compare_law_versions", dict(law_name=law_name, law_id=law_id, mst=mst, date=date, from_date=from_date, to_date=to_date, no=no))


def law_upcoming_changes(
    law_name: Annotated[Str, Field(description="법령명 (예: 발명진흥법 시행령)")] = None,
    law_id: Annotated[Str, Field(description="법령ID")] = None,
    mst: Annotated[Str, Field(description="법령일련번호 (시행예정 목록의 mst면 그 공포본이 대상)")] = None,
    ef_yd: Annotated[Str, Field(description="대상 예정본의 시행일자 (선택). 비우면 가장 이른 예정본")] = None,
) -> Dict[str, Any]:
    return _relay("get_upcoming_changes", dict(law_name=law_name, law_id=law_id, mst=mst, ef_yd=ef_yd))


def law_three_tier(
    law_name: Annotated[Str, Field(description="상위 법률명 (예: 발명진흥법). 시행령·시행규칙 이름이 아님")] = None,
    law_id: Annotated[Str, Field(description="법률의 법령ID")] = None,
    mst: Annotated[Str, Field(description="법률의 법령일련번호")] = None,
    no: Annotated[Str, Field(description="법률 조 번호 (선택). 비우면 하위법령 조문이 걸린 조 목록")] = None,
) -> Dict[str, Any]:
    return _relay("get_three_tier_comparison", dict(law_name=law_name, law_id=law_id, mst=mst, no=no))


def law_attached_form(
    law_name: Annotated[Str, Field(description="법령명 (예: 특허료 등의 징수규칙). 금액·기준은 보통 시행령·시행규칙에 있음")] = None,
    law_id: Annotated[Str, Field(description="법령ID")] = None,
    mst: Annotated[Str, Field(description="법령일련번호 (ef_yd와 함께)")] = None,
    ef_yd: Annotated[Str, Field(description="mst와 같은 행의 시행일자 YYYYMMDD")] = None,
    no: Annotated[Str, Field(description="별표 번호만 (예: 1, 1의2). 비우면 목록")] = None,
    query: Annotated[Str, Field(description="별표·서식 제목에 이 말이 든 것만 (선택)")] = None,
) -> Dict[str, Any]:
    return _relay("get_attached_form", dict(law_name=law_name, law_id=law_id, mst=mst, ef_yd=ef_yd, no=no, query=query))


def law_verify_citations(
    text: Annotated[str, Field(min_length=1, description="검증할 답변 문장. '특허법 제100조' 같은 인용을 자동으로 찾음")],
) -> Dict[str, Any]:
    return _relay("verify_citations", {"text": text})


def law_search_precedent(
    query: Annotated[Str, Field(description="검색어 (기본은 사건명에서 찾음)")] = None,
    full_text: Annotated[Optional[bool], Field(description="true면 판결문 본문에서 찾음 (쟁점 검색)")] = None,
    case_no: Annotated[Str, Field(description="사건번호 (예: 2015다254439)")] = None,
    court: Annotated[Str, Field(description="법원 정식 이름 (예: 대법원, 특허법원)")] = None,
    ref_law: Annotated[Str, Field(description="참조법령 (예: 발명진흥법 제15조). query와 함께 쓸 수 없음")] = None,
    cites: Annotated[Str, Field(description="이 사건번호를 참조판례로 든 후속 판례만")] = None,
    date_from: Annotated[Str, Field(description="선고일자 시작 YYYYMMDD")] = None,
    date_to: Annotated[Str, Field(description="선고일자 끝 YYYYMMDD")] = None,
    page: Annotated[Optional[int], Field(ge=1, description="페이지 (기본 1)")] = None,
    display: Annotated[Optional[int], Field(ge=1, le=100, description="개수 (기본 20)")] = None,
) -> Dict[str, Any]:
    return _relay("search_precedent", dict(query=query, full_text=full_text, case_no=case_no, court=court, ref_law=ref_law,
                                           cites=cites, date_from=date_from, date_to=date_to, page=page, display=display))


def law_get_precedent(
    prec_id: Annotated[Str, Field(description="판례일련번호 (law_search_precedent 결과)")] = None,
    case_no: Annotated[Str, Field(description="사건번호 (prec_id 대신)")] = None,
    court: Annotated[Str, Field(description="법원명 (같은 사건번호가 여러 법원에 있을 때)")] = None,
    offset: Annotated[Optional[int], Field(ge=0, description="판례내용 이어 받을 위치 (판례내용_잘림의 다음_offset)")] = None,
) -> Dict[str, Any]:
    return _relay("get_precedent", dict(prec_id=prec_id, case_no=case_no, court=court, offset=offset))


_COMMON = " 법제처 국가법령정보 MCP 중계. 결과의 '안내'를 먼저 따르고, 조문·판례는 원문 그대로 인용하며, '확인 불가'·found=False는 없다는 뜻이 아니니 추측하지 말 것."

TOOLS = [
    (law_article_as_of_date, "law_article_as_of_date",
     f"기준일에 시행 중이던 조문 원문(행위시법) — 계약·처분·출원 당시 적용 조문 확인. 오늘 조문은 get_law_article. {LAW_TARGET}." + _COMMON),
    (law_compare_versions, "law_compare_versions",
     f"법령 두 버전 사이에 달라진 조문(신설·개정·삭제, 구→신 문구) — '이번 개정에서 뭐가 바뀌었나', '2023년과 지금 차이'. {LAW_TARGET}." + _COMMON),
    (law_upcoming_changes, "law_upcoming_changes",
     f"공포됐지만 아직 시행 전인 개정(시행예정)과 그날 바뀌는 조문. 시행예정은 아직 효력이 없음을 밝힐 것. {LAW_TARGET}." + _COMMON),
    (law_three_tier, "law_three_tier",
     "법률 조문이 시행령·시행규칙에서 어떻게 구체화됐는지 3단 비교 (예: 발명진흥법 제15조 → 시행령). 상위 법률 이름으로 부를 것." + _COMMON),
    (law_attached_form, "law_attached_form",
     "법령의 별표(금액·기준표)와 별지서식(신청서 등). no·query 없이 부르면 목록, no로 본문. 표의 해당 행 숫자만 인용할 것." + _COMMON),
    (law_verify_citations, "law_verify_citations",
     "답변에 인용한 법령 조문이 실존하는지, 삭제됐는지, 인용한 숫자(금액·기간)가 원문에 있는지 대조. 법령 내용을 답한 뒤 부를 것." + _COMMON),
    (law_search_precedent, "law_search_precedent",
     "판례 목록 검색 (직무발명 보상·특허 침해·심결취소 등). 쟁점은 full_text=true, 특정 조문 참조 판례는 ref_law. 내용은 law_get_precedent로." + _COMMON),
    (law_get_precedent, "law_get_precedent",
     "판례 본문(판시사항·판결요지·참조조문·판례내용). 하급심만으로 '판례의 입장'이라 단정하지 말 것." + _COMMON),
]
