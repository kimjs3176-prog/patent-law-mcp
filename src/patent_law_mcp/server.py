"""국가직무발명특허권등 업무 보조 도구 — MCP 서버 (식별자: patent-law-mcp, FastMCP 기반)

지식재산처 국가직무발명특허권(국유특허) 업무 중심 실무 보조 도구
(신고·승계·등록보상 → 처분 방식·실시료 예정가격 → 계약 → 처분보상 → 수탁기관 관리 → 심판·소송)

[면책 조항]
본 MCP 서버는 변리사의 출원·심사 대리 업무를 대신하지 않으며,
공공연구기관 및 국가직무발명의 기술이전 계약 실무, 처분·보상 행정 절차,
도입 기업 제품과의 권리범위 1차 대조를 보조하기 위한 도구입니다.
"""

import functools
import inspect
import re
from typing import Any, Dict, List, Tuple

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from patent_law_mcp.legal_sources import check_legal_source_updates
from patent_law_mcp.policies.policy_manager import get_policy_table, policy_for
from patent_law_mcp.tools.commercialization import evaluate_patent_commercialization
from patent_law_mcp.tools.grounding import ground_summary_figures
from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match
from patent_law_mcp.tools.contract_practice import design_licensing_terms, review_licensing_contract
from patent_law_mcp.tools.deadlines import (
    calculate_annuity_schedule,
    check_portfolio_annuities,
    calculate_patent_deadline,
    calculate_patent_term,
    check_patent_rights_status,
)
from patent_law_mcp.tools.document_parser import parse_raw_patent_text
from patent_law_mcp.tools.employee_invention_practice import (
    calculate_disposal_compensation,
    evaluate_exclusive_renewal,
    evaluate_unutilized_free_license,
    process_invention_disclosure,
)
from patent_law_mcp.tools.national_disposal import (
    calculate_registration_compensation,
    calculate_royalty_estimate,
    get_trustee_obligations,
    guide_national_dispute,
    plan_national_disposal,
)
from patent_law_mcp.tools.kipris_connector import fetch_patent_smart
from patent_law_mcp.tools import law_proxy
from patent_law_mcp.tools.law_lookup import get_law_article, search_laws
from patent_law_mcp.tools.patent_search import search_patents

DISPLAY_NAME = "국가직무발명특허권등 업무 보조 도구"

mcp = FastMCP(
    name="patent-law-mcp",  # 설정 키·도구 접두사로 쓰이는 식별자 (영문 유지). 표시 이름은 DISPLAY_NAME
    website_url="https://github.com/kimjs3176-prog/patent-law-mcp",
    instructions=(
        f"{DISPLAY_NAME}(patent-law-mcp) — 지식재산처 국가직무발명특허권(국유특허) 업무 중심 MCP 서버. 국가공무원 등 직무발명의 처분·관리 및 보상 등에 관한 "
        "규정·시행규칙과 지식재산처 고시(업무 운영요령)를 기준으로 신고·승계, 등록보상금, 처분 방식 판정, 실시료 예정가격, "
        "계약, 처분보상금, 수탁기관 보고·정산, 심판·소송 절차를 다룹니다. 대학·출연연(public_research)·민간 기업(private_company) "
        "프로파일은 profile 인자나 PATENT_LAW_MCP_PROFILE로 보조 지원합니다. "
        "실무 답변은 결론 → 판단 근거(입력·산식·조문·대조일) → 예외와 미확인 사항 → 후속 조치 순으로 간결하게 작성합니다. "
        "도구 결과에 conclusion이 있으면 그 내용으로 답을 시작하고, assumptions(입력하지 않아 도구가 가정한 사실)는 반드시 함께 밝힙니다. "
        "적격·부적격·조건부·판단보류를 구분하고 decision과 missing_fields를 우선합니다. 누락된 사실을 false로 채우지 말고 "
        "결론을 바꿀 미확인 사항만 모아 한 번에 질문합니다. 확정된 부적격 사유가 있으면 불필요한 추가 질문을 생략합니다. "
        "같은 사건의 도구 결과에서 특허번호·기준일·권리상태·금액과 적용 프로파일을 대조하고, 모순은 양쪽 근거를 제시해 판단을 보류합니다. "
        "원문 대조일은 최신성 보장이 아닙니다. 최신 법령 판단 시 check_legal_source_updates의 부분 실패·시행예정을 구분하고 미확인 시 단정하지 마십시오. "
        "사업화 점수는 인용문을 원문과 대조하기 전까지 잠정치로 표시합니다(source_text를 주면 도구가 대조). "
        "도구가 found=False·warnings·'미확인'을 반환하면 그 사실을 그대로 전달하고, 특허번호·출원인·수치를 추측해 채우지 마십시오. "
        "법령·고시 기준값은 policies/kipo_notice_rules.yaml에 있으며, verification_notes에 원문 확인이 필요한 항목이 표시됩니다. "
        "결과의 legal_audit_basis.source_text_verified_on은 원문 대조일이며, 그 이후 개정 여부는 check_legal_source_updates로 확인합니다. "
        "일반 법령 질문(과거 시점 조문, 개정 전후 비교, 시행예정, 시행령·시행규칙 3단 비교, 별표, 판례, 인용 조문 검증)은 "
        + ("law_ 로 시작하는 도구(법제처 국가법령정보 MCP 중계)로 확인합니다. " if law_proxy.enabled()
           else "법제처 국가법령정보 MCP(https://www.law.go.kr/lawmcp)를 함께 연결해 확인하십시오. ")
        + "get_law_article·search_laws도 인증키가 없으면 그 MCP를 경유합니다."
    ),
)

try:  # serverInfo.version에 MCP SDK 버전 대신 이 패키지 버전을 알린다
    from importlib.metadata import version as _pkg_version

    mcp._mcp_server.version = _pkg_version("patent-law-mcp")
except Exception:  # noqa: BLE001 — 설치 정보가 없으면 SDK 기본값 사용
    pass

LOCAL = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
NETWORK = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True)


def _in_thread(fn):
    """동기 도구를 작업 스레드에서 실행하는 async 래퍼.

    FastMCP는 동기 함수를 이벤트 루프에서 바로 실행하므로, 외부 HTTP 대기나 재시도 sleep이 있는 도구가
    다른 사용자의 요청까지 멈춘다. 서명(signature)·문서는 functools.wraps로 그대로 유지되고,
    contextvars(요청별 KIPRIS 키 등)는 anyio가 작업 스레드로 복사한다.
    """
    if inspect.iscoroutinefunction(fn):
        return fn

    @functools.wraps(fn)
    async def runner(*args, **kwargs):
        return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))

    return runner


def _arg_docs(fn) -> Dict[str, str]:
    """docstring의 'Args:' 절을 {인자 이름: 설명}으로 읽습니다. 이어지는 줄은 앞 설명에 붙입니다."""
    lines = inspect.cleandoc(fn.__doc__ or "").split("\n")
    if "Args:" not in lines:
        return {}
    names, docs, current = set(inspect.signature(fn).parameters), {}, None
    for line in lines[lines.index("Args:") + 1:]:
        if line and not line.startswith(" "):
            break  # 다음 절
        m = re.match(r" {4}(\w+):\s*(.*)", line)
        if m and m.group(1) in names:
            current = m.group(1)
            docs[current] = m.group(2).strip()
        elif current and line.strip():
            docs[current] += " " + line.strip()
    return docs


# 번호로 고르는 인자: 번호만 있으면 모델이 뜻을 추측하므로 정책 파일의 문구를 설명에 붙인다
def _numbered_choices() -> Dict[Tuple[str, str], List[str]]:
    pm = policy_for("national")
    return {
        ("plan_national_disposal", "free_ground"): pm.section("disposal_procedure")["free_disposal_grounds"],
        ("plan_national_disposal", "private_contract_exception"): pm.section("exclusive_licensing")["private_contract_exceptions"],
    }


def _describe_arguments(fn, name: str, properties: Dict[str, Any]) -> None:
    """FastMCP는 docstring의 인자 설명을 입력 스키마에 넣지 않는다 — 클라이언트가 볼 수 있게 채운다."""
    choices = _numbered_choices()
    for arg, text in _arg_docs(fn).items():
        prop = properties.get(arg)
        if prop is None or prop.get("description"):
            continue
        if options := choices.get((name, arg)):
            text += ". " + " / ".join(o if re.match(rf"{i}\D", o) else f"{i}. {o}" for i, o in enumerate(options, 1))
        prop["description"] = text


def register(fn, name: str, description: str, annotations: ToolAnnotations = LOCAL) -> None:
    mcp.tool(name=name, description=description, annotations=annotations)(_in_thread(fn))
    # 모르는 인자는 오류로 돌려준다. 기본 동작(조용히 무시)이면 인자 이름을 잘못 쓴 호출이
    # 기본값으로 계산되어, 예컨대 갱신 사유가 있는데도 '갱신 사유 없음'으로 답하게 된다.
    try:
        tool = mcp._tool_manager._tools[name]
        tool.fn_metadata.arg_model.model_config["extra"] = "forbid"
        tool.fn_metadata.arg_model.model_rebuild(force=True)
        tool.parameters["additionalProperties"] = False
        _describe_arguments(fn, name, tool.parameters["properties"])
    except (AttributeError, KeyError, TypeError) as e:  # MCP SDK 내부 구조가 바뀌어도 서버는 뜨게 한다
        import logging

        logging.getLogger(__name__).warning("모르는 인자 거부·인자 설명을 적용하지 못했습니다 (%s: %s) — MCP SDK 버전을 확인하십시오", name, e)


# 1. 국가직무발명특허권 업무 (지식재산처 규정·시행규칙·고시 기준, 핵심)
register(
    process_invention_disclosure,
    "process_invention_disclosure",
    "직무발명 신고 접수·승계 심의 안건 (국유특허: 시행규칙 제2조 신고서류, 제3조 승계 고려사항, 고시 제26조 국가 명의 부기 명칭, 제4조 등록요청). 신고일·공개일을 주면 승계 통지 4개월과 공지예외 출원 12개월 기한을 날짜로 계산",
)
register(
    calculate_registration_compensation,
    "calculate_registration_compensation",
    "[국유특허] 등록보상금 발명자별 배분 (규정 제16조: 특허 50만·실용신안 30만·디자인 20만 원 범위, 동일 발명 1회)",
)
register(
    plan_national_disposal,
    "plan_national_disposal",
    "[국유특허] 처분 방식 판정 — 유상·무상(규정 제10조 제2항 4개 사유), 수의계약·경쟁입찰(규정 제11조, 예외 7개), "
    "계약기간 상한(3년+연장), 입찰 공고 마감(30일 전), 수의계약 신청서류·계약서 기재사항·신원 확인 서류",
)
register(
    calculate_royalty_estimate,
    "calculate_royalty_estimate",
    "[국유특허] 실시료·매각 예정가격 계산 (시행규칙 제11조: 총판매예정수량 × 연도별 공장도가격 평균 × 점유율 × 기본율 3%(2~4%), "
    "단위당 실시료, 중소기업 재실시 2%, 전용실시 최소실시료 비교)",
)
register(
    design_licensing_terms,
    "design_licensing_terms",
    "통상·전용실시 계약조건 초안 (국유특허: 시행규칙 제11조 기본율 3%·점유율 산식, 최소실시료 300만 원, 경쟁입찰 원칙, 계약기간 3년)",
)
register(
    review_licensing_contract,
    "review_licensing_contract",
    "기술실시계약서 초안의 필수 조항 포함 여부 1차 점검 (부정·면제 문구는 '확인 필요'로 표시, 최종 법무 검토 필요)",
)
register(
    evaluate_unutilized_free_license,
    "evaluate_unutilized_free_license",
    "[국유특허 전용] 등록 후 일정 기간 미실시된 국유특허의 무상 통상실시 해당 여부와 후속 유상 전환 조건 검토. 미확인 이력·공동권리·동의 여부는 생략. 등록일(registration_date)을 주면 경과 연수를 계산. 적격 미확정 시 eligible_for_free_license=null",
)
register(
    evaluate_exclusive_renewal,
    "evaluate_exclusive_renewal",
    "[국유특허 전용] 전용실시계약 갱신 검토 (투자금 미회수·인허가 시험 진행 사유 자동 판정). 계약 만료일(contract_end_date)을 주면 신청 마감일 계산",
)
register(
    calculate_disposal_compensation,
    "calculate_disposal_compensation",
    "기술료 수입 기준 발명자 보상금 산출 및 발명자별 비과세·과세 구분 (재직 근로소득 / 퇴직 기타소득). "
    "profile: national(국유특허 처분보상금)·public_research·private_company",
)
register(
    get_trustee_obligations,
    "get_trustee_obligations",
    "[국유특허 수탁기관] 분기 실적보고(다음 달 15일)·대장 통지 일정, 계약 승인·처분결과 통지·만료 후 정산, "
    "변경 통보(30일), 금품 수수 금지, 기여보상금 상한(15%) 정리",
)
register(
    guide_national_dispute,
    "guide_national_dispute",
    "[국유특허] 심판 청구·특허법원 소송 시 지식재산처·발명기관 대응 절차와 대리인 선임 (고시 제21조~제24조). 패소 심결 등본 송달일을 주면 소 제기 기한(30일) 계산",
)
register(
    check_legal_source_updates,
    "check_legal_source_updates",
    "기준값의 근거 법령·고시(규정·시행규칙·고시·특허법 등)가 마지막 원문 대조 이후 개정됐는지 국가법령정보센터 현재 원문으로 확인 "
    "(버전 변경, 감시 조문 본문 변경·삭제, '300만원'·'3퍼센트' 같은 기준값 문구 누락). 인증키 불필요, 24시간 캐시",
    NETWORK,
)
register(
    get_policy_table,
    "get_policy_table",
    "프로파일(national·public_research·private_company)별 기준값(최소실시료·보상 비율·비과세 한도 등), 근거 조항, 원문 확인 필요 항목 조회",
)

# 2. 권리 유지·기한 관리
register(
    calculate_annuity_schedule,
    "calculate_annuity_schedule",
    "설정등록일 기준 연차료 납부기한·추가납부기간·회복 신청 가능기간과 현재 상태 계산. "
    "청구항 수를 주면 연차료·추가납부 가산액(징수규칙 별표 1·2)도 계산하고, 국가 단독 소유(ownership=state)는 특허료 면제(특허법 제83조)로 처리",
)
register(
    check_portfolio_annuities,
    "check_portfolio_annuities",
    "여러 특허의 다음 연차료 기한을 한 번에 계산해 소멸 추정·회복 가능·추가납부·임박 순으로 정렬 (보유 국유특허 일괄 점검)",
)
register(
    calculate_patent_term,
    "calculate_patent_term",
    "출원일 기준 존속기간 만료일 계산 (특허 20년·실용신안 10년, 연장 일수 반영)",
)
register(
    calculate_patent_deadline,
    "calculate_patent_deadline",
    "특허 절차 기한 계산 (특허법 제14조: 첫날 불산입·역 계산·공휴일이면 다음 날). 조약/국내우선권 12개월, PCT 31개월, "
    "심사청구 3년, 공지예외 12개월 또는 임의 개월·일수",
)
register(
    check_patent_rights_status,
    "check_patent_rights_status",
    "특허번호로 서지·상태 조회(번호 검증) 후 존속기간 만료일과 연차료 상태 정리",
    NETWORK,
)

# 3. 특허·법령 원문 확보 (실데이터)
register(
    search_patents,
    "search_patents",
    "한국 특허 검색 (키워드 또는 출원인+명칭). KIPRIS Plus 인증키(사용자 요청 헤더 x-api-key 또는 서버 KIPRIS_API_KEY)가 있으면 공식 API, "
    "없으면 Google Patents 공개 검색(비공식, 권리 상태 없음). 결과는 가공·재정렬하지 않으며 source로 출처를 밝힘",
    NETWORK,
)
register(
    fetch_patent_smart,
    "fetch_patent_smart",
    "출원·등록·공개번호로 특허 서지·초록·청구항 조회. 받은 문서의 번호가 요청과 일치하는지 검증하며, "
    "확인 못 하면 found=False 반환 (출원번호는 KIPRIS_API_KEY 필요, 등록·공개번호는 Google Patents)",
    NETWORK,
)
register(
    search_laws,
    "search_laws",
    "법령(법률·시행령·시행규칙) 이름 검색 — 인증키 없이 법제처 국가법령정보 MCP 경유. 행정규칙(고시 등, kind='admrul')은 LAW_OC 필요",
    NETWORK,
)
register(
    get_law_article,
    "get_law_article",
    "정식 법령명과 조문 번호로 현행 조문 원문(항·호·목)과 시행일 조회 (예: 특허법 제100조). 인증키 없이 법제처 국가법령정보 MCP 경유",
    NETWORK,
)
register(
    parse_raw_patent_text,
    "parse_raw_patent_text",
    "붙여넣은 공보·명세서 텍스트에서 명칭·출원/등록/공개번호·출원인·IPC·초록·청구항 분해 (찾지 못한 항목은 warnings로 안내)",
)

# 4. 기술사업화 평가·요약 근거 확인·권리범위 대조 (기술이전 상담 자료)
register(
    evaluate_patent_commercialization,
    "evaluate_patent_commercialization",
    "특허 기술사업화 평가: 기술성·시장성·사업성 점수(55~95)·총점·TRL과 근거를 고정 양식 보고서로 작성 "
    "(patent-summary-wizard 평가 모델). checked_items 없이 부르면 체크리스트를 돌려주고, Claude가 원문으로 확인한 항목과 근거를 넣으면 "
    "점수 합산·V-RAY 사업성 보정·결론 문장을 도구가 계산합니다. 결과의 report_markdown을 그대로 보여 주십시오",
)
register(
    ground_summary_figures,
    "ground_summary_figures",
    "작성된 요약문에서 원문에 없는 효과 수치('30% 절감', '2배 향상', '3시간 단축' 등)를 빼고 그 서술어만 '확인이 필요하다'로 완화 "
    "(patent-summary-wizard summaryGrounding 규칙)",
)
register(
    verify_tech_transfer_scope_match,
    "verify_tech_transfer_scope_match",
    "청구항 구성요소와 도입 희망 기업 제품 설명의 키워드·수치 범위 1차 대조 (부정 표현 반영, 침해 감정 아님)",
)

# 법제처 국가법령정보 MCP 중계 (특허 업무에 쓰는 도구만) — PATENT_LAW_MCP_LAW_PROXY=off 로 끔
if law_proxy.enabled():
    for _fn, _name, _desc in law_proxy.TOOLS:
        register(_fn, _name, _desc, NETWORK)


def main(argv=None):
    import argparse
    import os

    ap = argparse.ArgumentParser(prog="patent-law-mcp", description="특허 실무 MCP 서버")
    ap.add_argument("--transport", choices=["stdio", "streamable-http"], default=os.environ.get("PATENT_LAW_MCP_TRANSPORT", "stdio"))
    ap.add_argument("--host", default=os.environ.get("PATENT_LAW_MCP_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PATENT_LAW_MCP_PORT", "8000")))
    ap.add_argument("--allowed-host", action="append", default=[], help="외부 접속 Host 헤더 허용 (예: mcp.example.org)")
    args = ap.parse_args(argv)

    if args.transport == "stdio":
        mcp.run()
        return
    from patent_law_mcp.http_app import serve_http

    serve_http(mcp, args.host, args.port, args.allowed_host)


if __name__ == "__main__":
    main()
