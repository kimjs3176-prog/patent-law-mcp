"""국유특허 기술실시계약 실무 도구

- design_licensing_terms: 통상·전용실시 계약조건 초안 (기준값은 정책 YAML에서 읽음)
- review_licensing_contract: 계약서 초안의 필수 조항 1차 점검 (부정·면제 문구 인식)
"""

import calendar
import re
from datetime import date, timedelta
from typing import Annotated, Any, Dict, List, Literal, Optional, Sequence

from pydantic import Field

from patent_law_mcp.answer import lead

from patent_law_mcp.policies.policy_manager import ProfileName, policy_for

LicenseType = Literal["non_exclusive", "exclusive"]
CompanyScale = Literal["farmer", "sme", "middle", "large"]


def require_choice(value: str, allowed: Sequence[str], name: str) -> str:
    """MCP 밖에서 직접 호출될 때도 허용값을 강제합니다 (예: '전용실시'를 조용히 통상실시로 처리하지 않도록)."""
    if value not in allowed:
        raise ValueError(f"{name}은(는) {', '.join(allowed)} 중 하나여야 합니다 (입력: {value!r}).")
    return value


def _pct(rate: float) -> str:
    """요율을 계산에 쓴 값 그대로 보여 준다 (0.999%를 '1.00%'로 반올림해 표시하지 않음)."""
    return f"{rate * 100:.4f}".rstrip("0").rstrip(".") + "%"


def design_licensing_terms(
    patent_id: str,
    license_type: LicenseType = "non_exclusive",
    company_scale: CompanyScale = "sme",
    target_territory: str = "대한민국",
    contract_period_years: Annotated[int, Field(ge=1, le=20)] = 3,
    expected_sales_annual: Annotated[Optional[int], Field(ge=0)] = None,
    profile: Optional[ProfileName] = None,
    share_rate: Annotated[Optional[float], Field(gt=0, le=1)] = None,
) -> Dict[str, Any]:
    """기술실시계약 조건 초안을 산출합니다 (국유특허는 최소실시료·경쟁입찰 등 고시·규정 기준 반영).

    Args:
        patent_id: 대상 특허번호
        license_type: "non_exclusive"(통상실시) 또는 "exclusive"(전용실시)
        company_scale: "farmer"(농어업인), "sme"(중소기업), "middle"(중견기업), "large"(대기업)
        target_territory: 실시 지역
        contract_period_years: 계약 기간(년)
        expected_sales_annual: 실시 제품 예상 연매출(원). 주면 연간 경상기술료를 추정합니다
        profile: "national"(국유특허), "public_research"(대학·출연연), "private_company"(민간). 비우면 기본 프로파일
        share_rate: 국유특허 점유율 0~1 (단위 제품에 특허가 이용되는 비율). 주면 시행규칙 제11조 요율을 계산
    """
    if share_rate is not None and not 0 < share_rate <= 1:
        raise ValueError("share_rate는 0 초과 1 이하여야 합니다.")
    require_choice(license_type, ("non_exclusive", "exclusive"), "license_type")
    require_choice(company_scale, ("farmer", "sme", "middle", "large"), "company_scale")
    if not 1 <= contract_period_years <= 20:
        raise ValueError("contract_period_years는 1~20년이어야 합니다.")
    if expected_sales_annual is not None and expected_sales_annual < 0:
        raise ValueError("expected_sales_annual은 0 이상이어야 합니다.")

    is_exclusive = license_type == "exclusive"
    pm = policy_for(profile)
    national = pm.is_national
    art = pm.articles
    practice = pm.section("contract_practice")
    excl = pm.section("exclusive_licensing") if national else {}
    min_royalty = excl.get("minimum_royalty_amount", 0)
    deadline = excl.get("payment_deadline_days")
    if national:
        # 국유특허: 시행규칙 제11조 산식 (공장도가격 × 점유율 × 기본율). 기업 규모별 참고 요율은 쓰지 않는다
        royalty_rule = pm.section("royalty_estimation")
        lump_sum = min_royalty if is_exclusive else 0
        running_rate = royalty_rule["base_rate"] * (share_rate if share_rate is not None else 1.0)
        rate_basis = (
            f"{art['royalty_estimation']}: 실시료 예정가격 = 총판매예정수량 × 판매단가(연도별 공장도가격 평균) × 점유율 × 기본율 "
            f"{royalty_rule['base_rate']:.0%} (2~4% 조정 가능). 정밀 산정은 calculate_royalty_estimate를 쓰십시오"
        )
        running_text = (
            f"공장도가격 × 점유율 {share_rate:g} × 기본율 {royalty_rule['base_rate']:.0%} = 공장도가격의 {_pct(running_rate)}"
            if share_rate is not None
            else f"공장도가격 × 점유율 × 기본율 {royalty_rule['base_rate']:.0%} (점유율 미입력 — share_rate를 주면 요율 계산)"
        )
    else:
        rate = practice["reference_rates_by_scale"][company_scale]
        lump_sum = rate["lump_sum"] * (practice["exclusive_lump_sum_multiplier"] if is_exclusive else 1)
        running_rate = rate["running_rate"] * (practice["exclusive_running_multiplier"] if is_exclusive else 1)
        rate_basis = f"{rate['description']} — 기관 내부 참고 요율이며 법정 요율이 아닙니다"
        running_text = f"실시 제품 순매출액의 {_pct(running_rate)}"

    financial: Dict[str, Any] = {
        "lump_sum_fee_krw": int(round(lump_sum)),  # 2.3배 등 부동소수 곱의 절사 오차(6,899,999원) 방지
        "lump_sum_payment": f"계약 체결일부터 {deadline}일 이내 납부" if national and is_exclusive else "계약서에서 납부 기한 지정",
        "running_royalty_rate": running_text,
        "rate_basis": rate_basis,
        "minimum_royalty_rule": (
            f"전용실시 최소실시료 {min_royalty:,}원 이상, 계약일부터 {deadline}일 이내 납부 ({art['exclusive_minimum_royalty']})"
            if national and is_exclusive
            else ("해당 없음 (통상실시)" if national else "해당 없음 (국유특허 고시 기준은 이 프로파일에 적용되지 않음)")
        ),
    }
    if expected_sales_annual is not None and (not national or share_rate is not None):
        financial["estimated_annual_running_royalty_krw"] = int(round(expected_sales_annual * running_rate))
        financial["estimate_basis"] = (
            f"예상 연매출(공장도가격 기준) {expected_sales_annual:,}원 × {_pct(running_rate)}"
            if national
            else f"예상 연매출 {expected_sales_annual:,}원 × {_pct(running_rate)}"
        )
    elif expected_sales_annual is not None:
        financial["estimate_basis"] = "국유특허는 점유율(share_rate)이 있어야 실시료를 추정합니다 (시행규칙 제11조 제3항 제3호)."

    procedures: List[str] = []
    if not national:
        procedures.append(f"{pm.metadata['notice_name']}에 따른 내부 심의·승인 절차를 거치십시오 ({pm.metadata['parent_regulation']}).")
        if is_exclusive:
            procedures.append(f"전용실시권은 등록해야 효력이 생깁니다 ({art['exclusive_license_registration']}). 등록비용 부담 주체를 명시하십시오.")
    elif is_exclusive:
        if excl["competitive_bidding_required"]:
            procedures.append(
                f"전용실시권 설정은 경쟁입찰이 원칙입니다 ({art['exclusive_competitive_bidding']}). "
                "수의계약은 같은 항 단서 각 호의 사유에 해당할 때만 가능합니다."
            )
        procedures.append(f"전용실시권은 등록해야 효력이 생깁니다 ({art['exclusive_license_registration']}). 등록비용 부담 주체를 명시하십시오.")
    else:
        procedures.append(f"통상실시권 허락은 수의계약으로 합니다 ({art['non_exclusive_private_contract']}).")
    if national and company_scale == "farmer":
        procedures.append(f"농어업인 소득 증대 목적이면 무상 처분 사유({art['free_disposal_grounds']}) 해당 여부를 먼저 검토하십시오.")

    clauses = [
        {
            "clause": "불실시 해지특약",
            "detail": f"계약일부터 {practice['due_diligence_years']}년 이내에 정당한 사유 없이 사업화에 착수하지 않으면 해지할 수 있음",
            "basis": "기관 실무 기준",
        },
        {
            "clause": "재실시권(Sub-license) 제한",
            "detail": "실시권자는 사전 서면 승인 없이 제3자에게 재실시권을 설정하거나 실시권을 양도할 수 없음",
            "basis": "기관 실무 기준",
        },
        {
            "clause": "매출 보고 및 장부 열람",
            "detail": f"매 사업연도 종료 후 {practice['sales_report_deadline_days']}일 이내 매출 보고, 관리기관의 장부 열람 요구권",
            "basis": "기관 실무 기준 (경상기술료 정산·감사 대비)",
        },
    ]
    if national and is_exclusive:
        renewal = pm.section("exclusive_renewal")
        clauses.insert(0, {
            "clause": "전용실시 최소실시료 납부",
            "detail": f"실시료의 일부로 {min_royalty:,}원 이상을 계약일부터 {deadline}일 이내 납부",
            "basis": art["exclusive_minimum_royalty"],
        })
        clauses.append({
            "clause": "갱신 신청 기한",
            "detail": f"갱신을 원하면 만료 {renewal['application_deadline_days_before_expiry']}일 전까지 사유 증빙과 함께 신청",
            "basis": art["exclusive_renewal"],
        })

    if national and is_exclusive:
        financial["private_contract_exceptions"] = excl["private_contract_exceptions"]
    warnings: List[str] = []
    if national:
        max_years = pm.section("disposal_procedure")["max_contract_years"]
        if contract_period_years > max_years:
            warnings.append(
                f"계약기간 {contract_period_years}년은 {max_years}년 상한을 넘습니다 ({art['contract_term']}). "
                f"준비기간 1년 이상 또는 존속기간 4년 내 만료 사유가 없으면 {max_years}년 이내로 정하십시오 — plan_national_disposal로 상한일 확인"
            )
    elif not lump_sum and not running_rate:
        warnings.append(
            f"'{company_scale}' 참고 요율이 0원·0%로 설정되어 있어 무상 실시로 설계됩니다. 국유특허의 무상 처분 사유(국가 규정)는 "
            f"이 프로파일({pm.profile})에 적용되지 않으므로, 기관·사내 기준 요율을 정책 파일에 입력하거나 무상 근거를 따로 확인하십시오."
        )
    kind = "전용실시" if is_exclusive else "통상실시"
    estimate = financial.get("estimated_annual_running_royalty_krw")
    conclusion = f"{kind} {contract_period_years}년 조건 초안입니다. {'최소실시료' if national else '정액'} {financial['lump_sum_fee_krw']:,}원"
    if national and not is_exclusive:
        conclusion = f"{kind} {contract_period_years}년 조건 초안입니다. 정액 기술료 없음"
    conclusion += f", 경상 기술료는 {running_text.split(' (점유율 미입력')[0]}입니다." + (f" 연간 약 {estimate:,}원으로 추정됩니다." if estimate is not None else "")
    if warnings:
        conclusion += f" 먼저 확인할 점: {warnings[0]}"
    assumptions = [
        "점유율을 받지 못해 요율과 금액을 확정하지 못했습니다. share_rate를 주면 계산합니다." if national and share_rate is None else None,
        "예상 매출을 받지 못해 연간 기술료를 추정하지 않았습니다." if expected_sales_annual is None else None,
    ]
    return lead({
        "patent_id": patent_id,
        "license_structure": {
            "type": "전용실시권 (Exclusive License)" if is_exclusive else "통상실시권 (Non-exclusive License)",
            "contract_period": f"{contract_period_years}년",
            "territory": target_territory,
            "field_of_use": "계약서에 지정 (전 산업 분야 또는 지정 제품군)",
        },
        "financial_terms": financial,
        "required_procedures": procedures,
        "mandatory_practice_clauses": clauses,
        **({"warnings": warnings} if warnings else {}),
        "legal_audit_basis": pm.audit_block("예정가격 산식") if national else pm.audit_block("요율"),
    }, conclusion, assumptions) | ({"contract_term_rule": f"계약기간 {pm.section('disposal_procedure')['max_contract_years']}년 이내 (준비기간 1년 이상·존속기간 4년 내 만료 시 연장 가능, {art['contract_term']}) — plan_national_disposal로 상한일 계산"} if national else {})


# ---------------------------------------------------------------- 계약서 검토
# "1억 2백만원", "10,000,000원", "1천만 원" — 앞이 숫자·쉼표면 시작하지 않아 긴 숫자열에서도 선형 시간
_AMOUNT_RE = re.compile(r"(?<![\d,])((?:\d[\d,]{0,20}\s*(?:억|천만|백만|십만|만|천)\s*){0,4}\d?[\d,]{0,20})\s*원(?!\s*단위)")
_AMOUNT_PART_RE = re.compile(r"(\d[\d,]*)\s*(억|천만|백만|십만|만|천)?")
_UNIT = {None: 1, "천": 1_000, "만": 10_000, "십만": 100_000, "백만": 1_000_000, "천만": 10_000_000, "억": 100_000_000}
_DAYS_RE = re.compile(r"(?<!\d)(\d{1,4})\s*일\s*(?:이내|내에|내(?![가-힣])|안에|까지)")
# 부정 어미: "할 수 없다", "할 수는 없다", "하지는 못한다", "하지 아니한다"
_CANNOT = r"수\s*(?:는|도)?\s*없"
_NOT = r"(?:는|도)?\s*(?:아니|않|못)"


_ACT = r"(?:생산|제조|사용|판매|대여|수입|수출|전시)"
_PRACTICE_ACTS = _ACT + r"(?:\s*(?:[,·ㆍ‧、/]|및|또는|하거나|하고)\s*" + _ACT + r")*\s*(?:[,·ㆍ‧、/]|및|또는|하거나|하고)\s*양도" \
    r"|양도(?:\s*(?:[,·ㆍ‧、/]|및|또는|하거나|하고)\s*" + _ACT + r")+"


# "금 삼백만원", "일금 일천오백만 원정" — 한글 숫자 금액
_KO_DIGIT = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
# '금' 없이 쓴 한 글자('천원', '만 원', '이 원칙')는 단위나 다른 말이므로 금액으로 보지 않는다
_KO_AMOUNT_RE = re.compile(
    r"(?<![가-힣\d])(?<!\d\s)(?<!단위\s)(?<!단위:)(?<!단위:\s)"
    r"(?:일?금\s*([일이삼사오육칠팔구십백천만억]{1,30})|([일이삼사오육칠팔구십백천만억]{2,30}))\s*원"
    r"(?!\s*단위)(?=$|[^가-힣]|정|을|은|이|으로|의|에|과|까지|부터|미만|상당|씩)"
)
# "₩3,000,000", "금3,000,000" 뒤에 '원'이 없는 표기
_WON_SIGN_RE = re.compile(r"[₩￦\\]\s*(\d[\d,]{0,20})(?![\d,]*\s*(?:원|억|천|백|십|만))")
_KO_DAYS_RE = re.compile(r"(?<![가-힣])([이삼사오육칠팔구]?십[일이삼사오육칠팔구]?)\s*일\s*(?:이내|내에|내(?![가-힣])|안에|까지)")
_DATE = r"(\d{4})\s*(?:년|[.\-/])\s*(\d{1,2})\s*(?:월|[.\-/])\s*(\d{1,2})\s*(?:일|\.)?"
_DATE_RANGE_RE = re.compile(_DATE + r"\s*(?:\([월화수목금토일]\)\s*)?(?:부터|에서|[~∼～〜\-–])\s*" + _DATE)


def _ko_number(text: str) -> Optional[int]:
    """'삼백만' → 3000000. 숫자로 읽을 수 없으면 None."""
    total = section = digit = 0
    for ch in text:
        if ch in _KO_DIGIT:
            if digit:
                return None
            digit = _KO_DIGIT[ch]
        elif ch in "십백천":
            section += (digit or 1) * {"십": 10, "백": 100, "천": 1000}[ch]
            digit = 0
        else:
            total += (section + digit or 1) * (10_000 if ch == "만" else 100_000_000)
            section = digit = 0
    return total + section + digit or None


def _period_months(sentence: str) -> List[int]:
    """'2027년 1월 1일부터 2029년 12월 31일까지'를 개월 수로 바꿉니다 (하루라도 남으면 한 달로 올림)."""
    out = []
    for m in _DATE_RANGE_RE.finditer(sentence):
        try:
            start, end = date(*map(int, m.groups()[:3])), date(*map(int, m.groups()[3:]))
        except ValueError:
            continue
        if end <= start:
            continue
        nxt = end + timedelta(days=1)  # 만료일을 포함한 기간의 끝
        months = (nxt.year - start.year) * 12 + nxt.month - start.month
        # 시작일과 같은 날까지(1.1.~3년 뒤 1.1.)는 첫날 불산입으로 만 3년이므로 하루를 넘친 것으로 보지 않는다
        anchor = min(start.day, calendar.monthrange(end.year, end.month)[1])
        if end.day == anchor:
            months = (end.year - start.year) * 12 + end.month - start.month
        elif nxt.day > start.day:
            months += 1
        out.append(months)
    return out


def _sentences(text: str) -> List[str]:
    # "2027. 1. 1." 같은 날짜나 "1. 특허번호" 같은 호 번호의 마침표에서는 나누지 않는다
    lines = re.split(r"\n+|(?=[①②③④⑤⑥⑦⑧⑨⑩])", text)
    parts = [p for line in lines for p in re.split(r"(?<=[.。])(?<!\d\.)(?<!^[가-하]\.)\s+", line.strip())]
    return [re.sub(r"\s+", " ", p).strip() for p in parts if p and p.strip()]


_LIST_ITEM = re.compile(r"(?:\d{1,2}[.)]|[가-하][.)]|\(\d{1,2}\)|[-•·○])\s*(?!\d)")


def _with_list_header(sents: List[str]) -> List[str]:
    """'다음 각 호의 경우 해지할 수 있다' 뒤에 줄로 나열한 각 호에 그 앞 문장을 붙여 한 문장으로 만듭니다."""
    out, header = [], ""
    for s in sents:
        if _LIST_ITEM.match(s):
            out.append(f"{header} {s}" if header else s)
            continue
        header = s if re.search(r"다음\s*(?:의\s*)?(?:각\s*)?(?:호|목|사항|사유|경우)|아래", s) else ""
        out.append(s)
    return out


def _is_heading(sentence: str) -> bool:
    """'제5조(불실시 해지)'처럼 내용 없이 제목만 있는 줄."""
    body = re.sub(r"^제\s*\d+\s*조(?:의\s*\d+)?", "", sentence).strip(" ().:：[]【】")
    return len(body) <= 25 and not re.search(r"\d|(?:다|음|함|됨|것|요구권|의무|가능|불가|금지|필요)$|[:：|]|매\s*(?:분기|반기|년|월)", body)


def _pass_or_heading(name: str, comment: str, hits: List[str]) -> Dict[str, Any]:
    """본문 문장이 있으면 PASS와 그 문장을, 조 제목뿐이면 REVIEW를 돌려줍니다."""
    if body := next((s for s in hits if not _is_heading(s)), None):
        return _item(name, "PASS", comment, body)
    return _item(name, "REVIEW", "조항 제목만 확인되고 해당하는 내용을 찾지 못했습니다.", hits[0])


def _clauses(sentence: str) -> List[str]:
    """한 문장을 '…으나', '…하되', '…며', 쉼표에서 나눕니다 (허용 절과 금지 절을 따로 보기 위함)."""
    return [c for c in re.split(r"(?<=으나|지만|으며|하며|하되|되며|이나)\s+|,\s*|;\s*", sentence) if c.strip()]


def _durations_months(sentence: str, suffix: str = "") -> List[int]:
    """'3년', '3년 6개월', '36개월'을 개월 수로 바꿉니다. 4자리 연도·'2026년 1월' 같은 날짜는 제외합니다."""
    out = []
    pat = r"(?<![\d.])(?:(\d{1,2})\s*년(?!\s*\d{1,2}\s*월(?!\s*이내))(?:\s*(\d{1,2})\s*개월)?|(\d{1,3})\s*개월)" + suffix
    for m in re.finditer(pat, sentence):
        y, ym, mo = m.groups()
        out.append(int(y) * 12 + int(ym or 0) if y else int(mo))
    for m in re.finditer(r"(?<![가-힣])([일이삼사오육칠팔구십]{1,3})\s*년(?:간)?(?![가-힣]*도)" + suffix, sentence):
        if n := _ko_number(m.group(1)):
            out.append(n * 12)
    for m in re.finditer(r"(?<![가-힣])([일이삼사오육칠팔구십]{1,3})\s*개월" + suffix, sentence):
        if n := _ko_number(m.group(1)):
            out.append(n)
    return out


def _fmt_months(months: int) -> str:
    y, m = divmod(months, 12)
    return f"{y}년" + (f" {m}개월" if m else "") if y else f"{m}개월"


def _hits(sentences: List[str], pattern: str) -> List[str]:
    return [s for s in sentences if re.search(pattern, s)]


def _item(item: str, status: str, comment: str, evidence: Optional[str] = None) -> Dict[str, Any]:
    out = {"item": item, "status": status, "comment": comment}
    if evidence:
        out["evidence"] = evidence[:160]
    return out


def _parse_krw(expr: str) -> Optional[int]:
    total = 0
    for num, unit in _AMOUNT_PART_RE.findall(expr):
        digits = num.replace(",", "")
        if not digits:
            continue
        total += int(digits) * _UNIT[unit or None]
    return total or None


def _amounts(sentence: str) -> List[int]:
    """금액을 문장에 나온 순서대로 돌려줍니다 (숫자·한글 숫자·₩ 표기)."""
    found = [(m.start(), _parse_krw(m.group(1))) for m in _AMOUNT_RE.finditer(sentence)]
    found += [(m.start(), _ko_number(m.group(1) or m.group(2))) for m in _KO_AMOUNT_RE.finditer(sentence)]
    found += [(m.start(), _parse_krw(m.group(1))) for m in _WON_SIGN_RE.finditer(sentence)]
    return [a for _, a in sorted(found, key=lambda x: x[0]) if a]


def _durations_days(sentence: str) -> List[int]:
    """'30일 이내'처럼 기간으로 쓴 일수만 돌려줍니다 ('3월 31일까지' 같은 날짜는 제외)."""
    days = [int(m.group(1)) for m in _DAYS_RE.finditer(sentence) if not re.search(r"월\s*$", sentence[: m.start()])]
    korean = (m for m in _KO_DAYS_RE.finditer(sentence) if not re.search(r"월\s*$", sentence[: m.start()]))
    return days + [n for m in korean if (n := _ko_number(m.group(1)))]


def _license_type_mismatch(contract_text: str, sents: List[str], is_exclusive: bool) -> Optional[str]:
    """점검에 쓴 실시권 종류와 계약서가 설정하는 실시권이 달라 보이면 그 안내 문장."""
    granted = {
        kind for s in sents if not re.search(_CANNOT + r"|" + _NOT + r"|동의|승인|승낙|제3자|타인|재실시", s)
        for kind in re.findall(r"(전용|통상)\s*실시권?(?:을|를|의)?\s*(?:설정|허락|부여|허여)", s)
    }
    title = re.search(r"(전용|통상)\s*실시(?:권|\s*계약)", contract_text[:200])
    if title and granted and granted != {title.group(1)}:
        return None  # 제목과 본문이 다르면 단정하지 않는다
    found = granted if len(granted) == 1 else {title.group(1)} if title and not granted else set()
    checked, other = ("전용", "통상") if is_exclusive else ("통상", "전용")
    if found != {other}:
        return None
    return (
        f"{checked}실시 계약으로 보고 점검했으나 계약서는 {other}실시권을 정한 것으로 보입니다. "
        f"license_type='{'non_exclusive' if is_exclusive else 'exclusive'}'로 다시 점검하십시오."
    )


def review_licensing_contract(
    contract_text: Annotated[str, Field(min_length=1, max_length=200_000)],
    license_type: LicenseType = "exclusive",
    profile: Optional[ProfileName] = None,
) -> Dict[str, Any]:
    """기술실시계약서 초안에서 필수 조항의 존재와 부정·면제 문구를 1차 점검합니다.

    상태: PASS(조항 확인) · WARNING(조항 없음) · REVIEW(부정·면제·금액 미기재 등 사람 확인 필요) · FAIL(기준 위반 확인).
    문장 단위 키워드 점검이므로 최종 판단은 법무 검토로 하십시오.

    Args:
        contract_text: 계약서 초안 본문
        license_type: "exclusive"(전용실시) 또는 "non_exclusive"(통상실시)
        profile: "national"(국유특허, 최소실시료 점검 포함), "public_research", "private_company". 비우면 기본 프로파일
    """
    require_choice(license_type, ("non_exclusive", "exclusive"), "license_type")
    is_exclusive = license_type == "exclusive"
    pm = policy_for(profile)
    art = pm.articles
    practice = pm.section("contract_practice")
    sents = _sentences(contract_text)
    checklist: List[Dict[str, Any]] = []
    licensor = r"^(?:제\s*\d+\s*조\s*(?:\([^)]*\))?\s*)?[①-⑩]?\s*[\"“'‘]?갑[\"”'’]?\s*(?:은|이)"

    if is_exclusive and pm.is_national:
        excl = pm.section("exclusive_licensing")
        min_royalty, deadline = excl["minimum_royalty_amount"], excl["payment_deadline_days"]
        name = f"전용실시 최소실시료 {min_royalty:,}원 이상·{deadline}일 이내 납부 ({art['exclusive_minimum_royalty']})"
        min_pattern = r"최소\s*실시료|선급\s*(?:기술료|실시료)|계약금"
        hits = _hits(sents, min_pattern)
        if not hits:
            checklist.append(_item(name, "WARNING", "최소실시료 조항이 없습니다."))
        elif bad := next((s for s in hits if re.search(r"면제|감면|(?:납부|부과|징수|받)지\s*" + _NOT, s)), None):
            checklist.append(_item(name, "REVIEW", "최소실시료를 면제·감면하는 문구가 있습니다.", bad))
        else:
            # 최소실시료 문장에 처음 나오는 금액·기간을 그 조항의 값으로 본다 (연체료 등 다른 금액과 섞지 않음)
            # "총 실시료 1,200만원 중 최소실시료 200만원"처럼 앞에 다른 금액이 있으면 최소실시료 뒤의 금액을 먼저 본다
            tails = [s[re.search(min_pattern, s).start():] for s in hits]  # type: ignore[union-attr]
            amounts = next((a for s in [*tails, *hits] if (a := _amounts(s))), [])
            days = next((d for s in [*tails, *hits] if (d := _durations_days(s))), [])
            # 일수 없이 '2개월 이내'로만 적은 납부 기한: 두 달은 59~62일이라 60일을 넘을 수 있다
            pay_months = [] if days else next((m for s in hits if (m := _durations_months(s, r"\s*(?:이내|안에|내에)"))), [])
            months_unclear = bool(pay_months) and 31 * pay_months[0] > deadline
            problems = []
            if pay_months and 28 * pay_months[0] > deadline:
                problems.append(f"납부 기한 {_fmt_months(pay_months[0])}이 기준 {deadline}일보다 깁니다.")
            if amounts and amounts[0] < min_royalty:
                problems.append(f"기재 금액 {amounts[0]:,}원이 기준 {min_royalty:,}원보다 적습니다.")
            if days and days[0] > deadline:
                problems.append(f"납부 기한 {days[0]}일이 기준 {deadline}일보다 깁니다.")
            if problems:
                checklist.append(_item(name, "FAIL", " ".join(problems), hits[0]))
            elif amounts and months_unclear:
                checklist.append(_item(
                    name, "REVIEW",
                    f"납부 기한 {_fmt_months(pay_months[0])}은 달에 따라 {deadline}일을 넘을 수 있습니다. '{deadline}일 이내'로 고치십시오.", hits[0],
                ))
            elif not amounts or not (days or pay_months):
                checklist.append(_item(name, "REVIEW", "금액 또는 납부 기한을 숫자로 찾지 못했습니다.", hits[0]))
            else:
                checklist.append(_item(name, "PASS", "금액·기한이 기준을 충족합니다.", hits[0]))

    name = f"불실시 해지특약 ({practice['due_diligence_years']}년 내 미착수 시 해지)"
    hits = _hits(_with_list_header(sents), r"불실시|(?:착수|개시)하지|실시를\s*중단|실시하지\s*(?:아니|않)|사업화하지\s*(?:아니|않)")
    hits = [s for s in hits if re.search(r"해지|해제", s)]
    if not hits:
        checklist.append(_item(name, "WARNING", "불실시를 이유로 한 해지 조항이 없습니다."))
    elif bad := next((s for s in hits if re.search(
        r"해[지제]할\s*" + _CANNOT + r"|해[지제]하지\s*" + _NOT
        + r"|해[지제](?:는|를|권은?)?\s*(?:할\s*" + _CANNOT + r"|인정되지|인정하지|허용되지|행사할\s*" + _CANNOT + r"|하지\s*" + _NOT + ")",
        s,
    )), None):
        checklist.append(_item(name, "REVIEW", "불실시해도 해지할 수 없다는 취지의 문구가 있습니다.", bad))
    elif (periods := [
        m for s in hits for m in [*_durations_months(s, r"\s*(?:이내|안에|내에)"),
                                  *_durations_months(s, r"\s*(?:이상|간|동안|(?:이|을)?\s*(?:경과|지나|넘)(?![가-힣]*\s*전)[가-힣]*)(?=[^\d]{0,20}(?:실시하지|착수하지|개시하지|중단|불실시))")]
    ]) and max(periods) > practice["due_diligence_years"] * 12:
        checklist.append(_item(
            name, "REVIEW",
            f"착수·불실시 기간 {_fmt_months(max(periods))}이 기준 {practice['due_diligence_years']}년보다 깁니다.", hits[0],
        ))
    else:
        checklist.append(_pass_or_heading(name, "불실시 해지 조항이 있습니다.", hits))

    name = "매출 보고 및 장부 열람권"
    hits = _hits(sents, r"매출|장부|회계|실사|열람|(?:판매|실시|생산|제조|사업화)\s*(?:현황|수량|보고)|실적")
    # 갑이 을에게 주는 자료나 세금계산서 제출은 을의 매출 보고가 아니다
    hits = [s for s in hits if not (
        re.search(licensor, s) and re.search(r"을[\"”'’]?\s*에게.*(?:제출|보고|통보|제공)(?:한다|하여야|해야|할)", s)
        and not re.search(r"열람|요구|요청|(?<![가-힣])을[\"”'’]?\s*(?:은|이|의)(?![가-힣])", s)
    )]
    if not hits:
        checklist.append(_item(name, "WARNING", "매출 보고·장부 열람 조항이 없습니다. 사후 감사 지적 대상이 될 수 있습니다."))
    elif bad := next((s for s in hits if re.search(
        r"의무(?:는|가|를)?\s*(?:지지|부담하지|갖지)?\s*(?:없|아니|않)|의무(?:는|를)?\s*면제|필요(?:가|는)?\s*없|필요하지\s*" + _NOT
        + r"|(?:열람|요구|청구)할\s*" + _CANNOT + r"|(?:제출|보고|공개)하지\s*" + _NOT,
        s,
    )), None):
        checklist.append(_item(name, "REVIEW", "보고·열람 의무를 배제하는 문구가 있습니다.", bad))
    elif not (duties := [s for s in hits if re.search(r"보고|제출|통보|열람|실사", re.sub(r"(?:세금)?계산서(?:를)?\s*(?:작성하여\s*)?제출", "", s))]):
        checklist.append(_item(name, "REVIEW", "관련 단어는 있으나 보고·열람 의무 문장을 찾지 못했습니다.", hits[0]))
    else:
        checklist.append(_pass_or_heading(name, "매출 보고 또는 장부 열람 조항이 있습니다.", duties))

    name = "재실시권(Sub-license)·양도 제한"
    # "특허를 생산·사용·양도할 수 있다"의 양도는 제품을 넘기는 실시행위(특허법 제2조 제3호)이지 실시권 양도가 아니다
    # 전용실시권자의 "통상실시권을 허락할 수 없다"·"실시권을 이전할 수 없다"도 같은 제한이다 (갑이 스스로 지는 의무는 뺌)
    limits_license = r"실시권(?:을|의|에)?\s*(?:제3자에게\s*|타인에게\s*)?(?:이전|허락(?!\s*받)|설정(?!\s*등록)|처분)"
    hits = [
        s for s in _hits(sents, limits_license)
        if re.search(_CANNOT + r"|못|금지|승인|동의|승낙", s) and not re.search(licensor + r"|을[\"”'’]?\s*에게", s)
    ]
    hits += [
        s for s in _hits(sents, r"재실시|제3자에게\s*(?:실시|양도)|양도")
        if re.search(r"재실시|제3자에게\s*(?:실시|양도)|양도", s if re.search(_CANNOT + r"|못|금지|승인|동의|승낙", s) else re.sub(_PRACTICE_ACTS, "", s))
    ]
    if not hits:
        checklist.append(_item(name, "WARNING", "재실시권·양도 제한 조항이 없습니다."))
    elif bad := next((
        s for s in hits for c in _clauses(s)
        if re.search(r"자유롭게", c)
        or re.search(r"(?:승인|동의|승낙|허락)(?:은|는|이|가)?\s*(?:필요(?:하지\s*(?:아니|않)|\s*없))", c)
        or (
            re.search(r"(?:승인|동의|승낙|허락)\s*(?:없이|(?:을|를)?\s*(?:받지|얻지)\s*(?:아니하고|않고))", c)
            and re.search(r"수\s*있", c)
            and not re.search(_CANNOT, c)
        )
    ), None):
        checklist.append(_item(name, "REVIEW", "승인 없이 재실시·양도를 허용하는 문구가 있습니다.", bad))
    elif not (limits := [
        s for s in hits
        # '재실시를 허락할 수 있다'의 허락은 을이 하는 것이지 갑의 허락 조건이 아니다
        if re.search(r"승인|동의|승낙|허락|할\s*수\s*없|하지\s*못|금지|제한", re.sub(r"(?:재실시|실시)(?:권)?(?:을|를)?\s*허락(?:할\s*수\s*있|하(?!지\s*(?:아니|않|못)|여서는)|해(?!서는))", "", s))
    ]):
        checklist.append(_item(
            name, "REVIEW",
            "재실시·양도 조항은 있으나 특허권자(갑)의 승인·동의를 조건으로 하는 제한 문구를 찾지 못했습니다 "
            "(실시권의 이전·재실시는 특허권자 동의가 필요함, 특허법 제100조 제3항·제4항, 제102조 제5항).",
            hits[0],
        ))
    else:
        checklist.append(_item(name, "PASS", "재실시권·양도 제한 조항이 있습니다.", limits[0]))

    name = "계약 기간·실시 범위 명시"
    has_term = _hits(sents, r"(?:계약|실시|유효)\s*기간|(?<![가-힣])(?<![가-힣]\s)기간\s*[:：]")
    has_scope = _hits(sents, r"실시(?:권)?(?:의)?\s*(?:지역|범위|분야)|지역|분야|전국") or [
        s for s in _hits(sents, r"대한민국\s*(?:내|영역|영토|전역|전체)|국내(?:에서|에\s*한|로\s*한)") if re.search(r"실시|생산|제조|판매|사용", s)
    ]
    if has_term and has_scope:
        checklist.append(_item(name, "PASS", "기간과 범위 조항이 있습니다.", has_term[0]))
    else:
        missing = [n for n, v in (("계약 기간", has_term), ("실시 범위(지역·분야)", has_scope)) if not v]
        checklist.append(_item(name, "WARNING", f"{', '.join(missing)} 조항을 찾지 못했습니다."))

    if pm.is_national:
        max_years = pm.section("disposal_procedure")["max_contract_years"]
        name = f"계약기간 {max_years}년 이내 ({art['contract_term']})"
        # "2026년 1월 1일" 같은 날짜의 연도는 기간이 아니다. "3년 6개월", "36개월"은 개월로 합산
        # 같은 문장에 적힌 특허권 존속기간은 계약기간이 아니므로 뺀다
        terms = [re.sub(r"존속\s*기간(?:은|이|\s|\()*(?:" + _DATE_RANGE_RE.pattern + r"|\d{1,2}\s*년)", "존속기간", s) for s in has_term]
        # 같은 문장에 이어 적은 보증·보존·비밀유지 기간은 계약기간이 아니다
        side = r"보존|보관|보증|비밀|유예|(?:종료|만료|해지)\s*(?:일\s*)?(?:이?후|부터)(?!.*(?:연장|갱신))"
        terms = [", ".join(c for y in _clauses(t) for c in re.split(r"(?<=하고)\s+", y) if not re.search(side, c)) for t in terms]
        # '만료 3개월 전까지 신청'의 3개월은 통지 기한이다
        terms = [re.sub(r"\d{1,3}\s*(?:개월|년|월)\s*(?:이)?전", "", t) for t in terms]
        if not any(_durations_months(t) or _period_months(t) for t in terms):
            terms = [re.sub(r"\d{1,3}\s*(?:개월|년|월)\s*(?:이)?전", "", s) for s in has_term]  # 계약기간을 존속기간으로 정한 경우
        by_sentence = [([*_durations_months(t), *_period_months(t)], s) for t, s in zip(terms, has_term)]
        months = [m for found, _ in by_sentence for m in found]
        term_evidence = max((x for x in by_sentence if x[0]), key=lambda x: max(x[0]))[1] if months else None
        if not months:
            checklist.append(_item(name, "REVIEW", "계약기간을 연·개월 단위 숫자로 찾지 못했습니다.", has_term[0] if has_term else None))
        elif max(months) > max_years * 12:
            checklist.append(_item(
                name, "REVIEW",
                f"계약기간 {_fmt_months(max(months))}은 {max_years}년을 넘습니다. 준비기간 1년 이상 또는 존속기간 4년 내 만료 사유가 있을 때만 연장할 수 있습니다.",
                term_evidence,
            ))
        elif renewal := next((s for s in sents if re.search(r"자동(?:으로|적으로)?\s*(?:연장|갱신)(?!(?:은|이|을)?\s*(?:없|되지|하지|할\s*수\s*없|인정하지|허용하지|인정되지|허용되지))", s) and not re.search(r"(?:연장|갱신)(?:되|하)지\s*" + _NOT, s)), None):
            checklist.append(_item(
                name, "REVIEW",
                f"계약기간은 {_fmt_months(max(months))}이지만 자동 연장·갱신 문구가 있어 합계가 {max_years}년을 넘을 수 있습니다. 자동 연장을 빼거나 총 {max_years}년 이내로 제한하십시오.",
                renewal,
            ))
        else:
            checklist.append(_item(name, "PASS", f"계약기간 {_fmt_months(max(months))}.", term_evidence))

        name = f"계약서 필수 기재 — 권리 표시·금액·지급방법 ({art['contract_items']} 제2항)"
        gaps = [label for label, pattern in (
            ("처분하려는 권리의 표시(특허번호)", r"(?<!\d)(?:10|20|30)\s*-\s*(?:\d{4}\s*-\s*)?\d{7}|(?:특허|등록|출원)\s*(?:번호)?\s*제?\s*\d{6,}"),
            ("처분금액(실시료)", r"실시료|기술료|처분\s*금액|대금|무상"),
            ("지급방법·납부 시기", r"(?:납부|지급|납입|입금)\s*(?:하|한|할|기한|방법|시기|일|[)|]|$)|무상"),
        ) if not _hits(sents, pattern)]
        if gaps:
            checklist.append(_item(name, "WARNING", f"{', '.join(gaps)}을(를) 찾지 못했습니다. 별지에 적었다면 별지를 확인하십시오."))
        else:
            checklist.append(_item(name, "PASS", "권리 표시와 금액·지급방법이 있습니다."))

    if is_exclusive:
        name = f"전용실시권 등록 ({art['exclusive_license_registration']})"
        # 실시권(또는 특허원부)과 등록이 같은 문장에 있어야 실시권 등록 조항으로 본다 ("등록 비용(연차료)"는 아님)
        hits = [s for s in _hits(sents, r"등록") if re.search(r"실시권|원부", s)]
        if not hits:
            checklist.append(_item(name, "WARNING", "전용실시권 등록 및 비용 부담 조항이 없습니다 (등록해야 효력 발생)."))
        elif bad := next((s for s in hits if re.search(r"등록(?:을|은|는)?\s*(?:하지\s*" + _NOT + r"|할\s*" + _CANNOT + r"|요하지\s*" + _NOT + r")|등록하지\s*" + _NOT + r"|등록할\s*의무(?:는|가)?\s*없", s)), None):
            checklist.append(_item(name, "REVIEW", "전용실시권을 등록하지 않는다는 취지의 문구가 있습니다 (등록해야 효력 발생).", bad))
        else:
            checklist.append(_item(name, "PASS", "등록 관련 조항이 있습니다.", hits[0]))

    statuses = {c["status"] for c in checklist}
    if "FAIL" in statuses:
        summary = "수정 필요 (기준 위반 항목 있음)"
    elif "WARNING" in statuses:
        summary = "보완 권고 (누락 조항 있음)"
    elif "REVIEW" in statuses:
        summary = "확인 필요 (부정·면제·미기재 문구 있음)"
    else:
        summary = "자동 점검 항목 이상 없음 (최종 법무 검토 필요)"

    order = {"FAIL": 0, "WARNING": 1, "REVIEW": 2}
    problems = sorted((c for c in checklist if c["status"] in order), key=lambda c: order[c["status"]])
    action = {"FAIL": "수정", "WARNING": "조항 추가", "REVIEW": "문구 확인"}
    if problems:
        conclusion = f"{len(checklist)}개 항목 중 {len(problems)}개를 손봐야 합니다: " + "; ".join(
            f"{re.sub(r' *[(].*', '', c['item'])}({action[c['status']]})" for c in problems
        ) + "."
    else:
        conclusion = f"자동 점검 {len(checklist)}개 항목에서 문제를 찾지 못했습니다. 최종 판단은 법무 검토로 하십시오."
    return lead({
        "license_type": license_type,
        "compliance_summary": summary,
        "priority_actions": [f"[{action[c['status']]}] {c['item']} — {c['comment']}" for c in problems],
        "checklist": checklist,
        "limitations": "문장 단위 키워드 점검입니다. 조항 간 관계·예외 조항·별지 내용은 판단하지 못합니다.",
        "legal_audit_basis": pm.audit_block("계약서"),
    }, conclusion, [_license_type_mismatch(contract_text, sents, is_exclusive)])
