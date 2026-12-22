"""직무발명 및 국유특허 처분·보상 실무 도구

기준값과 근거 조항은 모두 정책 YAML(policies/kipo_notice_rules.yaml)에서 읽습니다.
- process_invention_disclosure: 직무발명 신고 접수 및 심의 안건 초안
- calculate_disposal_compensation: 처분보상금 산출 및 발명자별 비과세·과세 구분
- evaluate_unutilized_free_license: 미활용 국유특허 무상 통상실시 검토
- evaluate_exclusive_renewal: 전용실시계약 갱신 검토
"""

from datetime import date, timedelta
from fractions import Fraction
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from patent_law_mcp.answer import day_text, days_left_text, lead
from patent_law_mcp.dates import KDate
from patent_law_mcp.config import today_kst

from patent_law_mcp.policies.policy_manager import PolicyManager, ProfileName, policy_for, policy_manager
from patent_law_mcp.tools.contract_practice import require_choice
from patent_law_mcp.tools.deadlines import calculate_patent_deadline, holiday_name, period_end

NATIONAL_NOTICE_MONTHS = 4  # 국가공무원 등 직무발명 규정 제6조 제1항


def _cite_paragraph(citation: str, paragraph: str) -> str:
    """'발명진흥법 제13조, 같은 법 시행령 제7조' + '제2항' -> '발명진흥법 제13조 제2항, 같은 법 시행령 제7조'"""
    head, sep, rest = citation.partition(", ")
    return f"{head} {paragraph}{sep}{rest}"


def _disclosure_schedule(
    report_date: Optional[date], publication_date: Optional[date], months: int, notice_basis: str
) -> Tuple[Dict[str, Any], str]:
    """신고일·공개일로 계산한 승계 통지 기한과 공지예외 출원 기한. (결과 블록, 결론에 붙일 문장)"""
    today = today_kst()
    for label, d in (("신고일", report_date), ("공개일", publication_date)):
        if d and d > today:
            raise ValueError(f"{label}({d.isoformat()})이 오늘({today.isoformat()})보다 뒤입니다. 날짜를 확인하십시오.")
    rows: List[Dict[str, Any]] = []
    text = ""
    if publication_date:
        due = date.fromisoformat(calculate_patent_deadline(publication_date, preset="grace_period")["deadline"])
        rows.append({
            "item": "공지예외 주장 출원", "base_date": publication_date.isoformat(), "deadline": due.isoformat(),
            "days_left": (due - today).days, "basis": "특허법 제30조 제1항·제2항",
            "note": "출원서에 취지를 적고 증명서류는 출원일부터 30일 이내 제출합니다. 공개가 여러 번이면 가장 이른 공개일이 기준이고, "
                    "국가마다 공지예외 요건이 달라 외국 출원은 따로 확인해야 합니다.",
        })
        text += (
            f" 공지예외 출원 기한({day_text(due)})이 이미 지났습니다. 이 공개로 신규성을 잃었는지 확인하십시오." if due < today
            else f" 이미 공개했으므로 {day_text(due)}까지 공지예외 주장과 함께 출원해야 합니다({days_left_text(due, today)})."
        )
    if report_date:
        due = period_end(report_date, months=months)
        rows.append({
            "item": "승계 여부 통지", "base_date": report_date.isoformat(), "deadline": due.isoformat(),
            "days_left": (due - today).days, "basis": notice_basis,
            "note": "휴일이어도 뒤로 미루지 않은 날짜입니다. 통지서가 이날까지 발명자에게 닿도록 보내십시오.",
        })
        text += f" 신고일 기준 통지 기한은 {day_text(due)}입니다({days_left_text(due, today)})."
    return ({"schedule": sorted(rows, key=lambda r: r["deadline"])} if rows else {}), text


def process_invention_disclosure(
    title: str,
    inventor_names: Annotated[List[str], Field(min_length=1)],
    research_source: str = "국가 R&D 연구과제",
    has_prior_publication: Optional[bool] = None,
    is_within_official_duties: Optional[bool] = None,
    profile: Optional[ProfileName] = None,
    has_advance_succession_rule: Optional[bool] = None,
    report_date: Optional[KDate] = None,
    prior_publication_date: Optional[KDate] = None,
) -> Dict[str, Any]:
    """직무발명 신고를 접수하고 승계 심의 안건 초안을 만듭니다 (국유특허·공공연구기관·민간 기업 프로파일).

    Args:
        title: 발명의 명칭
        inventor_names: 발명자 이름 목록
        research_source: 연구 재원 (예: "국가 R&D 연구과제")
        has_prior_publication: 출원 전 논문·학회 등으로 공개했는지 여부 (모르면 비움)
        is_within_official_duties: 직무 범위 내 발명인지 여부 (모르면 비움)
        profile: "national", "public_research", "private_company". 비우면 기본 프로파일
        has_advance_succession_rule: (기관·기업 프로파일) 예약승계 계약 또는 근무규정이 있는지 여부 (모르면 비움)
        report_date: 신고(완성 통지)를 받은 날. 주면 승계 여부 통지 기한을 계산
        prior_publication_date: 출원 전 가장 이른 공개일. 주면 공지예외 출원 기한을 계산
    """
    if prior_publication_date:
        if has_prior_publication is False:
            raise ValueError("공개일을 입력했는데 has_prior_publication이 false입니다. 공개 여부를 확인하십시오.")
        has_prior_publication = True
    pm = policy_for(profile)
    if not inventor_names or not all(n.strip() for n in inventor_names):
        raise ValueError("발명자를 1명 이상 입력하십시오.")
    art = pm.articles
    schedule, schedule_text = _disclosure_schedule(
        report_date, prior_publication_date,
        NATIONAL_NOTICE_MONTHS if pm.is_national else pm.section("invention_procedure")["succession_notice_months"],
        "규정 제6조 제1항" if pm.is_national else art["succession_notice"],
    )
    if is_within_official_duties is False:
        return lead({
            "status": "자유발명 판정 검토",
            "legal_basis": "발명진흥법 제2조 제2호 (직무발명의 정의)",
            "action_required": "직무 범위 밖 발명이면 승계 대상이 아닙니다. 판단 근거를 기록하고 발명자에게 통지하십시오.",
            **schedule,
        }, "직무 범위 밖 발명이면 직무발명이 아니므로 승계 대상이 아닙니다. 판단 근거를 기록하고 발명자에게 통지하십시오." + schedule_text)

    novelty = (
        "출원 전 공개 이력이 있어 공지예외 주장(특허법 제30조, 공개일부터 12개월 이내 출원) 필요 여부를 검토하십시오."
        if has_prior_publication
        else "신고 기준 출원 전 공개 이력 없음 (발명자 확인 필요)"
        if has_prior_publication is False
        else "출원 전 공개 여부 미확인 — 공개했다면 공개일부터 12개월 이내에 공지예외 주장과 함께 출원해야 합니다 (특허법 제30조)"
    )
    unknown = {
        "is_within_official_duties": "직무 범위 내 발명이라고 보고 작성했습니다. 직무 범위 밖이면 승계 대상이 아닙니다.",
        "has_prior_publication": "출원 전 공개 여부를 받지 못했습니다. 공개했다면 공개일부터 12개월이 출원 한도입니다.",
    }
    missing = [k for k, v in (("is_within_official_duties", is_within_official_duties), ("has_prior_publication", has_prior_publication)) if v is None]
    urgent = (
        " 출원 전 공개 이력이 있으므로 공개일부터 12개월 이내 출원 여부를 먼저 확인하십시오."
        if has_prior_publication and not prior_publication_date else ""
    )
    urgent += schedule_text
    if not pm.is_national:
        months = pm.section("invention_procedure")["succession_notice_months"]
        if has_advance_succession_rule is None:
            missing.append("has_advance_succession_rule")
            unknown["has_advance_succession_rule"] = "예약승계 규정(계약·근무규정)이 있는지에 따라 승계 시점과 통지 의무가 달라집니다."
        return lead({
            **({"decision": "판단보류" if has_advance_succession_rule is None else "조건부", "missing_fields": missing} if missing else {}),
            "status": "직무발명 신고 접수",
            "legal_basis": pm.metadata["parent_regulation"],
            "invention_title": title,
            "inventors": inventor_names,
            "rnd_source": research_source,
            "novelty_risk": novelty,
            **schedule,
            "succession_rule": (
                f"예약승계 규정 있음: 권리는 발명 완성 때부터 사용자에게 승계됩니다. 승계하지 않으려면 통지를 받은 날부터 "
                f"{months}개월 이내에 발명자에게 알려야 합니다 ({_cite_paragraph(art['succession_notice'], '제1항')})."
                if has_advance_succession_rule
                else f"예약승계 규정 유무 미확인: 규정이 있으면 발명 완성 때부터 승계되고 승계하지 않을 때만 {months}개월 이내에 알립니다. "
                f"규정이 없으면 {months}개월 이내에 승계 여부를 서면으로 알려야 하며, 알리지 않으면 승계를 포기한 것으로 봅니다 ({art['succession_notice']})."
                if has_advance_succession_rule is None
                else f"예약승계 규정 없음: 통지를 받은 날부터 {months}개월 이내에 승계 여부를 서면으로 알려야 하며, "
                f"알리지 않으면 승계를 포기한 것으로 봅니다 ({_cite_paragraph(art['succession_notice'], '제2항·제3항')})."
            ),
            "administrative_steps": [
                f"1. 발명 완성 사실 서면 통지 접수 ({art['invention_report']})",
                (
                    f"2. 승계하지 않을 경우에만 {months}개월 이내 발명자에게 통지 (승계 시 별도 통지 불요)"
                    if has_advance_succession_rule
                    else f"2. 예약승계 규정 유무 확인 후 {months}개월 이내에 통지 (규정이 없으면 승계할 때도 통지해야 함)"
                    if has_advance_succession_rule is None
                    else f"2. 통지를 받은 날부터 {months}개월 이내에 승계 여부 서면 통지 (기한 경과 시 승계 포기 간주)"
                ),
                f"3. 승계 시 출원 진행, 보상은 {pm.metadata['notice_name']} 기준 ({art['disposal_compensation']})",
            ],
            "legal_audit_basis": pm.audit_block("승계"),
        }, (
            f"예약승계 규정이 있으므로 발명 완성 때부터 승계됩니다. 승계하지 않으려면 통지받은 날부터 {months}개월 이내에 발명자에게 알리십시오."
            if has_advance_succession_rule
            else "예약승계 규정이 있는지 확인해야 승계 시점과 통지 의무를 정할 수 있습니다. "
            f"확인 전이라도 통지받은 날부터 {months}개월 이내에 승계 여부를 서면으로 알리면 안전합니다."
            if has_advance_succession_rule is None
            else f"예약승계 규정이 없으므로 통지받은 날부터 {months}개월 이내에 승계 여부를 서면으로 알려야 합니다. 알리지 않으면 승계를 포기한 것으로 봅니다."
        ) + urgent, [unknown[k] for k in missing])

    reg = pm.section("registration_compensation")
    return lead({
        **({"decision": "조건부", "missing_fields": missing} if missing else {}),
        "status": "국가 승계 심의 대상 접수",
        "legal_basis": pm.metadata["parent_regulation"],
        "invention_title": title,
        "inventors": inventor_names,
        "rnd_source": research_source,
        "novelty_risk": novelty,
        **schedule,
        "required_documents": [
            "직무발명신고서 (시행규칙 별지 제1호서식)",
            "직무발명의 성질에 대한 설명서 — ① 소속 기관의 업무(관련 조사·연구·시험 기능 유무) ② 발명자의 직무 "
            "③ 직무발명의 성질(기관 업무 범위·발명자 직무 해당 여부 의견), 발명자 기명날인",
            "직무발명 요약서 (특허법 시행규칙 제21조 제2항의 요약서에 준함)",
        ],
        "documents_basis": art["invention_report_documents"],
        "succession_considerations": f"국가승계 결정 시 현재 또는 장래의 실용적 가치 및 산업상 이용가능성 등을 고려 ({art['succession_considerations']})",
        "succession_rule": (
            "발명기관의 장이 직무발명 해당 여부와 국가승계 여부를 결정하고, 승계하지 않기로 하면 신고를 받은 날부터 4개월 이내에 "
            "발명자에게 서면 통지 (규정 제6조 제1항). 직무발명인지 분쟁 중이면 당사자 합의나 판결 확정일부터 4개월 이내 (같은 조 제2항). "
            "제3자와 공동발명이면 발명자 지분만 승계 (같은 조 제3항). 승계하면 지체 없이 국가 명의로 출원하고 외국 출원 여부를 결정 (규정 제7조 제1항)"
        ),
        "applicant_name_rule": (
            f"국가 명의 출원 시 부기하는 발명기관의 장 명칭: 중앙행정기관은 그 기관장 명칭, 합의제 행정기관은 그 기관 명칭, "
            f"하위기관은 1차 소속기관에 한정해 그 기관장 명칭 ({art['applicant_name_annotation']})"
        ),
        "administrative_steps": [
            "1. 직무발명신고서·성질 설명서·요약서를 발명기관의 장에게 제출 (시행규칙 제2조 제1항)",
            "2. 직무발명심의위원회 안건 상정 (직무 해당 여부·국가 승계 여부 의결)",
            "3. 승계하지 않으면 신고일부터 4개월 이내 발명자에게 서면 통지 (규정 제6조 제1항)",
            f"4. 승계하면 발명기관의 장이 지체 없이 국가 명의로 출원 — 발명기관의 장 명칭 부기 ({art['applicant_name_annotation']}), 외국 출원 여부 결정 (규정 제7조 제1항)",
            f"5. 등록결정 후 국가직무발명특허권등 등록요청서(별지 제2호서식)에 의견서·결정서 사본·보상금 서류 첨부해 요청 ({art['registration_request']})",
            f"6. 등록보상금 지급 (특허 {reg['patent']:,}원·실용신안 {reg['utility_model']:,}원·디자인 {reg['design']:,}원 범위, "
            f"동일 발명 1회, {art['registration_compensation']}) — calculate_registration_compensation으로 발명자별 배분",
        ],
        "legal_audit_basis": pm.audit_block("등록보상금"),
    }, "직무발명심의위원회에 올려 직무 해당 여부와 국가 승계 여부를 결정하십시오. 승계하지 않으면 신고일부터 4개월 이내에 발명자에게 서면 통지하고, "
       "승계하면 지체 없이 국가 명의로 출원합니다." + urgent, [unknown[k] for k in missing])


def _national() -> PolicyManager:
    """국유특허 전용 도구는 기본 매니저가 national이면 그것(사용자 지정 파일 포함)을, 아니면 national 프로파일을 씁니다."""
    return policy_manager if policy_manager.is_national else policy_for("national")


EmploymentStatus = Literal["employed", "retired"]
ReductionGround = Literal["none", "unauthorized_filing_after_report", "unreported_own_filing", "confidentiality_breach"]


def apply_compensation_reduction(
    pm: PolicyManager, ground: str, withhold_all: bool = False
) -> Tuple[float, Optional[Dict[str, Any]]]:
    """고시 별표 1 감액기준을 적용해 (지급 비율, 설명)을 돌려줍니다. ground가 none이면 (1.0, None)."""
    if ground == "none":
        return 1.0, None
    table = pm.section("compensation_reduction")
    if ground not in table:
        raise ValueError(f"reduction_ground는 none, {', '.join(table)} 중 하나여야 합니다.")
    entry = table[ground]
    options = entry["pay_ratio_options"]
    ratio = min(options) if withhold_all else max(options)
    note = entry["rule"]
    if len(options) > 1:
        note += " — " + ("전액 미지급을 선택함" if withhold_all else "50% 감액을 적용함 (전액 미지급하려면 withhold_all=True)")
    return ratio, {
        "ground": entry["description"],
        "rule": note,
        "pay_ratio": ratio,
        "basis": pm.articles["compensation_reduction"],
    }


class InventorShare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, description="발명자 이름")
    share_rate: float = Field(..., gt=0, le=1, description="기여 지분 (0~1 소수, 예: 0.7)")
    employment_status: EmploymentStatus = Field("employed", description="수령 시점 신분: employed(재직) / retired(퇴직)")
    tax_free_used_this_year_krw: int = Field(0, ge=0, description="올해 이미 비과세 적용받은 직무발명보상금 (원)")
    marginal_income_tax_rate: Optional[float] = Field(
        None, ge=0, le=0.45, description="재직자 세액 추정용 한계 소득세율 (예: 0.24). 없으면 근로소득 세액은 추정하지 않음"
    )
    is_controlling_shareholder: bool = Field(
        False,
        description="사용자와 특수관계인지 여부 — 법인은 지배주주등, 개인 사용자는 친족 (해당하면 비과세 제외, 소득세법 시행령 제17조의3 제2항)",
    )


def validate_shares(shares: List[InventorShare]) -> None:
    total = sum(Fraction(str(s.share_rate)) for s in shares)
    # 1/3씩 3명 등 이진 부동소수점의 표현 오차만 허용한다.
    if abs(total - 1) > Fraction(1, 10**15):
        # 1/3을 0.333으로 적은 경우: 누구에게 나머지를 줄지는 도구가 정하지 않는다
        rounding = " 반올림으로 생긴 차이라면 합이 1이 되도록 한 사람의 지분에 더해 입력하십시오 (예: 0.334, 0.333, 0.333)." if abs(total - 1) <= Fraction(1, 100) else ""
        raise ValueError(f"지분 합계가 100%가 아닙니다 (현재 {float(total * 100):.15g}%). 지분 합의서를 확인하십시오.{rounding}")


def allocate_pool(pool: int, shares: List[InventorShare]) -> List[int]:
    # 합계 검증 후 원 미만 절사 잔액만 최대 지분자에게 귀속
    weights = [Fraction(str(s.share_rate)) for s in shares]
    total = sum(weights)
    payouts = [int(pool * weight / total) for weight in weights]
    payouts[max(range(len(shares)), key=lambda i: shares[i].share_rate)] += pool - sum(payouts)
    return payouts


def share_percent(rate: float) -> str:
    return format((Decimal(str(rate)) * 100).normalize(), "f") + "%"


def calculate_disposal_compensation(
    contract_income_krw: Annotated[int, Field(ge=0)],
    inventor_shares: Annotated[List[InventorShare], Field(min_length=1)],
    direct_expenses_krw: Annotated[int, Field(ge=0)] = 0,
    payout_ratio: Annotated[Optional[float], Field(gt=0, le=1)] = None,
    deduct_direct_expenses: Optional[bool] = None,
    profile: Optional[ProfileName] = None,
    reduction_ground: ReductionGround = "none",
    withhold_all: bool = False,
) -> Dict[str, Any]:
    """기술료(처분·실시) 수입으로 발명자 보상금을 산출하고 발명자별 비과세·과세 금액을 나눕니다.

    지분(share_rate)은 0~1 소수로 입력하며 합계가 1이어야 합니다.
    세금: 재직 중 수령분은 근로소득(다른 급여와 합산 과세), 퇴직 후 수령분은 기타소득으로 구분하고,
    비과세 한도는 연간 합산 기준이므로 올해 이미 받은 비과세 금액을 빼고 적용합니다.

    Args:
        contract_income_krw: 처분수입금 (기술료 수입, 원)
        inventor_shares: 발명자별 지분·신분 정보
        direct_expenses_krw: 공제할 직접비용 (원, 정책상 공제 대상일 때만 반영)
        payout_ratio: 보상 비율 0~1 (비우면 프로파일 값, 프로파일 값이 없으면 필수)
        deduct_direct_expenses: 직접비용 공제 여부 (비우면 프로파일 값)
        profile: "national"(국유특허 처분보상금), "public_research", "private_company". 비우면 기본 프로파일
        reduction_ground: [국유특허] 고시 별표 1 감액 사유 — "none", "unauthorized_filing_after_report"(신고 후 통지 없이 자기 명의 출원·이전: 전액 미지급),
            "unreported_own_filing"(미신고 자기 명의 출원·이전: 전액 미지급 또는 50%), "confidentiality_breach"(비밀유지 위반: 50%)
        withhold_all: unreported_own_filing에서 전액 미지급을 택하면 True
    """
    shares = [s if isinstance(s, InventorShare) else InventorShare.model_validate(s) for s in inventor_shares]
    if not shares:
        raise ValueError("발명자를 1명 이상 입력하십시오.")
    if contract_income_krw < 0 or direct_expenses_krw < 0:
        raise ValueError("수입금과 비용은 0 이상이어야 합니다.")
    validate_shares(shares)

    pm = policy_for(profile)
    comp = pm.section("disposal_compensation")
    tax = pm.section("income_tax")
    art = pm.articles
    limit = tax["tax_free_limit_annual"]
    ratio = payout_ratio if payout_ratio is not None else comp["payout_ratio"]
    if ratio is None:
        raise ValueError(f"{pm.metadata['notice_name']}의 보상 비율을 payout_ratio로 입력하십시오 (예: 0.5). 정책 YAML에 넣어 두면 생략할 수 있습니다.")
    if not 0 < ratio <= 1:
        raise ValueError("payout_ratio는 0 초과 1 이하여야 합니다.")
    deduct = comp["deduct_direct_expenses"] if deduct_direct_expenses is None else deduct_direct_expenses

    if deduct:
        base = max(0, contract_income_krw - direct_expenses_krw)
        base_note = f"처분수입금 {contract_income_krw:,}원 − 직접비용 {direct_expenses_krw:,}원"
    else:
        base = contract_income_krw
        base_note = f"처분수입금 {contract_income_krw:,}원 (정책상 비용 공제 안 함)"
    reduction = None
    if reduction_ground != "none":
        if not pm.is_national:
            raise ValueError("reduction_ground(고시 별표 1 감액기준)는 국유특허(national) 프로파일에만 적용됩니다.")
        _, reduction = apply_compensation_reduction(pm, reduction_ground, withhold_all)
    pool = int(base * Fraction(str(ratio)))
    if reduction:
        reduction["before_reduction_krw"] = pool
        pool = int(pool * Fraction(str(reduction["pay_ratio"])))

    payouts = allocate_pool(pool, shares)

    table = []
    for s, payout in zip(shares, payouts):
        remaining_free = 0 if s.is_controlling_shareholder else max(0, limit - s.tax_free_used_this_year_krw)
        tax_free = min(payout, remaining_free)
        taxable = payout - tax_free
        row: Dict[str, Any] = {
            "inventor_name": s.name,
            "share_rate": share_percent(s.share_rate),
            "gross_compensation_krw": payout,
            "tax_free_krw": tax_free,
            "taxable_krw": taxable,
        }
        if s.employment_status == "employed":
            row["income_type"] = "근로소득 (재직 중 수령)"
            if taxable and s.marginal_income_tax_rate is not None:
                income_tax = taxable * s.marginal_income_tax_rate
                row["estimated_tax_krw"] = int(round(income_tax * (1 + tax["local_income_tax_ratio"])))
                row["tax_note"] = f"한계세율 {s.marginal_income_tax_rate:.0%} + 지방소득세로 추정. 실제 세액은 급여 원천징수·연말정산에서 확정"
            else:
                row["estimated_tax_krw"] = None if taxable else 0
                row["tax_note"] = "과세분은 다른 근로소득과 합산해 원천징수·연말정산 (세액 추정은 marginal_income_tax_rate 입력 시)" if taxable else "전액 비과세"
        else:
            row["income_type"] = "기타소득 (퇴직 후 수령)"
            row["estimated_tax_krw"] = int(round(taxable * tax["retired_withholding_rate"]))
            row["tax_note"] = (
                f"과세분 원천징수 {tax['retired_withholding_rate']:.0%} (소득세+지방소득세). 다른 기타소득과 합산해 종합과세될 수 있음"
                if taxable
                else "전액 비과세"
            )
        if s.is_controlling_shareholder:
            row["tax_note"] = "지배주주 등 특수관계인은 직무발명보상금 비과세 제외. " + row["tax_note"]
        if payout == 0:
            row["estimated_tax_krw"] = 0
            row["tax_note"] = "지급액 없음"
        if row["estimated_tax_krw"] is None:
            # 세액을 추정하지 못하면 세후 금액을 지급총액과 같게 보여 주지 않는다
            row["net_payout_krw"] = None
            row["net_payout_note"] = f"세후 금액 미산정 — 과세분 {taxable:,}원의 원천징수 후 확정"
        else:
            row["net_payout_krw"] = payout - row["estimated_tax_krw"]
        table.append(row)

    split = ", ".join(f"{row['inventor_name']} {row['gross_compensation_krw']:,}원" for row in table)
    untaxed = [row["inventor_name"] for row in table if row["net_payout_krw"] is None]
    conclusion = f"발명자 보상금은 총 {pool:,}원입니다 ({split}, 세전)."
    if pool == 0:
        conclusion = "지급할 발명자 보상금이 없습니다 (0원)" + (f". 감액 사유: {reduction['ground']} ({reduction['basis']})" if reduction else "") + "."
    elif untaxed:
        conclusion += f" 비과세 한도(연 {limit:,}원)를 넘는 과세분이 있어 세후 금액은 원천징수 후 확정됩니다 (해당: {', '.join(untaxed)})."
    elif not any(row["taxable_krw"] for row in table):
        conclusion += " 전액 비과세입니다."
    else:
        conclusion += " 세후 금액은 추정치입니다."
    if pm.is_national and reduction is None and pool < contract_income_krw // 2:
        conclusion += f" 다만 규정 문언상 하한(처분수입금의 50%, {contract_income_krw // 2:,}원)보다 적어 적용 기준을 지식재산처에 확인해야 합니다."
    no_history = [s.name for s in shares if "tax_free_used_this_year_krw" not in s.model_fields_set and not s.is_controlling_shareholder]
    no_status = [s.name for s in shares if "employment_status" not in s.model_fields_set]
    assumptions = [
        f"{', '.join(no_history)}: 올해 다른 직무발명보상금을 받은 적이 없다고 보고 비과세 한도 전액을 적용했습니다." if no_history and pool else None,
        f"{', '.join(no_status)}: 재직 중이라고 보고 근로소득으로 구분했습니다. 퇴직자면 기타소득(원천징수 {tax['retired_withholding_rate']:.0%})입니다." if no_status and pool else None,
        "직접비용 0원 기준입니다. 공제할 비용이 있으면 보상금이 줄어듭니다." if deduct and direct_expenses_krw == 0 and pool else None,
    ]
    return lead({
        "regulatory_basis": art["disposal_compensation"],
        "compensation_base_krw": base,
        "compensation_base_note": base_note,
        "payout_ratio": ratio,
        "payout_ratio_source": "호출 시 입력" if payout_ratio is not None else "정책 YAML",
        "total_compensation_krw": pool,
        **({"reduction": reduction} if reduction else {}),
        **(
            {"regulation_floor_check": {
                "regulation_text_floor_krw": contract_income_krw // 2,
                "notice_formula_krw": pool,
                "difference_krw": contract_income_krw // 2 - pool,
                "note": (
                    "규정 제17조 제1항 문언(처분수입금의 100분의 50 이상)보다 계산액이 적습니다. "
                    + ("고시 제11조 제2항 산식(직접비용 공제 후 50%)으로 계산한 결과이며" if payout_ratio is None and deduct
                       else f"호출 시 입력한 조건(보상 비율 {ratio:.0%}{', 직접비용 공제' if deduct else ''})으로 계산한 결과이며")
                    + ", 어느 기준을 적용할지는 지식재산처 확인 사항입니다."
                ),
            }}
            if pm.is_national and reduction is None and pool < contract_income_krw // 2
            else {}
        ),
        "payment_table": table,
        "tax_basis": f"{art['tax_free_limit']} — 직무발명보상금 비과세 한도 연 {limit:,}원 (재직·퇴직 수령분 합산)",
        "administrative_checklist": [
            "처분수입금 세입 조치 증빙 첨부",
            "발명자 전원의 지분 합의서 대조",
            "올해 이미 지급된 직무발명보상금(비과세 적용분) 확인",
            "보상금 감액 사유(고시 별표 1: 통지 전 자기 명의 출원·미신고 출원·비밀유지 위반) 해당 여부 점검",
        ],
        "legal_audit_basis": pm.audit_block("처분보상금", "보상 비율", "특수관계"),
    }, conclusion, assumptions)


ApplicantScale = Literal["farmer", "sme", "middle", "large"]


def evaluate_unutilized_free_license(
    registration_years_elapsed: Annotated[Optional[int], Field(ge=0)] = None,
    applicant_scale: Optional[ApplicantScale] = None,
    has_prior_license: Optional[bool] = None,
    has_joint_patentee: Optional[bool] = None,
    joint_consent: Optional[bool] = None,
    registration_date: Optional[KDate] = None,
) -> Dict[str, Any]:
    """등록 후 일정 기간 실시되지 않은 국유특허의 무상 통상실시 해당 여부를 검토합니다.

    Args:
        registration_years_elapsed: 등록 후 경과 연수 (registration_date를 주면 생략)
        applicant_scale: 신청자 규모 ("farmer", "sme", "middle", "large")
        has_prior_license: 그동안 실시(계약) 이력이 있는지 여부
        has_joint_patentee: 민간 공동권리자가 있는지 여부
        joint_consent: 공동권리자 동의서 확보 여부. 확인되지 않은 항목은 생략
        registration_date: 설정등록일. 주면 경과 연수와 요건을 채우는 날을 도구가 계산
    """
    if registration_date:
        today = today_kst()
        if registration_date > today:
            raise ValueError(f"등록일({registration_date.isoformat()})이 오늘({today.isoformat()})보다 뒤입니다. 날짜를 확인하십시오.")
        # 등록일은 빼고 세므로(민법 제157조) n년째 응당일이 지나야 만 n년이 지난 것이다
        elapsed = today.year - registration_date.year
        while elapsed > 0 and period_end(registration_date, months=12 * elapsed) >= today:
            elapsed -= 1
        if registration_years_elapsed is not None and registration_years_elapsed != elapsed:
            raise ValueError(f"등록일로 계산한 경과 연수({elapsed}년)와 registration_years_elapsed({registration_years_elapsed}년)가 다릅니다. 하나만 입력하십시오.")
        registration_years_elapsed = elapsed
    if registration_years_elapsed is None:
        raise ValueError("registration_date(등록일) 또는 registration_years_elapsed(경과 연수)를 입력하십시오.")
    if joint_consent is not None and has_joint_patentee is not True:
        raise ValueError("공동권리자가 있는 경우에만 동의 여부를 입력하십시오.")
    if applicant_scale is not None:
        require_choice(applicant_scale, ("farmer", "sme", "middle", "large"), "applicant_scale")
    if registration_years_elapsed < 0:
        raise ValueError("registration_years_elapsed는 0 이상이어야 합니다.")

    pm = _national()
    rules = pm.section("unutilized_free_license")
    art = pm.articles
    threshold, max_years = rules["unutilized_years_threshold"], rules["max_free_license_years"]

    if registration_years_elapsed < threshold or has_prior_license:
        reason = " ".join(filter(None, [
            f"등록 후 {registration_years_elapsed}년으로 기준({threshold}년)에 못 미칩니다."
            + (f" {day_text(period_end(registration_date, months=12 * threshold) + timedelta(days=1))}부터 기간 요건을 채웁니다."
               if registration_date and not has_prior_license else "")
            if registration_years_elapsed < threshold else "",
            "실시(계약) 이력이 있어 미활용 특허 요건에 해당하지 않습니다." if has_prior_license else "",
        ]))
        return lead({
            "decision": "부적격",
            "missing_fields": [],
            "eligible_for_free_license": False,
            "reason": reason,
            "alternatives": f"유상 통상실시 또는 무상 처분 사유({art['free_disposal_grounds']}) 해당 여부를 검토하십시오.",
            "legal_audit_basis": pm.audit_block("무상실시"),
        }, f"미활용 특허 무상실시 대상이 아닙니다. {reason}")

    missing = {}
    if has_prior_license is None:
        missing["has_prior_license"] = "계약관리대장에서 기존 실시계약 이력을 확인하십시오."
    if has_joint_patentee is None:
        missing["has_joint_patentee"] = "등록원부에서 공동권리자 유무를 확인하십시오."
    cautions = []
    if has_joint_patentee and rules["joint_patentee_written_consent_required"]:
        if joint_consent is not True:
            missing["joint_consent"] = "공동권리자 동의서 확보 여부를 확인하십시오." if joint_consent is None else "공동권리자 동의서를 확보하십시오."
        cautions.append(
            f"공동권리자가 있으므로 무상실시 신청서에 공동권리자의 통상실시 동의서를 첨부해야 합니다 ({art['joint_patentee_consent']}). "
            "민간 지분의 실시료는 별도 협의하십시오."
        )

    decision = "판단보류" if has_prior_license is None else ("조건부" if missing else "적격")
    todo = " ".join(missing.values())
    conclusion = {
        "적격": f"미활용 특허 무상 통상실시 대상입니다 (최대 {max_years}년).",
        "조건부": f"기간·미실시 요건은 충족하지만 공동권리 확인이 남았습니다. {todo}",
        "판단보류": f"등록 후 {threshold}년 기준은 충족하지만 실시 이력을 확인해야 판단할 수 있습니다. {todo}",
    }[decision]
    return lead({
        "decision": decision,
        "eligible_for_free_license": None if missing else True,
        "reason": f"등록 후 {registration_years_elapsed}년으로 기간 기준({threshold}년) 충족. "
                  + ("실시 이력 미확인" if has_prior_license is None else "입력상 기존 실시 이력 없음"),
        "missing_fields": list(missing),
        "next_actions": list(missing.values()) or ["신청서와 증빙서류를 대조하십시오."],
        "applicant_scale": applicant_scale,
        "regulatory_basis": f"{art['free_license']} (미활용 국유특허 활용 촉진)",
        "license_type": "무상 통상실시권",
        "max_free_period": f"최대 {max_years}년",
        "ownership_check": "민간 공동권리자 있음" if has_joint_patentee else (
                "공동권리자 미확인" if has_joint_patentee is None else "국가 단독 소유 (신청 시 등록원부로 확인)"),
        "cautions": cautions,
        "subsequent_terms": {
            "after_free_period": (
                f"최초 무상실시 기간 종료 후 실시계약을 연장하려면 유상으로 해야 하고, 그 뒤 제3자와의 실시계약도 유상 통상실시로 함 "
                f"({art['free_license_paid_conversion']}·제2항)"
            ),
            "sme_preferential_rate": "기업 규모 미확인 — 재실시 우대율 적용 판단 보류" if applicant_scale is None else (
                f"중소기업이 무상실시 종료 후 재실시를 요청하면 실시료 산정 시 기본율을 {rules['sme_renewal_base_rate'] * 100:g}%로 "
                f"낮추어 적용할 수 있음 ({art['sme_renewal_rate']})"
                if applicant_scale == "sme"
                else f"유상 전환 시 실시료는 시행규칙 제11조 산식(기본율 {pm.section('royalty_estimation')['base_rate'] * 100:g}%, 2~4%)으로 산정 — calculate_royalty_estimate"
            ),
        },
        "required_documents": [
            "무상실시 신청서 (고시 별지 제1호서식) — 지식재산처장에게 제출",
            "사업계획서 — ① 사업화 추진일정 ② 사업화 자금 수요 예측 및 조달 계획 ③ 해당 기술분야 사업경험 및 기술축적 정도(시설규모 포함)",
            "무상실시를 하고자 하는 사유서",
            *(["공동권리자의 통상실시 동의서"] if has_joint_patentee else []),
        ],
        "documents_basis": "고시 제4조",
        "licensee_limit_note": (
            f"신청자가 다수이면 과당경쟁 방지를 위해 실시자 수를 제한할 수 있고, 기준은 ① 사업계획서의 실현가능성 ② 신청순서 ({art['licensee_limit']})"
        ),
        "legal_audit_basis": pm.audit_block("무상실시"),
    }, conclusion)


def evaluate_exclusive_renewal(
    cumulative_commercial_revenue_krw: Annotated[int, Field(ge=0)],
    cumulative_investment_krw: Annotated[int, Field(ge=0)],
    expiry_days_remaining: Optional[int] = None,
    followup_research_or_regulatory_tests: Optional[bool] = None,
    diplomatic_or_defense_need: Optional[bool] = None,
    only_licensee_can_practice: Optional[bool] = None,
    inventor_info_unavailable: Optional[bool] = None,
    revenue_insufficient_for_period: Optional[bool] = None,
    has_commercialization_record_or_effort: Optional[bool] = None,
    contract_end_date: Optional[KDate] = None,
) -> Dict[str, Any]:
    """국유특허 전용실시계약의 갱신 가능성을 고시 제10조(발명진흥법 제10조의2)에 따라 검토합니다.

    확인하지 못한 사유는 비워 두십시오. false는 '해당하지 않음을 확인했다'는 뜻으로 씁니다.

    Args:
        cumulative_commercial_revenue_krw: 누적 사업화수익 (원)
        cumulative_investment_krw: 사업화를 위해 투자한 누적 비용 (원)
        expiry_days_remaining: 계약 만료까지 남은 일수 (이미 지났으면 음수, contract_end_date를 주면 생략)
        followup_research_or_regulatory_tests: 사업화를 위한 후속연구 또는 허가·등록 시험을 하려는지 (제1항 제2호)
        diplomatic_or_defense_need: 외교상·국방상 이유로 계속 실시할 필요가 있는지 (제3호)
        only_licensee_can_practice: 전용실시권자의 기술·설비가 아니면 실시하기 어려운지 (제4호)
        inventor_info_unavailable: 발명자 이직·퇴직으로 관련 정보를 다른 자에게 제공할 수 없는지 (제5호)
        revenue_insufficient_for_period: 사업화수익이 전용실시기간에 비해 부족하다고 인정되는지 (제2항)
        has_commercialization_record_or_effort: 사업화 실적이 있거나 사업화 노력을 계속했는지 (제3항 전제 요건).
            모르면 비워 두십시오 — 갱신 사유가 있어도 '판단보류'로 답합니다
        contract_end_date: 계약 만료일. 주면 남은 일수와 신청 마감일을 도구가 계산
    """
    if contract_end_date:
        left = (contract_end_date - today_kst()).days
        if expiry_days_remaining is not None and expiry_days_remaining != left:
            raise ValueError(f"만료일로 계산한 남은 일수({left}일)와 expiry_days_remaining({expiry_days_remaining}일)이 다릅니다. 하나만 입력하십시오.")
        expiry_days_remaining = left
    if expiry_days_remaining is None:
        raise ValueError("contract_end_date(계약 만료일) 또는 expiry_days_remaining(남은 일수)을 입력하십시오.")
    if cumulative_commercial_revenue_krw < 0 or cumulative_investment_krw < 0:
        raise ValueError("수익과 투자 비용은 0 이상이어야 합니다.")

    pm = _national()
    art = pm.articles
    renewal = pm.section("exclusive_renewal")
    deadline = renewal["application_deadline_days_before_expiry"]
    labels = renewal["grounds"]
    min_royalty = pm.section("exclusive_licensing")["minimum_royalty_amount"]

    checks = {
        "revenue_below_investment": cumulative_commercial_revenue_krw < cumulative_investment_krw,
        "followup_research_or_regulatory_tests": followup_research_or_regulatory_tests,
        "diplomatic_or_defense_need": diplomatic_or_defense_need,
        "only_licensee_can_practice": only_licensee_can_practice,
        "inventor_info_unavailable": inventor_info_unavailable,
    }
    grounds = [labels[k] for k, met in checks.items() if met]
    if checks["revenue_below_investment"]:
        grounds[0] += f" — 수익 {cumulative_commercial_revenue_krw:,}원 < 투자 {cumulative_investment_krw:,}원"

    on_time = expiry_days_remaining >= deadline
    apply_by: Optional[date] = None
    if contract_end_date:
        apply_by = contract_end_date - timedelta(days=deadline)
        while holiday_name(apply_by) is not None:  # 거꾸로 세는 기한은 휴일이라고 뒤로 미룰 수 없다
            apply_by -= timedelta(days=1)
    late_note = ""
    missing: List[str] = []
    unchecked = [k for k, met in checks.items() if met is None]
    if revenue_insufficient_for_period is None:
        unchecked.append("revenue_insufficient_for_period")
    effort_unknown = has_commercialization_record_or_effort is None
    if has_commercialization_record_or_effort is False:
        decision, assessment = "부적격", "갱신 불가 — 사업화 실적이나 계속된 사업화 노력이 있어야 합니다 (제10조 제3항)"
    elif not on_time:
        decision, assessment = "부적격", "신청 기한 경과 (제10조 제4항)"
        late_note = (
            f" 신청 마감은 {day_text(apply_by)}이었습니다." if contract_end_date else ""
        ) + " 마감 전에 이미 신청했다면 신청일을 확인해 다시 판단하십시오."
    elif not grounds and not revenue_insufficient_for_period and unchecked:
        missing += unchecked + (["has_commercialization_record_or_effort"] if effort_unknown else [])
        decision = "판단보류"
        assessment = "수익이 투자 비용 이상이라 제1호 사유는 없음 — 확인하지 않은 나머지 사유가 하나라도 해당하는지 확인해야 결론을 낼 수 있음"
    elif not grounds and not revenue_insufficient_for_period:
        decision, assessment = "부적격", "갱신 사유 없음 (제10조 제1항 각 호에 해당하지 않음)"
    elif effort_unknown:
        missing.append("has_commercialization_record_or_effort")
        decision = "판단보류"
        assessment = "갱신 사유는 있으나 사업화 실적·계속된 사업화 노력 여부(제10조 제3항 전제 요건)를 확인해야 결론을 낼 수 있음"
    elif grounds:
        decision, assessment = "적격", "갱신 사유 충족 (제10조 제1항)"
    else:
        decision = "조건부"
        assessment = "제1항 사유는 없으나 사업화수익이 기간에 비해 부족 — 발명기관·수탁기관 협의 후 갱신 허락 가능 (제10조 제2항)"

    conclusion = {
        "적격": f"갱신을 신청할 수 있습니다. 사유: {'; '.join(grounds)}. 만료 {deadline}일 전까지 신청하십시오.",
        "조건부": "고시 제10조 제1항 사유는 없지만 사업화수익이 전용실시기간에 비해 부족하므로, 발명기관·수탁기관과 협의하면 갱신을 허락받을 수 있습니다 (같은 조 제2항).",
        "부적격": f"갱신할 수 없습니다. 사유: {assessment.removeprefix('갱신 불가 — ')}.{late_note}",
        "판단보류": (
            "갱신 사유는 있지만, 사업화 실적이 있거나 사업화 노력을 계속했는지 확인해야 판단할 수 있습니다 (고시 제10조 제3항)."
            if grounds or revenue_insufficient_for_period
            else "수익이 투자 비용 이상이라 투자비 미회수 사유는 없습니다. 후속연구, 외교·국방, 대체 곤란, 발명자 정보, 수익 부족 가운데 해당하는 사유가 있는지 확인해야 합니다 (고시 제10조 제1항·제2항)."
        ),
    }[decision]
    if apply_by and decision != "부적격":
        conclusion += (
            f" 신청 마감은 {day_text(apply_by)}입니다({days_left_text(apply_by, today_kst())})." if apply_by >= today_kst()
            else " 신청 마감이 휴일에 걸려 있으니 오늘 바로 신청하십시오."
        )
    return lead({
        "decision": decision,
        **({"missing_fields": missing} if missing else {}),
        **({"contract_end_date": contract_end_date.isoformat(), "apply_by": apply_by.isoformat()} if contract_end_date and apply_by else {}),
        "assessment": assessment,
        "regulatory_basis": f"{art['exclusive_renewal']} (전용실시계약의 갱신)",
        "verified_renewal_grounds": grounds,
        "all_grounds": list(labels.values()),
        "application_deadline_status": (
            f"기한 내 (만료 {expiry_days_remaining}일 전, 기준: 만료일 기준 {deadline}일 전까지 신청)"
            if on_time
            else f"기한 경과 ({f'만료 {expiry_days_remaining}일 전' if expiry_days_remaining >= 0 else f'만료 후 {-expiry_days_remaining}일 지남'}, 기준: 만료일 기준 {deadline}일 전까지 신청)"
        ),
        "contract_method": f"갱신 재계약은 경쟁입찰 예외로 수의계약 가능 ({art['exclusive_renewal_private_contract']})",
        "financial_conditions": (
            f"갱신 시에도 최소실시료({min_royalty:,}원 이상, {art['exclusive_minimum_royalty']} 제2항) 적용. "
            "최소실시료·전용실시기간 등은 협의하여 기존 계약과 달리 정할 수 있음 (제10조 제5항)"
        ),
        "legal_audit_basis": pm.audit_block("갱신"),
    }, conclusion)
