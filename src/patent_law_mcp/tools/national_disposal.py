"""국가직무발명특허권등(국유특허) 처분·보상·수탁기관 업무 도구

근거: 국가공무원 등 직무발명의 처분·관리 및 보상 등에 관한 규정(영)·시행규칙, 지식재산처 고시(업무 운영요령).
기준값과 조항 번호는 모두 정책 YAML(policies/kipo_notice_rules.yaml)에서 읽습니다.

- calculate_royalty_estimate: 실시료·매각 예정가격 (시행규칙 제11조)
- calculate_registration_compensation: 등록보상금 (규정 제16조)
- plan_national_disposal: 처분 방식·계약기간·입찰 공고·제출 서류 판정 (규정 제10조·제11조, 시행규칙 제5조~제9조)
- get_trustee_obligations: 수탁기관 업무 일정·의무 (고시 제15조~제19조, 시행규칙 제12조·제13조, 규정 제18조)
- guide_national_dispute: 국유특허 심판·소송 대응 절차 (고시 제21조~제24조)
"""

import calendar
from datetime import date, timedelta
from fractions import Fraction
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional

from pydantic import Field

from patent_law_mcp.dates import KDate
from patent_law_mcp.config import today_kst
from patent_law_mcp.answer import day_text, days_left_text, lead
from patent_law_mcp.tools.deadlines import adjust_for_holidays, holiday_name, period_end
from patent_law_mcp.policies.policy_manager import PolicyManager, policy_for, policy_manager
from patent_law_mcp.tools.employee_invention_practice import (
    InventorShare, ReductionGround, apply_compensation_reduction, allocate_pool, share_percent, validate_shares,
)


def _national() -> PolicyManager:
    return policy_manager if policy_manager.is_national else policy_for("national")


def _add_years(d: date, years: int) -> date:
    y = d.year + years
    return d.replace(year=y, day=min(d.day, calendar.monthrange(y, d.month)[1]))


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


# ---------------------------------------------------------------- 실시료·매각 예정가격
RoyaltyPurpose = Literal["license", "sale"]


def calculate_royalty_estimate(
    annual_factory_prices_krw: Annotated[List[Annotated[int, Field(gt=0)]], Field(min_length=1, max_length=30)],
    share_rate: Annotated[float, Field(gt=0, le=1)],
    annual_sales_quantities: Annotated[Optional[List[Annotated[int, Field(ge=0)]]], Field(max_length=30)] = None,
    base_rate: Annotated[Optional[float], Field(gt=0, le=0.1)] = None,
    purpose: RoyaltyPurpose = "license",
    license_type: Literal["non_exclusive", "exclusive"] = "non_exclusive",
    sme_relicense_after_free_license: bool = False,
    comparable_sale_prices_krw: Annotated[Optional[List[Annotated[int, Field(gt=0)]]], Field(max_length=20)] = None,
) -> Dict[str, Any]:
    """국유특허 실시료 예정가격(또는 매각 예정가격)을 시행규칙 제11조 산식으로 계산합니다.

    실시료 예정가격 = 총판매예정수량 × 제품의 판매단가 × 점유율 × 기본율
    - 총판매예정수량: 실시기간 중 매 연도별 판매예정수량의 합
    - 판매단가: 실시기간 중 매 연도별 공장도가격의 평균
    - 점유율: 단위 제품 생산에 해당 특허가 이용되는 비율
    - 기본율: 3% (실용적 가치·산업상 이용가능성을 고려해 2~4%)
    판매예정수량을 예측할 수 없으면 제품 단위당 실시료(판매단가 × 점유율 × 기본율)만 계산합니다.

    Args:
        annual_factory_prices_krw: 실시기간 중 연도별 공장도가격 (원, 연도 순서). 1개만 주면 전 기간 동일 가격으로 봄
        share_rate: 점유율 0~1 (예: 부품 원가 비중 등 근거로 산정한 0.3)
        annual_sales_quantities: 연도별 판매예정수량 (연도 순서). 비우면 단위당 실시료만 계산
        base_rate: 기본율 (비우면 3%). 2%~4% 범위 밖이면 오류
        purpose: "license"(전용·통상실시 실시료) 또는 "sale"(매각 — 존속기간 전체의 실시료 추정총액 기준)
        license_type: "non_exclusive"(통상실시) 또는 "exclusive"(전용실시, 최소실시료 비교)
        sme_relicense_after_free_license: 무상실시 종료 후 중소기업 재실시 요청이면 True (고시 제7조, 기본율 2%로 낮출 수 있음)
        comparable_sale_prices_krw: 매각에서 실시료 추정총액을 정할 수 없을 때 참고할 유사 특허 매매실례가격 (원)
    """
    pm = _national()
    art = pm.articles
    rule = pm.section("royalty_estimation")
    lo, hi = rule["base_rate_min"], rule["base_rate_max"]
    sme_rate = pm.section("unutilized_free_license")["sme_renewal_base_rate"]
    if not 0 < share_rate <= 1:
        raise ValueError("share_rate(점유율)는 0 초과 1 이하 소수로 입력하십시오 (예: 0.3).")
    if any(p <= 0 for p in annual_factory_prices_krw):
        raise ValueError("공장도가격은 0보다 커야 합니다.")

    if base_rate is None:
        rate = sme_rate if sme_relicense_after_free_license else rule["base_rate"]
        rate_note = (
            f"중소기업 재실시 기본율 {sme_rate:.0%} — 무상실시 종료 후 중소기업이 재실시를 요청한 경우 낮추어 적용할 수 있음 ({art['sme_renewal_rate']})"
            if sme_relicense_after_free_license
            else f"기본율 {rule['base_rate']:.0%} ({art['royalty_estimation']} 제3항 제4호)"
        )
    else:
        allowed = lo - 1e-9 <= base_rate <= hi + 1e-9 or (sme_relicense_after_free_license and abs(base_rate - sme_rate) < 1e-9)
        if not allowed:
            raise ValueError(f"기본율은 {lo:.0%} 이상 {hi:.0%} 이하로 정할 수 있습니다 ({art['royalty_estimation']} 제3항 제4호). 입력: {share_percent(base_rate)}")
        rate = base_rate
        rate_note = f"입력 기본율 {share_percent(base_rate)} — 실용적 가치·산업상 이용가능성 등 조정 근거를 기록하십시오 ({art['royalty_estimation']} 제3항 제4호 단서)"

    price_sum = sum(annual_factory_prices_krw)
    count = len(annual_factory_prices_krw)
    unit_price = Fraction(price_sum, count)
    price_text = f"{price_sum // count:,}원" if price_sum % count == 0 else f"({price_sum:,}원 ÷ {count})"
    unit_royalty = unit_price * Fraction(str(share_rate)) * Fraction(str(rate))
    rate_text = share_percent(rate)
    factors = f"{price_text} × {share_rate} × {rate_text}"
    result: Dict[str, Any] = {
        "purpose": "매각 예정가격" if purpose == "sale" else "실시료 예정가격",
        "inputs": {
            "unit_price_krw": int(unit_price) if unit_price.denominator == 1 else float(unit_price),
            "factory_price_sum_krw": price_sum,
            "years_priced": count,
            "unit_price_basis": f"연도별 공장도가격 {len(annual_factory_prices_krw)}개 평균",
            "share_rate": share_rate,
            "base_rate": rate,
            "base_rate_basis": rate_note,
        },
        "unit_royalty_krw": round(unit_royalty),
        "unit_formula": f"{factors} ≈ {round(unit_royalty):,}원/개",
        "rounding": "단위액과 총액은 각각 원 단위 반올림(정확히 절반이면 짝수). 총액은 반올림 전 단위액으로 계산합니다.",
    }
    warnings: List[str] = []

    if annual_sales_quantities:
        if len(annual_factory_prices_krw) not in (1, len(annual_sales_quantities)):
            raise ValueError("연도별 공장도가격과 판매예정수량의 연도 수가 다릅니다 (가격을 1개만 주면 전 기간 동일 가격으로 계산).")
        total_qty = sum(annual_sales_quantities)
        total = round(total_qty * unit_royalty)
        result.update({
            "total_sales_quantity": total_qty,
            "estimated_price_krw": total,
            "formula": f"총판매예정수량 {total_qty:,}개 × {factors} ≈ {total:,}원",
            "basis": (
                f"{art['sale_price_basis']} 제1호 — 존속기간 실시료 추정총액 (제2항·제3항 산식으로 추정)"
                if purpose == "sale"
                else f"{art['royalty_estimation']} 제2항·제3항 (예정가격은 실시기간의 총액, 같은 조 제5항 본문)"
            ),
            "years_covered": len(annual_sales_quantities),
        })
    else:
        result.update({
            "estimated_price_krw": None,
            "basis": (
                f"{art['royalty_estimation']} 제5항 단서 — 총판매예정수량을 예측할 수 없어 제품 단위당 실시료 예정가격으로 정함"
                if purpose == "license"
                else f"매각 예정가격은 총액으로 정해야 합니다 ({art['royalty_estimation']} 제5항 본문). 단위당 실시료는 참고값이며, "
                "제5항 단서(단위당 예정가격)는 전용·통상실시에만 적용됩니다"
            ),
        })
        if purpose == "license":
            warnings.append("단위당 실시료로 계약하면 매출 보고·정산 조항(판매 수량 확인 방법)을 계약서에 넣으십시오.")

    max_years = pm.section("disposal_procedure")["max_contract_years"]
    if purpose == "license" and len(annual_sales_quantities or []) > max_years:
        warnings.append(
            f"판매예정수량을 {len(annual_sales_quantities or [])}년치 입력했습니다. 실시계약은 {max_years}년 이내가 원칙이고 준비기간·존속기간 만료 임박 사유가 있어야 "
            f"더 길게 할 수 있습니다 ({art['contract_term']}). 실제 계약기간의 수량만 넣었는지 확인하십시오."
        )

    if purpose == "sale":
        result["sale_price_rule"] = (
            f"매각 예정가격은 존속기간 실시료 추정총액을 기준으로 하고, 이를 정할 수 없으면 유사 특허권등의 매매실례가격을 기준으로 함 "
            f"({art['sale_price_basis']} 제1호·제2호). 연도별 판매예정수량은 남은 존속기간 전체를 입력하십시오."
        )
        if not annual_sales_quantities:
            if comparable_sale_prices_krw:
                result["comparable_sale_prices_krw"] = sorted(comparable_sale_prices_krw)
                result["comparable_range"] = f"{min(comparable_sale_prices_krw):,}원 ~ {max(comparable_sale_prices_krw):,}원"
                result["basis"] = f"{art['sale_price_basis']} 제2호 — 유사 특허권등 매매실례가격 (대표값 선택 근거는 별도 기록)"
            else:
                warnings.append(f"실시료 추정총액도 매매실례가격도 없으면 지식재산처장이 발명기관의 장과 협의하여 정합니다 ({art['royalty_estimation']} 제4항).")
        elif comparable_sale_prices_krw:
            warnings.append(
                f"입력한 매매실례가격은 쓰지 않았습니다. 실시료 추정총액을 계산할 수 있으면 그 금액이 기준입니다 ({art['sale_price_basis']} 제1호)."
            )
        result["procedure"] = f"매각은 경쟁입찰이 원칙입니다 ({art['exclusive_competitive_bidding']})."

    if purpose == "license" and license_type == "exclusive":
        excl = pm.section("exclusive_licensing")
        minimum = excl["minimum_royalty_amount"]
        result["minimum_royalty"] = (
            f"전용실시권자는 실시료의 일부로 {minimum:,}원 이상을 계약일부터 {excl['payment_deadline_days']}일 이내 납부 ({art['exclusive_minimum_royalty']})"
        )
        total = result.get("estimated_price_krw")
        if total is not None and total < minimum:
            warnings.append(f"산정 총액 {total:,}원이 최소실시료 {minimum:,}원보다 적습니다. 최소실시료 이상으로 정하십시오.")

    result["checklist"] = [
        f"예정가격은 발명기관의 장이 낸 자료를 참작해 결정 ({art['opinion_hearing']}, 시행규칙 제10조 제1항)",
        "필요하면 특허 평가 전문기관의 평가 결과를 고려 (시행규칙 제10조 제2항)",
        "점유율 산정 근거(부품 원가 비중, 청구항 대응 기능 비중 등)를 기록",
    ]
    result["warnings"] = warnings
    result["legal_audit_basis"] = pm.audit_block("예정가격 산식")
    total = result["estimated_price_krw"]
    if total is not None:
        conclusion = f"{result['purpose']}은 {total:,}원입니다 ({result['formula']})."
        if purpose == "license" and license_type == "exclusive" and total < pm.section("exclusive_licensing")["minimum_royalty_amount"]:
            conclusion += f" 전용실시 최소실시료 {pm.section('exclusive_licensing')['minimum_royalty_amount']:,}원보다 적으므로 그 이상으로 정해야 합니다."
        if purpose == "license" and len(annual_sales_quantities or []) > max_years:
            conclusion += f" 다만 {len(annual_sales_quantities or [])}년치 수량으로 계산했으니, 계약기간 원칙({max_years}년 이내)을 넘겨도 되는 사유가 있는지 확인해야 합니다."
    elif purpose == "sale":
        conclusion = (
            f"실시료 추정총액을 계산할 수 없어 유사 특허 매매실례가격({result['comparable_range']})을 기준으로 정합니다."
            if comparable_sale_prices_krw
            else f"매각 예정가격(총액)은 아직 정할 수 없습니다. 남은 존속기간의 연도별 판매예정수량이나 매매실례가격이 필요합니다. 단위당 {result['unit_royalty_krw']:,}원은 참고값입니다."
        )
    else:
        conclusion = f"판매예정수량이 없어 제품 단위당 실시료 {result['unit_royalty_krw']:,}원으로 정합니다. 총액을 내려면 연도별 판매예정수량이 필요합니다."
    years = len(annual_sales_quantities or [])
    return lead(result, conclusion, [
        f"공장도가격 1개를 {years}년 내내 같은 가격으로 보았습니다." if years > 1 and count == 1 else None,
    ])


# ---------------------------------------------------------------- 등록보상금
RightType = Literal["patent", "utility_model", "design"]
_RIGHT_LABEL = {"patent": "특허권", "utility_model": "실용신안권", "design": "디자인권"}


def calculate_registration_compensation(
    right_type: RightType,
    inventor_shares: Annotated[List[InventorShare], Field(min_length=1)],
    already_paid_for_same_invention: Optional[bool] = None,
    number_of_rights: Annotated[int, Field(ge=1, le=100)] = 1,
    reduction_ground: ReductionGround = "none",
    withhold_all: bool = False,
    rights_already_paid: Annotated[Optional[int], Field(ge=0, le=100)] = None,
) -> Dict[str, Any]:
    """국가직무발명특허권등 등록보상금 상한을 발명자 지분대로 나눕니다 (규정 제16조).

    Args:
        right_type: "patent"(특허권), "utility_model"(실용신안권), "design"(디자인권)
        inventor_shares: 발명자별 지분 (0~1 소수, 합계 1)
        already_paid_for_same_invention: 같은 직무발명에 이미 등록보상금을 받았으면 True (한 번만 지급). 모르면 비움
        number_of_rights: 등록된 권리 수 (서로 다른 직무발명의 권리마다 지급)
        reduction_ground: 고시 별표 1 감액 사유 — "none", "unauthorized_filing_after_report"(전액 미지급),
            "unreported_own_filing"(전액 미지급 또는 50%), "confidentiality_breach"(50%)
        withhold_all: unreported_own_filing에서 전액 미지급을 택하면 True
        rights_already_paid: number_of_rights 중 같은 직무발명으로 이미 등록보상금을 받은 권리 수
            (권리가 여럿이고 already_paid_for_same_invention=True이면 필요)
    """
    pm = _national()
    art = pm.articles
    if right_type not in _RIGHT_LABEL:
        raise ValueError(f"right_type은 {', '.join(_RIGHT_LABEL)} 중 하나여야 합니다.")
    shares = [s if isinstance(s, InventorShare) else InventorShare.model_validate(s) for s in inventor_shares]
    validate_shares(shares)
    per_right = pm.section("registration_compensation")[right_type]
    base = {
        "right_type": _RIGHT_LABEL[right_type],
        "regulatory_basis": f"{art['registration_compensation']} 제1항 (각 권리마다 {per_right:,}원 범위에서 예산 등을 고려해 고시로 정함)",
        "legal_audit_basis": pm.audit_block("감액") if reduction_ground != "none" else pm.audit_block("등록보상금 쟁점"),
    }
    once_rule = f"등록보상금은 동일한 직무발명에 대하여 한 번만 지급합니다 ({art['registration_compensation']} 제2항)."
    paid = rights_already_paid or 0
    if already_paid_for_same_invention and rights_already_paid is None:
        if number_of_rights > 1:
            # 서로 다른 직무발명의 권리 묶음이면 일부만 이미 받았을 수 있다 — 전부 0원으로 단정하지 않는다
            return lead({**base, "decision": "판단보류", "payable": None, "total_compensation_krw": None,
                    "missing_fields": ["rights_already_paid"],
                    "reason": f"{number_of_rights}개 권리 중 이미 등록보상금을 받은 권리 수를 알려 주십시오. {once_rule}"},
                    f"이미 등록보상금을 받은 권리 수를 알아야 금액을 정할 수 있습니다. {once_rule}")
        paid = 1
    if paid > number_of_rights:
        raise ValueError("rights_already_paid는 number_of_rights보다 클 수 없습니다.")
    if paid == number_of_rights:
        return lead({**base, "decision": "부적격", "payable": False, "total_compensation_krw": 0, "reason": once_rule},
                    f"등록보상금을 지급할 수 없습니다. {once_rule}")

    pool = per_right * (number_of_rights - paid)
    reduce_ratio, reduction = apply_compensation_reduction(pm, reduction_ground, withhold_all)
    if reduction:
        reduction["before_reduction_krw"] = pool
        pool = int(pool * Fraction(str(reduce_ratio)))
    payouts = allocate_pool(pool, shares)
    split = ", ".join(f"{s.name} {p:,}원" for s, p in zip(shares, payouts))
    conclusion = (
        f"등록보상금은 최대 {pool:,}원입니다 ({split}). 상한이며 실제 지급액은 예산 등을 고려해 정합니다."
        if pool else f"등록보상금을 지급하지 않습니다 (0원). 감액 사유: {reduction['ground']} ({art['compensation_reduction']})."
    )
    return lead({
        **base,
        "payable": pool > 0,
        "amount_is_upper_bound": True,
        "total_compensation_krw": pool,
        **({"reduction": reduction} if reduction else {}),
        **({"rights_already_paid": paid, "payable_rights": number_of_rights - paid, "once_rule": once_rule} if paid else {}),
        "payment_table": [
            {"inventor_name": s.name, "share_rate": share_percent(s.share_rate), "compensation_krw": p} for s, p in zip(shares, payouts)
        ],
        "checklist": [
            f"감액기준(별표 1) 해당 여부 확인 — 통지 전 자기 명의 출원·이전(전액 미지급), 미신고 출원·이전(전액 미지급 또는 50%), 비밀유지 위반(50%) ({art['compensation_reduction']})",
            "같은 직무발명에 대해 다른 권리(분할·변경 출원 등)로 이미 받았는지 확인",
            f"등록요청 서류(별지 제2호서식 등록요청서, 직무발명 의견서, 등록결정서·등록증 사본, 보상금 지급 서류) 구비 ({art['registration_request']})",
            f"직무발명보상금 비과세 한도 연 {pm.section('income_tax')['tax_free_limit_annual']:,}원 합산 확인 ({art['tax_free_limit']})",
        ],
    }, conclusion, [
        "같은 직무발명으로 이미 등록보상금을 받은 적이 없다고 보았습니다. 받았다면 지급할 수 없습니다."
        if already_paid_for_same_invention is None and rights_already_paid is None and pool else None,
    ])


# ---------------------------------------------------------------- 처분 방식·절차 판정
DisposalType = Literal["non_exclusive", "exclusive", "sale"]
Handler = Literal["kipo", "trustee"]


def _earliest_bid_date(today: date, notice_by: Callable[[date], date]) -> date:
    """오늘(휴일이면 다음 업무일) 공고할 때 안전한 가장 이른 입찰일. 입찰일도 업무일로 잡습니다."""
    day = today
    while notice_by(day) < today or holiday_name(day) is not None:
        day += timedelta(days=1)
    return day


def plan_national_disposal(
    disposal_type: DisposalType,
    free_ground: Annotated[Optional[int], Field(ge=1, le=4)] = None,
    private_contract_exception: Annotated[Optional[int], Field(ge=1, le=7)] = None,
    handled_by: Handler = "kipo",
    contract_start_date: Optional[KDate] = None,
    patent_expiry_date: Optional[KDate] = None,
    preparation_years: Annotated[int, Field(ge=0, le=10)] = 0,
    bid_date: Optional[KDate] = None,
    applicant_type: Literal["corporation", "individual", "no_business_registration"] = "corporation",
) -> Dict[str, Any]:
    """국유특허 처분 방식(유상·무상, 수의계약·경쟁입찰), 계약기간 상한, 입찰 공고 기한, 제출·확인 서류를 판정합니다.

    Args:
        disposal_type: "non_exclusive"(통상실시권 허락), "exclusive"(전용실시권 설정), "sale"(매각)
        free_ground: 무상 처분 사유 번호 1~4 (규정 제10조 제2항 각 호). 유상이면 비움
        private_contract_exception: 전용실시·매각을 수의계약으로 하려는 경우 그 사유 번호 1~7 (규정 제11조 제2항 단서 각 호)
        handled_by: "kipo"(지식재산처 직접) 또는 "trustee"(수탁기관)
        contract_start_date: 계약(예정)일 — 주면 계약기간 상한일을 계산
        patent_expiry_date: 존속기간 만료일 — 계약일부터 4년 이내 만료면 만료일까지 연장 가능
        preparation_years: 실시 준비기간(년). 1년 이상이면 그 기간만큼 연장 가능
        bid_date: 입찰(예정)일 — 주면 공고 마감일(30일 전)을 계산
        applicant_type: 처분받을 자 "corporation"(법인), "individual"(개인사업자), "no_business_registration"(사업자등록 없음)
    """
    pm = _national()
    art = pm.articles
    proc = pm.section("disposal_procedure")
    excl = pm.section("exclusive_licensing")
    exceptions = excl["private_contract_exceptions"]
    label = {"non_exclusive": "통상실시권 허락", "exclusive": "전용실시권 설정", "sale": "매각"}[disposal_type]
    warnings: List[str] = []
    steps: List[str] = []
    documents: List[str] = []

    if free_ground == 3:
        if handled_by == "trustee":
            warnings.append("국가기관 직접 실시(제3호)는 지식재산처장의 승인 사항입니다. 수탁기관 계약 절차가 아닙니다.")
        ground_text = proc["free_disposal_grounds"][2]
        return lead({
            "disposal": f"{label} — 국가기관 직접 실시 승인",
            "handled_by": "지식재산처",
            "consideration": f"무상 — {ground_text} ({art['free_disposal_grounds']})",
            "method": f"지식재산처장 승인 ({art['free_use_by_state_agency']}) — 수의계약·경쟁입찰 절차 아님",
            "contract_term": None,
            "bid_notice": None,
            "procedure_steps": [
                f"국가기관의 장(발명기관의 장 포함)이 무상실시 승인신청서를 지식재산처장에게 제출 ({art['free_use_by_state_agency']})",
                f"무상실시 기간·조건에 관해 발명기관의 장 및 관계기관의 장 의견 청취 ({art['opinion_hearing']})",
                "승인 후 공공의 목적 범위에서 직접 실시. 무상이므로 처분보상금(규정 제17조)은 없음",
            ],
            "documents_from_applicant": [
                "무상실시 승인신청서 (시행규칙 별지 제3호서식)",
                "해당 국가직무발명특허권등의 실시에 관한 사업계획서",
                "무상실시를 하려는 사유서",
            ],
            "identity_checks": None,
            "private_contract_exceptions": [],
            "warnings": warnings,
            "legal_audit_basis": pm.audit_block("처분 방식"),
        }, "국가기관이 직접 실시하는 경우이므로 계약이나 입찰 없이 지식재산처장의 무상실시 승인을 받습니다.")

    if handled_by == "trustee" and disposal_type == "sale":
        raise ValueError(f"수탁기관의 위탁업무는 전용실시권 설정·통상실시권 허락과 홍보 등 관리입니다 ({art['trustee_scope']}). 매각은 지식재산처가 직접 처분합니다.")

    if disposal_type != "sale" and contract_start_date and patent_expiry_date and patent_expiry_date <= contract_start_date:
        raise ValueError(
            f"존속기간 만료일({patent_expiry_date.isoformat()})이 계약일({contract_start_date.isoformat()})보다 늦지 않아 실시계약을 할 수 없습니다. 날짜를 확인하십시오."
        )

    if contract_start_date is None and patent_expiry_date and patent_expiry_date < today_kst():
        raise ValueError(f"존속기간이 {patent_expiry_date.isoformat()}에 끝나 처분할 권리가 없습니다. 만료일을 확인하십시오 (지난 계약을 검토하는 것이면 contract_start_date도 입력하십시오).")

    # 유상·무상
    if free_ground is not None:
        ground_text = proc["free_disposal_grounds"][free_ground - 1]
        consideration = f"무상 — {ground_text} ({art['free_disposal_grounds']})"
        if free_ground in (1, 2):
            documents.append("무상실시를 하려는 사유서 (수의계약신청서에 첨부)")
        else:
            warnings.append("제4호(국가시책 추진)는 지식재산처장이 필요하다고 인정해야 합니다. 인정 근거 문서를 확보하십시오.")
        if disposal_type != "non_exclusive" and private_contract_exception is None:
            warnings.append(
                "무상 처분은 입찰금액이 없어 경쟁입찰로 진행할 수 없습니다. 전용실시·매각을 무상으로 하려면 수의계약 예외 사유"
                f"({art['exclusive_competitive_bidding']} 단서)를 private_contract_exception으로 지정하거나 유상으로 진행하십시오."
            )
            documents = [d for d in documents if "수의계약신청서에 첨부" not in d]
    else:
        consideration = f"유상 (원칙, {art['free_disposal_grounds']} 본문) — 예정가격은 calculate_royalty_estimate로 산정 ({art['royalty_estimation']})"

    # 처분 방법
    if disposal_type == "non_exclusive":
        method = f"수의계약 ({art['non_exclusive_private_contract']})"
        if private_contract_exception is not None:
            warnings.append("통상실시권은 원래 수의계약이므로 private_contract_exception은 필요 없습니다.")
    elif private_contract_exception is not None:
        method = f"수의계약 — 예외 사유: {exceptions[private_contract_exception - 1]} ({art['exclusive_competitive_bidding']} 단서)"
    elif free_ground is not None:
        method = f"미정 — 무상이면 경쟁입찰을 할 수 없어 수의계약 예외 사유가 필요함 ({art['exclusive_competitive_bidding']} 단서)"
    else:
        method = f"경쟁입찰 ({art['exclusive_competitive_bidding']} 본문)"
    undecided = method.startswith("미정")

    competitive = method.startswith("경쟁입찰")
    opinion = f"예정가격 결정·무상실시 조건 등에 관해 발명기관의 장 및 관계기관의 장 의견 청취 ({art['opinion_hearing']})"
    if undecided:
        steps.append(f"수의계약 예외 사유 해당 여부를 먼저 확정 ({art['exclusive_competitive_bidding']} 단서) — 해당 사유가 없으면 유상 경쟁입찰로 진행")
    if competitive:
        steps.append(opinion + " — 예정가격은 입찰 전에 정해 둠")
        steps.append(
            f"입찰일 {proc['bid_notice_days']}일 전까지 명칭·처분 종류·입찰 일시와 장소·참가 자격 등을 공고 — {proc['bid_notice_place']} ({art['bid_notice']})"
        )
        if disposal_type == "exclusive":
            documents.append(f"입찰자의 국유특허권 실시에 관한 사업계획서 ({art['exclusive_bidder_plan']} 제1항)")
            steps.append(f"사업계획서·사업화 가능성·특허 특성·입찰금액·위원회 심의 등을 고려해 전용실시권자 결정 ({art['exclusive_bidder_plan']} 제2항)")
    else:
        if undecided:
            warnings.append("아래 절차와 서류는 수의계약 예외 사유가 인정되는 경우를 기준으로 적었습니다.")
        documents += [
            "수의계약신청서 (시행규칙 별지 제4호서식)",
            *[
                d for d in proc["private_contract_documents"]
                if not d.startswith("무상실시 사유서") and not (free_ground is not None and d.startswith("매수대금 또는 실시료"))
            ],
        ]
        steps.append(f"수의계약신청서를 지식재산처장 또는 수탁기관의 장에게 제출 ({art['private_contract_application']})")

        steps.append(opinion)
    steps.append(f"계약서 작성 — 필수 기재: {', '.join(proc['contract_required_items'])} ({art['contract_items']} 제2항)")
    if handled_by == "trustee":
        steps.append(f"수탁기관은 기재사항을 갖춘 계약서와 신청서류로 지식재산처장 승인을 받고, 체결 후 완료문서 송부 ({art['trustee_contract_approval']} 제2항)")
        notice_items = [i for i in proc["result_notice_items"] if not (free_ground is not None and ("대금" in i or "처분보상금" in i))]
        steps.append(
            f"처분결과 통지 — 계약서 사본 + {', '.join(notice_items)} ({art['disposal_result_notice']})"
            + (" — 무상이라 대금 수납·처분보상금 사항 없음" if free_ground is not None else "")
        )
    else:
        steps.append(
            "처분 내용을 발명기관의 장에게 통지 → 발명기관의 장이 발명자에게 통지 (규정 제14조 제1항·제2항). 무상 처분이라 처분보상금(규정 제17조)은 없음"
            if free_ground is not None
            else "처분 내용과 처분보상금 지급 사항을 발명기관의 장에게 통지 → 발명기관의 장이 발명자에게 통지 (규정 제14조 제1항·제2항)"
        )
    if disposal_type == "exclusive" and free_ground is not None:
        steps.append(f"무상 처분이라 최소실시료 납부 단계 없음 — 무상 사유(규정 제10조 제2항 제{free_ground}호) 근거 서류를 계약 서류에 첨부")
        steps.append(f"전용실시권 설정등록 ({art['exclusive_license_registration']})")
    elif disposal_type == "exclusive":
        steps.append(f"최소실시료 {excl['minimum_royalty_amount']:,}원 이상을 계약일부터 {excl['payment_deadline_days']}일 이내 납부 ({art['exclusive_minimum_royalty']})")
        steps.append(f"전용실시권 설정등록 ({art['exclusive_license_registration']})")

    identity = {
        "corporation": [proc["identity_checks"][0], proc["identity_checks"][2]],
        "individual": [proc["identity_checks"][1], proc["identity_checks"][2]],
        "no_business_registration": [proc["identity_checks"][2], proc["identity_checks"][3]],
    }[applicant_type]

    term: Dict[str, Any] = {"max_years_rule": f"{proc['max_contract_years']}년 이내 ({art['contract_term']} 본문)"}
    if disposal_type == "sale":
        term = {"max_years_rule": "해당 없음 (매각)"}
    elif contract_start_date:
        end = _add_years(contract_start_date, proc["max_contract_years"])
        reasons = []
        if preparation_years >= proc["preparation_extension_min_years"]:
            end = _add_years(end, preparation_years)
            reasons.append(f"준비기간 {preparation_years}년만큼 연장 ({art['contract_term']} 제1호)")
        if (
            patent_expiry_date
            and patent_expiry_date <= _add_years(contract_start_date, proc["near_expiry_years"])
            and patent_expiry_date > end
        ):
            end = patent_expiry_date
            reasons.append(f"존속기간이 계약일부터 {proc['near_expiry_years']}년 이내 만료 → 만료 시까지 연장 가능 ({art['contract_term']} 제2호)")
        if patent_expiry_date and end > patent_expiry_date:
            end = patent_expiry_date
            reasons.append(f"존속기간 만료일({patent_expiry_date.isoformat()})을 넘길 수 없으므로 만료일로 제한")
        # 계약기간이 시작일 0시부터면 시작일을 넣어 세므로(민법 제157조 단서) 응당일 전날이 만 3년이다
        safe_end = end if end == patent_expiry_date else end - timedelta(days=1)
        term.update({
            "contract_start_date": contract_start_date.isoformat(),
            "latest_end_date": end.isoformat(),
            "recommended_end_date": safe_end.isoformat(),
            "extensions": reasons,
        })
        if safe_end != end:
            term["note"] = ("latest_end_date는 시작일을 빼고 센 날, recommended_end_date는 시작일을 넣어 센 날입니다. "
                            "계약기간이 시작일 0시부터면 시작일도 기간에 들어가므로(민법 제157조 단서) recommended_end_date로 정하면 어느 해석으로도 한도를 넘지 않습니다.")
    if preparation_years and preparation_years < proc["preparation_extension_min_years"]:
        warnings.append(f"준비기간이 {proc['preparation_extension_min_years']}년 미만이면 연장 사유가 아닙니다.")

    def safe_notice_date(bid_day: date) -> date:
        """입찰일을 빼고 거꾸로 세어 만 30일을 확보하고, 휴일이면 앞선 업무일로 당긴 공고일."""
        day = bid_day - timedelta(days=proc["bid_notice_days"] + 1)
        while holiday_name(day) is not None:
            day -= timedelta(days=1)
        return day

    today = today_kst()
    bid: Optional[Dict[str, Any]] = None
    if competitive and bid_date:
        days = proc["bid_notice_days"]
        literal = bid_date - timedelta(days=days)
        # 민법 제157조식 역산(입찰일 불산입)이면 공고일과 입찰일 사이에 만 30일이 있어야 하므로 하루 더 앞선다.
        # 거꾸로 세는 기간은 공휴일이라고 뒤로 미룰 수 없으므로, 공휴일이면 그 전 업무일로 앞당긴다.
        safe = safe_notice_date(bid_date)
        bid = {
            "bid_date": bid_date.isoformat(),
            "notice_deadline": literal.isoformat(),
            "recommended_notice_by": safe.isoformat(),
            **({"earliest_feasible_bid_date": feasible.isoformat()} if (feasible := _earliest_bid_date(today, safe_notice_date) if safe < today else None) else {}),
            "note": f"시행규칙 제7조 '입찰일 {days}일 전까지' — notice_deadline은 입찰일에서 {days}일을 뺀 날, "
                    "recommended_notice_by는 입찰일을 빼고 거꾸로 세어 만 30일을 확보하고 공휴일·토요일을 피한 날입니다. 늦어도 recommended_notice_by까지 공고하면 어느 해석으로도 안전합니다.",
        }
    elif bid_date and not competitive:
        warnings.append("처분 방법이 정해지지 않아 입찰 공고일을 계산하지 않았습니다." if undecided else "수의계약이므로 입찰 공고가 필요 없습니다.")

    paid_text = "무상" if free_ground is not None else "유상"
    if undecided:
        conclusion = f"{label}을 무상으로 하려면 수의계약 예외 사유가 필요합니다. 해당 사유가 없으면 유상 경쟁입찰로 진행해야 합니다."
    else:
        conclusion = f"{label}은 {paid_text}·{'경쟁입찰로' if competitive else '수의계약으로'} 진행합니다."
    if term.get("latest_end_date"):
        conclusion += f" 계약기간 종료일은 {day_text(date.fromisoformat(term['recommended_end_date']))} 이전으로 정하십시오."
    elif disposal_type != "sale":
        conclusion += f" 계약기간은 {proc['max_contract_years']}년 이내가 원칙입니다."
    if bid:
        notice_by = date.fromisoformat(bid["recommended_notice_by"])
        if "earliest_feasible_bid_date" in bid:
            conclusion += (
                f" 아직 공고하지 않았다면 입찰일을 늦춰야 합니다: {bid_date.isoformat()} 입찰의 안전한 공고일({day_text(notice_by)})이 지났고, "
                f"오늘 공고하면 입찰은 {day_text(date.fromisoformat(bid['earliest_feasible_bid_date']))}부터 가능합니다."
            )
        else:
            conclusion += f" 입찰 공고는 {day_text(notice_by)}까지 하면 안전합니다."
    assumptions = [
        "수의계약 예외 사유가 없다고 보았습니다. 해당 사유가 있으면 수의계약으로 할 수 있습니다." if competitive else None,
        "무상 처분 사유가 없다고 보았습니다." if free_ground is None else None,
    ]
    return lead({
        **({"decision": "판단보류", "missing_fields": ["private_contract_exception"]} if undecided else {}),
        "disposal": label,
        "handled_by": "수탁기관" if handled_by == "trustee" else "지식재산처",
        "consideration": consideration,
        "method": method,
        "contract_term": term,
        "bid_notice": bid,
        "procedure_steps": steps,
        "documents_from_applicant": documents,
        "identity_checks": {
            "items": identity,
            "how": "행정정보 공동이용으로 확인하고, 확인할 수 없거나 동의하지 않으면 서류 제출 (시행규칙 제9조 제3항)",
        },
        "private_contract_exceptions": exceptions if disposal_type != "non_exclusive" else [],
        "warnings": warnings,
        "legal_audit_basis": pm.audit_block("처분 방식"),
    }, conclusion, assumptions)


# ---------------------------------------------------------------- 수탁기관 업무
def get_trustee_obligations(
    as_of: Optional[KDate] = None,
    contract_end_dates: Annotated[Optional[List[KDate]], Field(max_length=200)] = None,
    organization_change_date: Optional[KDate] = None,
    disposal_income_krw: Annotated[Optional[int], Field(ge=0)] = None,
) -> Dict[str, Any]:
    """국유특허 수탁기관의 정기 보고·통지 기한과 처분 건별 의무를 정리합니다.

    Args:
        as_of: 기준일 (비우면 오늘) — 다가오는 분기 실적보고 기한을 계산
        contract_end_dates: 관리 중인 실시계약 만료일 목록 — 만료 후 정산 대상 표시
        organization_change_date: 수탁기관·조직 변경일 — 서면 통보 기한(30일) 계산
        disposal_income_krw: 처분수입금 — 기여보상금 상한(15%) 계산
    """
    pm = _national()
    art = pm.articles
    ob = pm.section("trustee_obligations")
    proc = pm.section("disposal_procedure")
    today = as_of or today_kst()
    day = ob["quarterly_report_day"]

    reports = []
    for year in (today.year - 1, today.year, today.year + 1):
        for q in range(1, 5):
            quarter_end = date(year, q * 3, calendar.monthrange(year, q * 3)[1])
            # 기한 말일이 토·공휴일이면 다음 날로 (민법 제161조, 같은 도구의 다른 기한 계산과 같은 규칙)
            due = adjust_for_holidays(_add_months(quarter_end.replace(day=1), 1).replace(day=day))["date"]
            reports.append({"quarter": f"{year}년 {q}분기", "quarter_end": quarter_end, "due": due})
    upcoming = [r for r in reports if r["due"] >= today][:4]
    last_quarter = max((r for r in reports if r["quarter_end"] < today), key=lambda r: r["quarter_end"])

    result: Dict[str, Any] = {
        "as_of": today.isoformat(),
        "quarterly_reports": [
            {"quarter": r["quarter"], "report_due": r["due"].isoformat(), "what": "처분·관리 실적보고서 + 처분·관리 대장 통지"} for r in upcoming
        ],
        "current_status": (
            f"{last_quarter['quarter']} 실적보고 기한 {last_quarter['due'].isoformat()}"
            + (" — 기한 경과, 제출 여부 확인" if last_quarter["due"] < today else " — 기한 전")
            + (f". 다음 기한: {upcoming[0]['quarter']} {upcoming[0]['due'].isoformat()}" if upcoming and upcoming[0]["quarter"] != last_quarter["quarter"] else "")
        ),
        "recurring_obligations": [
            f"분기 실적보고서를 다음 달 {day}일까지 지식재산처장에게 제출 ({art['quarterly_report']} 제1항)",
            f"처분·관리 대장 작성·비치, 분기별로 지식재산처장에게 통지 ({art['ledger']}) — 통지일은 규정에 없어 실적보고와 함께 보내는 방식 권장",
            f"실적보고 정확성을 위해 관련 자료를 체계적으로 구축·관리 ({art['quarterly_report']} 제3항)",
        ],
        "per_contract_obligations": [
            f"계약서 필수 기재: {', '.join(proc['contract_required_items'])} ({art['contract_items']} 제2항)",
            f"계약서·신청서류를 갖춰 지식재산처장 승인 후 체결, 체결 완료문서 송부 ({art['trustee_contract_approval']} 제2항)",
            f"처분결과 통지 — 계약서 사본 + {', '.join(proc['result_notice_items'])} ({art['disposal_result_notice']}, 규정 제14조 제3항)",
            f"계약기간 만료 후 정산서류를 받아 정산하고 결과를 지식재산처에 송부해 실시료 납부고지서 발부 (계약상 선납분은 만료 전 발부 가능) ({art['trustee_settlement']})",
        ],
        "prohibitions": [
            f"정당한 실시료 외의 금전·물품을 실시자나 관련 제3자로부터 받을 수 없음 ({art['trustee_no_extra_payment']})",
            "법령에 따라 공정하게 처리하고, 공공성·투명성·권리자 보호에 노력 (고시 제15조 제3항·제4항)",
        ],
        "scope": f"위탁업무: 전용실시권 설정·통상실시권 허락, 국유특허 홍보 등 관리 ({art['trustee_scope']}). 매각은 위탁 대상 아님",
    }
    if contract_end_dates:
        ended = sorted(d for d in contract_end_dates if d < today)
        result["settlement_due"] = {
            "expired_contracts": [d.isoformat() for d in ended],
            "upcoming_expiries": sorted(d.isoformat() for d in contract_end_dates if d >= today),
            "action": (
                "만료된 계약은 정산서류를 받아 정산 후 결과 송부"
                if ended
                else "만료된 계약 없음" + (" — 만료 예정 계약은 정산서류(매출·실시 실적) 제출을 미리 안내" if any(d >= today for d in contract_end_dates) else "")
            ),
        }
    if organization_change_date:
        result["change_notice_due"] = {
            "change_date": organization_change_date.isoformat(),
            "deadline": adjust_for_holidays(organization_change_date + timedelta(days=ob["change_notice_days"]))["date"].isoformat(),
            "basis": f"변경일부터 {ob['change_notice_days']}일 이내 서면 통보 ({art['trustee_change_notice']})",
        }
    if disposal_income_krw is not None:
        ratio = ob["contribution_compensation_max_ratio"]
        result["contribution_compensation"] = {
            "upper_bound_krw": int(disposal_income_krw * ratio),
            "basis": f"처분수입금의 100분의 {ratio * 100:g} 범위에서 예산 등을 고려해 고시로 정함 ({art['contribution_compensation']}). 실제 지급액은 지식재산처 결정",
        }
    result["legal_audit_basis"] = pm.audit_block("기여보상금") if disposal_income_krw is not None else pm.audit_block("수탁기관 의무")
    due = last_quarter if last_quarter["due"] >= today else upcoming[0]
    conclusion = f"다음 실적보고({due['quarter']})는 {day_text(due['due'])}까지입니다 ({days_left_text(due['due'], today)})."
    if last_quarter["due"] < today:
        conclusion += f" {last_quarter['quarter']} 보고는 기한({last_quarter['due'].isoformat()})이 지났으니 제출했는지 확인하십시오."
    if contract_end_dates and result["settlement_due"]["expired_contracts"]:
        conclusion += f" 만료된 계약 {len(result['settlement_due']['expired_contracts'])}건은 정산해야 합니다."
    if organization_change_date:
        notice_due = date.fromisoformat(result["change_notice_due"]["deadline"])
        conclusion += f" 조직 변경 통보는 {day_text(notice_due)}까지입니다 ({days_left_text(notice_due, today)})."
    if disposal_income_krw is not None:
        conclusion += f" 기여보상금 상한은 {result['contribution_compensation']['upper_bound_krw']:,}원입니다."
    return lead(result, conclusion)


# ---------------------------------------------------------------- 심판·소송
def guide_national_dispute(
    case_type: Literal["trial", "litigation"],
    trial_lost: bool = False,
    decision_served_date: Optional[KDate] = None,
) -> Dict[str, Any]:
    """국유특허(국가 명의 등록 산업재산권)에 심판이 청구되거나 특허법원 소송이 생겼을 때의 대응 절차를 안내합니다.

    Args:
        case_type: "trial"(특허심판) 또는 "litigation"(특허법원 전속관할 소송)
        trial_lost: 심결에서 패소했으면 True (소 제기 여부 협의 단계 안내)
        decision_served_date: 심결 등본을 송달받은 날. 주면 소 제기 기한(30일, 불변기간)을 계산
    """
    if decision_served_date and (case_type != "trial" or not trial_lost):
        raise ValueError("decision_served_date는 case_type='trial', trial_lost=true(심결 패소)일 때만 입력하십시오.")
    if decision_served_date and decision_served_date > today_kst():
        raise ValueError(f"송달일({decision_served_date.isoformat()})이 오늘보다 뒤입니다. 날짜를 확인하십시오.")
    pm = _national()
    art = pm.articles
    if case_type == "trial":
        steps = [
            "특허법·실용신안법·디자인보호법의 심판 규정 준용 (고시 제21조 제1항)",
            "심판청구서 부본이 지식재산처에 송달되면 지식재산처장이 발명기관의 장에게 통보 (같은 조 제2항)",
            "발명기관의 장이 심판당사자를 지정 — 발명자·관계자 의견서 제출 등 심판업무 총괄 대응 (같은 조 제3항)",
            "심판당사자는 대리인을 선임할 수 있고, 선임 즉시 특허심판원에 대리인 선임 신고 (고시 제22조)",
            "대리인 보수는 예산 범위에서 「변호사 보수 규정」(법무부훈령) 준용 (고시 제22조 제2항)",
            "심결문이 송달되면 지식재산처장이 즉시 발명기관의 장에게 통보 (고시 제21조 제4항)",
        ]
        if trial_lost:
            steps.append("패소한 경우 지식재산처장이 발명기관의 장과 협의하여 소 제기 여부 결정 (고시 제21조 제4항) — 소는 심결 등본을 송달받은 날부터 30일 이내(불변기간) 제기 (특허법 제186조 제3항·제4항)")
        basis = art["trial_procedure"]
    else:
        steps = [
            "「국가를 당사자로 하는 소송에 관한 법률」 준용 (고시 제23조 제1항)",
            "소장 부본이 지식재산처에 접수되면 지식재산처장이 발명기관의 장에게 통보, 발명기관의 장이 소송 수행 (같은 조 제2항)",
            "발명기관의 장은 법원 출석·변론·검찰청 보고 등 진행 상황을 지식재산처장에게 알림 (같은 조 제3항)",
            "변호사를 소송대리인으로 선임할 수 있고, 선임 즉시 지식재산처장에게 통보 (고시 제24조 제1항)",
            "대리인 보수는 예산 범위에서 「변호사 보수 규정」 준용 (고시 제24조 제2항)",
        ]
        basis = art["litigation_procedure"]
    schedule: Optional[Dict[str, Any]] = None
    if case_type == "litigation":
        conclusion = "발명기관의 장이 소송을 수행하고, 진행 상황을 지식재산처장에게 알립니다."
    elif trial_lost:
        conclusion = "심결 등본을 송달받은 날부터 30일(불변기간) 안에 소를 제기해야 하므로, 지식재산처장과 발명기관의 장이 바로 소 제기 여부를 협의해야 합니다."
        if decision_served_date:
            nominal = period_end(decision_served_date, days=30)
            due = adjust_for_holidays(nominal)["date"]
            schedule = {
                "decision_served_date": decision_served_date.isoformat(), "nominal_end": nominal.isoformat(), "deadline": due.isoformat(),
                "basis": "특허법 제186조 제3항·제4항, 말일이 토요일·공휴일이면 다음 날 (민법 제161조)",
                "note": "불변기간이라 하루라도 지나면 소를 낼 수 없습니다. 말일을 기다리지 말고, 심결문의 부가기간 지정 여부도 확인하십시오 (특허법 제186조 제5항).",
            }
            if due < today_kst():
                conclusion = (f"소 제기 기한({day_text(due)})이 지났습니다. 부가기간 지정이나 추후보완 사유가 있는지 바로 확인하십시오.")
            else:
                conclusion = (
                    f"심결 취소의 소는 {day_text(due)}까지 내야 합니다({days_left_text(due, today_kst())}, 불변기간). "
                    "지식재산처장과 발명기관의 장이 바로 소 제기 여부를 협의해야 합니다."
                )
    else:
        conclusion = "지식재산처장의 통보를 받은 발명기관의 장이 심판당사자를 지정해 대응합니다."
    return lead({"case_type": "특허심판" if case_type == "trial" else "특허법원 소송", "basis": basis, "steps": steps,
            **({"filing_deadline": schedule} if schedule else {}),
            "legal_audit_basis": pm.audit_block("심판")}, conclusion)
