"""특허 기간·기한·존속기간·연차료 계산기 (결정론적, 외부 API 불필요)

기간 계산은 특허법 제14조를 따릅니다.
1. 첫날은 넣지 않는다 (기산일 = 기준일 다음 날)
2. 월·연 단위는 역(曆)으로 계산: 기산일이 월 초가 아니면 마지막 달의 기산일 해당일 전날, 해당일이 없으면 그 달 말일
3. 마지막 날이 공휴일(토요일·일요일·노동절 포함)이면 다음 날로 만료 — 절차 기한에만 적용 (존속기간 만료일에는 적용 안 함)
   (특허법 제14조 제4호는 2025.11.11. 개정으로 '근로자의 날'을 '노동절'로 바꿈)
"""

import calendar
import re
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional

import holidays
import yaml
from pydantic import BaseModel, ConfigDict, Field

from patent_law_mcp.answer import day_text, days_left_text, lead

from patent_law_mcp.dates import KDate
from patent_law_mcp.config import today_kst
from patent_law_mcp.policies.policy_manager import policy_manager

RULES_FILE = Path(__file__).parent.parent / "policies" / "patent_deadlines.yaml"

Preset = Literal["convention_priority", "domestic_priority", "pct_national_phase", "examination_request", "grace_period"]
RightType = Literal["patent", "utility_model"]
Ownership = Literal["state", "joint_with_state", "other"]
FeeCategory = Literal["none", "sme", "individual_inventor", "public_research", "local_government", "mid_size"]


def _rules() -> Dict[str, Any]:
    return yaml.safe_load(RULES_FILE.read_text(encoding="utf-8"))


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def period_end(base: date, months: int = 0, days: int = 0) -> date:
    """기준일(첫날 불산입)부터 months개월 또는 days일 되는 날 (공휴일 미반영)."""
    if bool(months) == bool(days):
        raise ValueError("개월 수와 일수 중 하나만 지정하십시오.")
    if days:
        return base + timedelta(days=days)
    start = base + timedelta(days=1)
    if start.day == 1:  # 월 초부터 기산하면 마지막 달의 말일
        last = _add_months(start, months - 1)
        return date(last.year, last.month, calendar.monthrange(last.year, last.month)[1])
    y, m = divmod(start.month - 1 + months, 12)
    year, month = start.year + y, m + 1
    if start.day > calendar.monthrange(year, month)[1]:  # 해당일이 없으면 그 달 말일
        return date(year, month, calendar.monthrange(year, month)[1])
    return date(year, month, start.day) - timedelta(days=1)


@lru_cache(maxsize=64)
def _kr_holidays(year: int) -> Dict[date, str]:
    days = dict(holidays.country_holidays("KR", years=year, language="ko"))
    days.setdefault(date(year, 5, 1), "노동절 (5월 1일)")
    return days


def holiday_name(d: date, extra: frozenset = frozenset()) -> Optional[str]:
    if d in extra:
        return "추가 지정 휴일"
    if d.weekday() == 5:
        return "토요일"
    if d.weekday() == 6:
        return "일요일"
    return _kr_holidays(d.year).get(d)


def adjust_for_holidays(d: date, extra: frozenset = frozenset()) -> Dict[str, Any]:
    skipped = []
    while (name := holiday_name(d, extra)) is not None:
        skipped.append({"date": d.isoformat(), "reason": name})
        d += timedelta(days=1)
    return {"date": d, "skipped": skipped}


def calculate_patent_deadline(
    base_date: KDate,
    preset: Optional[Preset] = None,
    months: Annotated[Optional[int], Field(ge=1, le=600)] = None,
    days: Annotated[Optional[int], Field(ge=1, le=3650)] = None,
    extra_holidays: Optional[List[KDate]] = None,
) -> Dict[str, Any]:
    """특허 절차 기한을 특허법 제14조 방식(첫날 불산입, 역 계산, 공휴일·토요일·노동절이면 다음 날)으로 계산합니다.

    Args:
        base_date: 기준일 (출원일·우선일·공개일·통지서 송달일 등, YYYY-MM-DD)
        preset: 법정 기한 종류 ("convention_priority" 조약우선권 12개월, "domestic_priority" 국내우선권 12개월,
            "pct_national_phase" PCT 국내단계 31개월, "examination_request" 심사청구 3년, "grace_period" 공지예외 12개월)
        months: 직접 지정할 개월 수 (preset 대신)
        days: 직접 지정할 일수 (preset 대신, 예: 지정기간 30일)
        extra_holidays: 라이브러리에 없는 임시공휴일 등 추가 휴일
    """
    rules = _rules()
    info: Dict[str, Any] = {}
    if preset:
        if months or days:
            raise ValueError("preset과 months/days를 함께 지정할 수 없습니다.")
        p = rules["presets"][preset]
        months = p.get("months") or p.get("years", 0) * 12
        info = {"label": p["label"], "base": p["base"], "article": p["article"]}
    elif not (months or days):
        raise ValueError("preset, months, days 중 하나를 지정하십시오.")

    nominal = period_end(base_date, months=months or 0, days=days or 0)
    adjusted = adjust_for_holidays(nominal, frozenset(extra_holidays or []))
    end = adjusted["date"]
    conclusion = f"{info.get('label', '기한')}: {day_text(end)}까지입니다 (오늘 기준 {days_left_text(end, today_kst())})."
    if adjusted["skipped"]:
        conclusion += f" 원래 말일 {nominal.isoformat()}이 {adjusted['skipped'][0]['reason']}이라 미뤄진 날짜입니다."
    return lead({
        **info,
        "base_date": base_date.isoformat(),
        "period": f"{months}개월" if months else f"{days}일",
        "nominal_end": nominal.isoformat(),
        "deadline": adjusted["date"].isoformat(),
        "shifted_for_holidays": adjusted["skipped"],
        "method": rules["metadata"]["basis"] + " — 첫날 불산입(기간이 오전 0시부터 시작하면 산입), 마지막 날이 공휴일(토요일·노동절 포함)이면 다음 날",
        "unverified_items": [n for n in rules["verification_notes"] if "심사청구" in n] if preset == "examination_request" else [],
    }, conclusion)


def _term_end(application_date: date, right_type: str, extension_days: int) -> date:
    t = _rules()["term"]
    years = t["patent_years"] if right_type == "patent" else t["utility_model_years"]
    return period_end(application_date, months=years * 12) + timedelta(days=extension_days)


def calculate_patent_term(
    application_date: KDate,
    right_type: RightType = "patent",
    extension_days: Annotated[int, Field(ge=0, le=3650)] = 0,
    as_of: Optional[KDate] = None,
) -> Dict[str, Any]:
    """존속기간 만료일을 계산합니다 (특허: 출원일 후 20년이 되는 날, 실용신안: 10년).

    Args:
        application_date: 출원일 (PCT 국제출원은 국제출원일, 분할·변경출원은 원출원일)
        right_type: "patent" 또는 "utility_model"
        extension_days: 존속기간 연장 일수 (허가 등에 따른 연장·등록지연 연장이 등록된 경우)
        as_of: 기준일 (비우면 오늘)
    """
    t = _rules()["term"]
    today = as_of or today_kst()
    end = _term_end(application_date, right_type, extension_days)
    remaining = (end - today).days
    return lead({
        "application_date": application_date.isoformat(),
        "right_type": "특허" if right_type == "patent" else "실용신안",
        "expiry_date": end.isoformat(),
        "extension_days": extension_days,
        "status_as_of": today.isoformat(),
        "is_expired_by_term": remaining < 0,
        "remaining_days": max(remaining, 0),
        "basis": (t["patent_article"] if right_type == "patent" else t["utility_model_article"])
        + (f", {t['extension_article']}" if extension_days else ""),
        "note": "존속기간 만료일은 공휴일이어도 미루지 않습니다. 연차료 미납 등으로 먼저 소멸할 수 있습니다.",
    }, (
        f"존속기간은 {day_text(end)}에 만료됐습니다." if remaining < 0
        else f"존속기간 만료일은 {day_text(end)}입니다 ({days_left_text(end, today)}). 연차료를 내지 않으면 그 전에 소멸할 수 있습니다."
    ))


def _anniversary(reg: date, years: int) -> date:
    return _add_months(reg, years * 12)


def _restoration_forecast(
    a: Dict[str, Any], late_end: date, supplementation_end: Optional[date],
    supplementation_unknown: bool, extra: frozenset,
) -> Dict[str, Any]:
    """Choose the applicable law by period expiry, not query or filing date."""
    base = max(late_end, supplementation_end) if supplementation_end else late_end
    if supplementation_unknown:
        return {
            "restoration_regime": "undetermined",
            "restoration_base_date": None,
            "restoration_nominal_end": None,
            "restoration_until": None,
            "restoration_holiday_shifts": [],
        }
    amended = base >= date.fromisoformat(a["amended_restoration"]["effective_date"])
    months = a["amended_restoration"]["months"] if amended else a["restoration_months"]
    nominal = period_end(base, months=months)
    adjusted = adjust_for_holidays(nominal, extra)
    return {
        "restoration_regime": "amended" if amended else "legacy",
        "restoration_base_date": base.isoformat(),
        "restoration_nominal_end": nominal.isoformat(),
        "restoration_until": adjusted["date"].isoformat(),
        "restoration_holiday_shifts": adjusted["skipped"],
    }


def _annuity_fee(fees: Dict[str, Any], right_type: str, year: int, due: date, claims_count: int, category: str) -> Dict[str, Any]:
    """별표 1·2의 그 연차 1년분 금액. 근거를 확정할 수 없으면 금액 대신 이유를 돌려준다."""
    if right_type == "patent" and due < date.fromisoformat(fees["patent_effective_date"]):
        return {"fee_krw": None, "fee_note": f"{fees['patent_effective_date']} 전에 납부했어야 할 특허료는 종전 금액이 적용되어 계산하지 않았습니다."}
    band = next((b for b in fees[right_type] if b[0] <= year <= b[1]), None)
    if band is None:
        return {"fee_krw": None, "fee_note": f"{year}년차는 별표 금액표에 없습니다."}
    full = band[2] + band[3] * claims_count
    rule = fees["discounts"].get(category)
    percent = rule["percent"] if rule and year <= rule.get("last_year", year) else 0
    return {
        "fee_krw": full * (100 - percent) // 100,
        "fee_formula": f"{band[2]:,}원 + 청구항 {claims_count}개 × {band[3]:,}원" + (f" = {full:,}원, {percent}% 감경" if percent else ""),
    }


def _late_fee(fees: Dict[str, Any], fee: int, due: date, today: date) -> Dict[str, Any]:
    """추가납부기간 중 오늘 낼 금액 (경과 개월별 3~18% 가산)."""
    rates = fees["late_rate_percent_by_month"]
    month = next((i for i in range(1, len(rates)) if today <= period_end(due, months=i)), len(rates))
    rate = rates[month - 1]
    return {"late_surcharge_percent": rate, "payable_now_krw": fee * (100 + rate) // 100}


def calculate_annuity_schedule(
    registration_date: KDate,
    application_date: KDate,
    paid_through_year: Annotated[Optional[int], Field(ge=3, le=30)] = None,
    right_type: RightType = "patent",
    extension_days: Annotated[int, Field(ge=0, le=3650)] = 0,
    as_of: Optional[KDate] = None,
    upcoming: Annotated[int, Field(ge=1, le=20)] = 5,
    additional_payment_expiry: Optional[KDate] = None,
    supplementation_expiry: Optional[KDate] = None,
    supplementation_required: bool = False,
    extra_holidays: Optional[List[KDate]] = None,
    claims_count: Annotated[Optional[int], Field(ge=1, le=1000)] = None,
    ownership: Optional[Ownership] = None,
    fee_category: FeeCategory = "none",
) -> Dict[str, Any]:
    """설정등록일 기준 연차료(4년차 이후) 납부기한, 추가납부기간, 회복 신청 가능기간과 현재 상태를 계산합니다.

    Args:
        registration_date: 설정등록일 (등록원부 기준. 등록공고일과 다를 수 있음)
        application_date: 출원일 (존속기간 만료 판정용)
        paid_through_year: 납부를 마친 마지막 연차 (설정등록 때 낸 3년분만 냈으면 3). 모르면 비움 — 4년차 기한이 지났어도
            미납으로 단정하지 않고 지금까지 도래한 연차를 모두 냈다고 볼 때의 다음 기한을 알려 줍니다
        right_type: "patent" 또는 "utility_model"
        extension_days: 존속기간 연장 일수
        as_of: 기준일 (비우면 오늘)
        upcoming: 표시할 향후 납부 연차 수
        additional_payment_expiry: 첫 미납 연차에 대해 통지서 등으로 확인한 실제 추가납부기간 만료일
        supplementation_expiry: 첫 미납 연차에 대해 통지서 등으로 확인한 실제 보전기간 만료일
        supplementation_required: 보전명령이 있거나 배제할 수 없는데 만료일을 모르면 true (회복 기한 판단 보류)
        extra_holidays: 계산 기한에만 적용할 추가 지정 휴일 (공식 만료일 입력은 그대로 사용)
        claims_count: 청구항 수 — 주면 연차별 특허료와 추가납부 가산액을 계산
        ownership: 현재 권리자. "state"(국가 단독 소유 — 특허료 면제), "joint_with_state"(국가와 민간·기관 공유), "other"(국가 아님). 모르면 비움
        fee_category: 감경 대상 (금액 계산용). "sme"(중소기업 50%), "individual_inventor"(발명자 본인 50%), "public_research"(공공연구기관·전담조직 50%),
            "local_government"(지방자치단체 50%), "mid_size"(중견기업, 9년차까지 30%)
    """
    if registration_date < application_date:
        raise ValueError("설정등록일이 출원일보다 빠를 수 없습니다.")
    a = _rules()["annuity"]
    today = as_of or today_kst()
    expiry = _term_end(application_date, right_type, extension_days)
    extra = frozenset(extra_holidays or [])
    reform = a["amended_restoration"]
    fees = a["fees"]

    if ownership == "state":
        exemption = f"국가에 속하는 특허권은 특허료가 면제됩니다 ({a['state_exemption_article']}{', 실용신안법 제20조' if right_type == 'utility_model' else ''})."
        expired = today > expiry
        return lead({
            "ownership": "국가 단독 소유",
            "registration_date": registration_date.isoformat(),
            "expiry_date": expiry.isoformat(),
            "paid_through_year": paid_through_year,
            "status_as_of": today.isoformat(),
            "status": f"존속기간 만료 — 계산상 만료일 {expiry.isoformat()}. 실제 권리 이력은 등록원부로 확인하십시오." if expired
            else "특허료 면제 — 국가 단독 소유",
            "schedule": [],
            "basis": a["state_exemption_article"],
            "note": "국가 외의 자와 공유하거나 매각·이전한 권리에는 이 면제를 그대로 적용할 수 없습니다. 등록원부의 현재 권리자를 확인하고, "
                    "이전했다면 이전 후 납부기한이 오는 연차부터 ownership='other'로 다시 계산하십시오.",
        }, f"존속기간이 {day_text(expiry)}에 만료됐습니다." if expired
        else f"{exemption} 연차료 납부기한 관리 대상이 아니며 미납으로 소멸하지 않습니다. 존속기간 만료일은 {day_text(expiry)}입니다.")

    history_unknown = False
    open_late: Optional[str] = None
    if paid_through_year is None:
        paid_through_year = 3  # 설정등록 때 3년분을 내므로 4년차 기한이 오기 전이면 확정값이다
        while (due := _anniversary(registration_date, paid_through_year)) <= expiry and adjust_for_holidays(due, extra)["date"] < today:
            paid_through_year += 1
            late = adjust_for_holidays(period_end(due, months=a["late_payment_months"]), extra)["date"]
            if today <= late and today <= expiry:
                open_late = f"{paid_through_year}년차분을 아직 내지 않았다면 {day_text(late)}까지 가산금과 함께 낼 수 있습니다."
        history_unknown = paid_through_year > 3
        if history_unknown and (additional_payment_expiry or supplementation_expiry or supplementation_required):
            # 이 입력은 '첫 미납 연차'에 관한 값이다. 도래한 연차가 4년차 하나뿐이면 그 연차로 확정할 수 있다
            if paid_through_year > 4:
                raise ValueError("추가납부·보전기간을 반영하려면 납부를 마친 마지막 연차(paid_through_year)를 함께 입력하십시오.")
            paid_through_year, history_unknown = 3, False

    schedule = []
    year = paid_through_year + 1
    while len(schedule) < upcoming:
        due = _anniversary(registration_date, year - 1)
        if due > expiry:
            break
        first = not schedule
        due_adjusted = adjust_for_holidays(due, extra)["date"]
        official_late = additional_payment_expiry if first else None
        supplementation_end = supplementation_expiry if first else None
        if official_late is not None and official_late <= due_adjusted:
            raise ValueError("확인한 추가납부기간 만료일은 납부기한보다 늦어야 합니다.")
        if supplementation_end is not None and supplementation_end < due:
            raise ValueError("확인한 보전기간 만료일은 해당 연차의 명목 납부기한보다 빠를 수 없습니다.")
        late_end = official_late or adjust_for_holidays(
            period_end(due, months=a["late_payment_months"]), extra
        )["date"]
        schedule.append({
            "year": year,
            "due_date": due.isoformat(),
            "due_date_if_holiday_shifted": due_adjusted.isoformat(),
            "late_payment_until": late_end.isoformat(),
            "late_payment_expiry_source": "confirmed_input" if official_late is not None else "projection",
            "supplementation_until": supplementation_end.isoformat() if supplementation_end else None,
            **_restoration_forecast(
                a, late_end, supplementation_end, first and supplementation_required and supplementation_end is None, extra
            ),
            **(_annuity_fee(fees, right_type, year, due_adjusted, claims_count, fee_category) if claims_count else {}),
        })
        year += 1

    # 존속기간이 끝났어도 만료 전에 미납한 연차의 추가납부·회복 기간이 남아 있으면 그 기한을 보여 준다
    # (회복되면 만료일까지의 권리가 되살아나 그 기간의 침해 손해배상 등에 영향)
    window_open = False
    if schedule and today > expiry:
        first = schedule[0]
        if first["restoration_regime"] == "undetermined":
            window_open = True
        else:
            # 정당한 사유 경로(사유 소멸일 기준)는 사실관계가 필요하므로 여기서는 확정 기한만 본다
            ends = [first["late_payment_until"], first["supplementation_until"], first["restoration_until"]]
            window_open = today <= max(date.fromisoformat(e) for e in ends if e)
    if today > expiry and not window_open:
        schedule = []
        status = f"존속기간 만료 — 계산상 만료일 {expiry.isoformat()}. 실제 권리 이력은 등록원부로 확인하십시오."
    elif not schedule:
        status = "더 낼 연차료 없음 (존속기간 만료까지 납부 완료)"
    else:
        nxt = schedule[0]
        if today <= date.fromisoformat(nxt["due_date_if_holiday_shifted"]):
            status = f"정상 — 다음 납부: {nxt['year']}년차분, 기한 {nxt['due_date_if_holiday_shifted']}"
        elif today <= date.fromisoformat(nxt["late_payment_until"]):
            status = f"추가납부기간 — {nxt['year']}년차분을 {nxt['late_payment_until']}까지 가산금과 함께 납부해야 함 ({a['late_article']})"
        elif nxt["restoration_regime"] == "undetermined":
            status = "회복 기한 판단 보류 — 실제 보전기간 만료일을 통지서에서 확인하십시오."
        elif nxt["supplementation_until"] and today <= date.fromisoformat(nxt["supplementation_until"]):
            status = f"보전기간 — 확인한 보전기간 만료일: {nxt['supplementation_until']}"
        elif today <= date.fromisoformat(nxt["restoration_until"]):
            if nxt["restoration_regime"] == "amended":
                status = (
                    f"추가납부기간 경과 — {nxt['restoration_until']}까지 회복 신청 검토 "
                    f"({a['restoration_article']} 제1항, 고의 미납·미보전 제외). "
                    "총리령상 금액 및 신청 절차는 최신 원문을 확인하십시오."
                )
            else:
                status = (
                    f"추가납부기간 경과 — {nxt['restoration_until']}까지 특허료의 2배를 내고 회복 신청 가능 "
                    f"({a['restoration_article']} 구법 제3항)"
                )
        elif nxt["restoration_regime"] == "legacy" and today <= adjust_for_holidays(
            period_end(date.fromisoformat(nxt["restoration_base_date"]), months=12), extra
        )["date"]:
            status = "구법상 정당한 사유 회복 검토 — 사유 소멸일과 2개월·1년 한도를 확인하십시오."
        else:
            status = "연차료 미납으로 소멸했을 가능성이 큼 — 등록원부로 확인하십시오"
            schedule = schedule[:1]  # 소멸이 추정되면 이후 연차의 납부기한은 의미가 없다
        if today > expiry:
            schedule = schedule[:1]
            status += f" (존속기간은 {expiry.isoformat()} 만료 — 회복하면 만료일까지의 권리가 되살아남)"

    if history_unknown and today <= expiry:
        status = (
            f"납부 이력 미확인 — {paid_through_year}년차분까지 냈다면 "
            + (f"다음 납부는 {schedule[0]['year']}년차분, 기한 {schedule[0]['due_date_if_holiday_shifted']}" if schedule else "더 낼 연차료 없음")
        )

    if schedule and schedule[0].get("fee_krw") is not None:
        nxt = schedule[0]
        if status.startswith("추가납부기간 —"):
            nxt.update(_late_fee(fees, nxt["fee_krw"], date.fromisoformat(nxt["due_date"]), today))
        elif status.startswith("추가납부기간 경과") and nxt["restoration_regime"] == "legacy":
            # 규칙 제8조 제10항은 별표 금액의 2배라고만 정하므로 감경 전 금액을 기준으로 한다
            full = _annuity_fee(fees, right_type, nxt["year"], date.fromisoformat(nxt["due_date_if_holiday_shifted"]), claims_count, "none")["fee_krw"]
            nxt["restoration_fee_krw"] = full * fees["restoration_multiplier"]

    regimes = {row["restoration_regime"] for row in schedule}
    restoration_rules = [
        f"법률 제21955호 부칙 제2조: {reform['effective_date']}부터 적용 여부는 추가납부·보전기간의 실제 만료일로 판단합니다 (신청일 기준 아님)."
    ]
    if "legacy" in regimes:
        restoration_rules += [
            f"종전 규정: 적용되는 추가납부·보전기간 만료일부터 {a['restoration_months']}개월 이내 특허료 2배 납부 후 회복 신청 ({a['restoration_article']} 구법 제3항).",
            f"종전 규정의 정당한 사유 경로: 사유 소멸일부터 2개월 및 추가납부·보전기간 중 늦은 만료일부터 1년 한도 ({a['restoration_article']} 구법 제1항).",
        ]
    if "amended" in regimes:
        restoration_rules.append(
            f"개정 규정: 늦은 적용 만료일부터 1년 이내, 고의 미납·미보전은 제외 ({a['restoration_article']} 제1항). 총리령상 금액·절차 미확인."
        )

    unverified = history_unknown and today <= expiry
    if unverified:
        conclusion = "연차료를 몇 년차까지 냈는지 알아야 권리 상태를 판단할 수 있습니다. "
        if schedule:
            nxt_due = date.fromisoformat(schedule[0]["due_date_if_holiday_shifted"])
            conclusion += f"{paid_through_year}년차분까지 냈다면 다음 납부는 {schedule[0]['year']}년차분, {day_text(nxt_due)}까지입니다 ({days_left_text(nxt_due, today)})."
        else:
            conclusion += f"{paid_through_year}년차분까지 냈다면 더 낼 연차료는 없습니다."
        if open_late:
            conclusion += " " + open_late
    else:
        conclusion = status + ("" if status.endswith(".") else ".")
        if status.startswith("구법상 정당한 사유"):
            first = schedule[0]
            limit = adjust_for_holidays(period_end(date.fromisoformat(first["restoration_base_date"]), months=12), extra)["date"]
            conclusion = (
                f"{first['year']}년차분을 추가납부기간({first['late_payment_until']})과 회복 신청기간({first['restoration_until']})까지 내지 않아 "
                f"소멸했을 가능성이 큽니다. 못 낸 데 정당한 사유가 있으면 그 사유가 없어진 날부터 2개월 안에 내면 회복할 수 있으며, 늦어도 {day_text(limit)}까지입니다 "
                f"({a['restoration_article']} 구법 제1항). 등록원부부터 확인하십시오."
            )
        if schedule and status.startswith("정상"):
            nxt_due = date.fromisoformat(schedule[0]["due_date_if_holiday_shifted"])
            conclusion = f"정상입니다. 다음 납부는 {schedule[0]['year']}년차분, {day_text(nxt_due)}까지입니다 ({days_left_text(nxt_due, today)})."
        if schedule:
            nxt = schedule[0]
            if "payable_now_krw" in nxt:
                conclusion += f" 오늘 내면 {nxt['payable_now_krw']:,}원입니다 (가산 {nxt['late_surcharge_percent']}%)."
            elif "restoration_fee_krw" in nxt:
                conclusion += f" 회복 신청 금액은 {nxt['restoration_fee_krw']:,}원입니다."
            elif status.startswith("정상") and nxt.get("fee_krw") is not None:
                conclusion += f" 금액은 {nxt['fee_krw']:,}원입니다."
    exemption_hint = None
    if ownership is None and policy_manager.is_national and today <= expiry:
        exemption_hint = (
            f"국가 단독 소유인지 확인하지 못해 특허료를 내야 하는 권리로 보고 계산했습니다. 국가에 속하는 특허권이면 특허료가 면제되어 "
            f"미납 소멸도 없습니다 ({a['state_exemption_article']}). ownership='state'로 다시 확인하십시오."
        )
    fee_info = None
    if claims_count:
        fee_info = {
            "basis": f"{fees['article']}, 가산 {fees['late_article']}, 감경 {fees['discount_article']}",
            "verified_on": fees["verified_on"],
            "claims_count": claims_count,
            "lump_sum_rule": "납부기간이 지나지 않은 3년분 이상을 한꺼번에 내면 총액의 10%를 뺍니다 (같은 규칙 제8조 제11항). 표의 금액에는 반영하지 않았습니다.",
            **({"joint_note": "국가와 공유하는 권리입니다. 공유자도 감면 대상이면 평균감면율이 적용될 수 있으나(같은 규칙 제7조 제5항) 반영하지 않았으니 지식재산처에 확인하십시오."}
               if ownership == "joint_with_state" else {}),
        }
    return lead({
        **({"decision": "판단보류", "missing_fields": ["paid_through_year"]} if unverified else {}),
        "registration_date": registration_date.isoformat(),
        "expiry_date": expiry.isoformat(),
        "paid_through_year": None if history_unknown else paid_through_year,
        "status_as_of": today.isoformat(),
        "status": status,
        "schedule": schedule,
        **({"fees": fee_info} if fee_info else {}),
        "basis": f"{a['due_article']} (4년차부터 연차료), {a['late_article']} (6개월 추가납부), {a['restoration_article']}",
        "restoration_rules": restoration_rules,
        "restoration_source_url": reform["official_source"],
        "unverified_items": [n for n in _rules()["verification_notes"] if "연차료" in n],
        "note": "입력하지 않은 추가납부기간은 계산값이고 보전명령이 없다고 가정합니다. 실제 만료일·납부 이력·소멸 여부와 적용 금액은 통지서·등록원부 및 최신 총리령으로 확인하십시오.",
    }, conclusion, [f"{paid_through_year}년차분까지 모두 냈다고 보고 다음 기한을 계산했습니다." if unverified else None, exemption_hint])


class PortfolioPatent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patent_id: str = Field(..., min_length=1, description="관리번호 또는 등록번호")
    registration_date: KDate = Field(..., description="설정등록일")
    application_date: KDate = Field(..., description="출원일")
    paid_through_year: Optional[int] = Field(None, ge=3, le=30, description="납부를 마친 마지막 연차. 모르면 비움")
    right_type: RightType = Field("patent", description="patent 또는 utility_model")
    extension_days: int = Field(0, ge=0, le=3650, description="존속기간 연장 일수")
    additional_payment_expiry: Optional[KDate] = Field(None, description="첫 미납 연차의 확인된 추가납부기간 만료일")
    supplementation_expiry: Optional[KDate] = Field(None, description="첫 미납 연차의 확인된 보전기간 만료일")
    supplementation_required: bool = Field(False, description="보전기간이 적용될 수 있는데 만료일을 모르면 true")
    claims_count: Optional[int] = Field(None, ge=1, le=1000, description="청구항 수 (주면 다음 연차료 금액 계산)")
    ownership: Optional[Ownership] = Field(None, description="state(국가 단독 소유 — 특허료 면제) / joint_with_state(국가와 공유) / other(국가 아님). 모르면 비움")
    fee_category: FeeCategory = Field("none", description="감경 대상 (sme, individual_inventor, public_research, local_government, mid_size)")


def check_portfolio_annuities(
    patents: Annotated[List[PortfolioPatent], Field(min_length=1, max_length=500)],
    as_of: Optional[KDate] = None,
    alert_days: Annotated[int, Field(ge=1, le=365)] = 90,
) -> Dict[str, Any]:
    """여러 특허의 다음 연차료 납부기한을 한 번에 계산해 기한이 가까운 순으로 정렬하고, 추가납부·회복 기간에 들어간 건을 표시합니다.

    Args:
        patents: 특허 목록 (등록일·출원일·납부 완료 연차)
        as_of: 기준일 (비우면 오늘)
        alert_days: 이 일수 안에 납부기한이 오는 건을 '임박'으로 표시
    """
    today = as_of or today_kst()
    rows: List[Dict[str, Any]] = []
    owner_unknown = False
    for p in patents:
        p = p if isinstance(p, PortfolioPatent) else PortfolioPatent.model_validate(p)
        owner_unknown = owner_unknown or p.ownership is None
        try:
            r = calculate_annuity_schedule(
                p.registration_date, p.application_date, p.paid_through_year, p.right_type, p.extension_days, as_of=today, upcoming=1,
                additional_payment_expiry=p.additional_payment_expiry,
                supplementation_expiry=p.supplementation_expiry,
                supplementation_required=p.supplementation_required,
                claims_count=p.claims_count, ownership=p.ownership, fee_category=p.fee_category,
            )
        except ValueError as e:  # 한 건의 입력 오류로 전체 결과를 잃지 않게 그 건만 오류로 표시
            rows.append({"patent_id": p.patent_id, "category": "입력 오류", "error": str(e), "due_date": None})
            continue
        nxt = r["schedule"][0] if r["schedule"] else None
        if p.ownership == "state" and r["status"].startswith("특허료 면제"):
            category = "특허료 면제"
        elif nxt is None:
            category = "존속기간 만료" if date.fromisoformat(r["expiry_date"]) < today else "납부 이력 확인" if r.get("missing_fields") else "납부 완료"
        elif r.get("missing_fields"):
            category = "납부 이력 확인"
        elif r["status"].startswith("정상"):
            days = (date.fromisoformat(nxt["due_date_if_holiday_shifted"]) - today).days
            category = "임박" if days <= alert_days else "정상"
        elif r["status"].startswith("추가납부기간 —"):
            category = "추가납부기간"
        elif r["status"].startswith("보전기간 —"):
            category = "보전기간"
        elif r["status"].startswith(("회복 기한 판단 보류", "구법상 정당한 사유")):
            category = "회복 기한 검토"
        elif r["status"].startswith("추가납부기간 경과"):
            category = "회복 신청 검토" if nxt["restoration_regime"] == "amended" else "회복 신청 가능"
        else:
            category = "소멸 추정"
        rows.append({
            "patent_id": p.patent_id,
            "category": category,
            "next_year": nxt["year"] if nxt else None,
            "original_due_date": nxt["due_date"] if nxt else None,
            "due_date": nxt["due_date_if_holiday_shifted"] if nxt else None,
            "restoration_until": nxt["restoration_until"] if nxt else None,
            "restoration_regime": nxt["restoration_regime"] if nxt else None,
            "supplementation_until": nxt["supplementation_until"] if nxt else None,
            "late_payment_until": nxt["late_payment_until"] if nxt else None,
            "expiry_date": r["expiry_date"],
            **({"fee_krw": nxt.get("fee_krw")} if nxt and p.claims_count else {}),
            **({"payable_now_krw": nxt["payable_now_krw"]} if nxt and "payable_now_krw" in nxt else {}),
            "status": r["status"],
        })
    order = {
        "입력 오류": 0, "소멸 추정": 0, "회복 기한 검토": 1, "회복 신청 가능": 1, "회복 신청 검토": 1,
        "추가납부기간": 2, "보전기간": 2, "납부 이력 확인": 3, "임박": 3, "정상": 4, "납부 완료": 5, "특허료 면제": 5, "존속기간 만료": 6,
    }
    rows.sort(key=lambda x: (order[x["category"]], x["due_date"] or "9999"))
    counts: Dict[str, int] = {}
    for row in rows:
        counts[row["category"]] = counts.get(row["category"], 0) + 1
    quiet = ("정상", "납부 완료", "특허료 면제", "존속기간 만료")
    urgent = [row for row in rows if row["category"] not in quiet]
    conclusion = f"전체 {len(rows)}건 중 확인이 필요한 건은 {len(urgent)}건입니다" + (
        f" ({', '.join(f'{k} {v}건' for k, v in counts.items() if k not in quiet)})." if urgent else "."
    )
    if urgent:
        shown = ", ".join(f"{row['patent_id']}({row['category']}{', ' + row['due_date'] if row['category'] == '임박' else ''})" for row in urgent[:5])
        conclusion += f" 먼저 볼 건: {shown}" + (f" 외 {len(urgent) - 5}건." if len(urgent) > 5 else ".")
    fee_rows = [row for row in rows if row["category"] in ("임박", "추가납부기간") and row.get("fee_krw") is not None]
    if fee_rows:
        total = sum(row.get("payable_now_krw", row["fee_krw"]) for row in fee_rows)
        conclusion += f" 임박·추가납부 {len(fee_rows)}건의 납부액은 오늘 기준 {total:,}원입니다."
    ids = [row["patent_id"].strip() for row in rows]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    return lead({
        "as_of": today.isoformat(),
        "alert_days": alert_days,
        **({"warnings": [f"같은 번호가 두 번 이상 들어 있습니다: {', '.join(repeated[:10])}. 건수와 납부액이 겹쳐 계산되었을 수 있으니 목록을 확인하십시오."]} if repeated else {}),
        "summary": counts,
        "patents": rows,
        "note": "납부 이력은 입력값 기준입니다. 실제 납부·소멸 여부는 등록원부로 확인하십시오.",
    }, conclusion, [
        "권리자(ownership)를 입력하지 않은 건은 특허료를 내야 하는 권리로 보았습니다. 국가 단독 소유면 특허료가 면제되어 미납 소멸이 없습니다 "
        f"({_rules()['annuity']['state_exemption_article']})."
        if policy_manager.is_national and owner_unknown else None,
    ])


def _holder_hint(applicants: List[str]) -> Optional[str]:
    """공보의 권리자가 국가면 특허료 면제 가능성을 알립니다. 등록 뒤 양도됐을 수 있어 면제로 단정하지 않습니다."""
    state = [a for a in applicants if re.match(r"대한민국(?![가-힣])", a.strip())]
    if not state:
        return None
    if len(state) == len(applicants):
        return ("공보상 권리자는 대한민국(국가)입니다. 지금도 국가 단독 소유면 특허료가 면제되어 낼 금액이 없습니다"
                "(특허법 제83조 제1항 제1호). 등록원부에서 양도 여부를 확인한 뒤 ownership=\"state\"로 다시 계산하십시오.")
    return ("공보상 권리자에 대한민국(국가)과 다른 권리자가 함께 있습니다. 등록원부로 현재 지분을 확인한 뒤 "
            "ownership=\"joint_with_state\"로 다시 계산하십시오.")


def check_patent_rights_status(
    patent_identifier: Annotated[str, Field(min_length=5, max_length=40)],
    number_type: Literal["auto", "application", "registration", "publication"] = "auto",
    registration_date: Optional[KDate] = None,
    paid_through_year: Annotated[Optional[int], Field(ge=3, le=30)] = None,
    as_of: Optional[KDate] = None,
    additional_payment_expiry: Optional[KDate] = None,
    supplementation_expiry: Optional[KDate] = None,
    supplementation_required: bool = False,
    extension_days: Annotated[int, Field(ge=0, le=3650)] = 0,
    refresh: bool = False,
    ownership: Optional[Ownership] = None,
    fee_category: FeeCategory = "none",
) -> Dict[str, Any]:
    """특허번호로 서지·상태를 조회(번호 검증)한 뒤 존속기간 만료일과, 설정등록일·납부 연차를 주면 연차료 상태까지 정리합니다.

    Args:
        patent_identifier: 특허번호 (등록번호 권장. 출원번호는 KIPRIS_API_KEY 필요)
        number_type: 번호 종류
        registration_date: 설정등록일 (KIPRIS 조회 결과에 있으면 생략 가능)
        paid_through_year: 납부를 마친 마지막 연차 (주면 연차료 상태 계산)
        as_of: 기준일 (비우면 오늘)
        additional_payment_expiry: 첫 미납 연차의 실제 추가납부기간 만료일
        supplementation_expiry: 첫 미납 연차의 실제 보전기간 만료일
        supplementation_required: 보전기간이 적용될 수 있는데 만료일을 모르면 true
        extension_days: 존속기간 연장(허가 등에 따른 연장·등록지연 연장) 일수 — 등록원부로 확인한 값
        refresh: True면 캐시를 무시하고 권리 상태를 다시 조회
        ownership: 등록원부로 확인한 현재 권리자 — "state"(국가 단독, 특허료 면제), "joint_with_state"(국가와 공유), "other"
        fee_category: 특허료 감경 대상 (금액 계산용)
    """
    from patent_law_mcp.tools.kipris_connector import fetch_patent_smart, history_facts

    patent = fetch_patent_smart(patent_identifier, number_type, refresh=refresh)
    if not patent["found"]:
        return patent

    from patent_law_mcp.tools.foreign_patents import is_foreign_identifier

    foreign_identifier = is_foreign_identifier(patent_identifier)
    country = patent.get("country") or ("미확인" if foreign_identifier else "KR")
    if country != "KR" or foreign_identifier:
        return lead({
            "patent": patent,
            "country": country,
            "term": {"error": "해외 특허에는 한국 기준 존속기간 계산을 적용하지 않습니다."},
            "annuity": {"error": "해외 특허에는 한국 기준 연차료 계산을 적용하지 않습니다."},
            "note": "해당 국가의 등록원부와 규정을 확인하십시오. WO 공개문서는 국가별 권리 확인이 필요합니다.",
        }, (
            f"'{patent.get('title') or patent_identifier}'은(는) 국제공개 문서라 그 자체로 권리가 아닙니다. 진입한 나라마다 등록 여부와 권리 상태를 확인해야 합니다."
            if country == "WO" else
            f"'{patent.get('title') or patent_identifier}'은(는) 해외 특허({country})라 한국 기준 존속기간·연차료를 계산하지 않았습니다. 권리 상태는 해당 국가의 등록원부로 확인해야 합니다."
        ))

    def parse(d: str) -> Optional[date]:
        digits = "".join(ch for ch in d or "" if ch.isdigit())
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:8])) if len(digits) >= 8 else None

    app_date = parse(patent.get("application_date", ""))
    fetched_date = parse(patent.get("register_date", ""))
    reg_date = registration_date or fetched_date
    result: Dict[str, Any] = {
        "patent": {k: patent.get(k) for k in ("title", "applicant", "application_number", "register_number", "source")},
        "reported_status": patent.get("register_status") or "미확인",
        "events": patent.get("events", []),
        **({"cached": True, "cache_note": "캐시된 조회 결과입니다. 최신 상태는 refresh=true로 다시 조회하십시오."} if patent.get("cached") else {}),
    }
    history = history_facts(patent.get("events") or [])
    if history:
        result["history"] = history
    if app_date:
        result["term"] = calculate_patent_term(app_date, extension_days=extension_days, as_of=as_of)
    else:
        result["term"] = {"error": "출원일을 확인하지 못해 존속기간을 계산하지 않았습니다."}

    expiry_gap = None
    anticipated = next((parse(e.get("date", "")) for e in patent.get("events") or [] if e.get("title") == "Anticipated expiration"), None)
    if anticipated and result["term"].get("expiry_date"):
        ours = date.fromisoformat(result["term"]["expiry_date"])
        if abs((anticipated - ours).days) > 1:
            expiry_gap = (
                f"Google Patents의 예상 만료일({anticipated.isoformat()})과 계산한 만료일({ours.isoformat()})이 다릅니다. "
                "분할·변경출원이면 원출원일부터 20년이고(특허법 제52조 제2항), 존속기간이 연장등록됐을 수도 있으니 등록원부에서 만료일을 확인하십시오."
            )
            result["expiry_check"] = expiry_gap

    if registration_date and fetched_date and registration_date != fetched_date:
        conflict = f"설정등록일 불일치(입력 {registration_date}, 조회 {fetched_date}). 등록원부 대조 후 다시 계산하십시오."
        result["warnings"] = [conflict]
        result["decision"] = "판단보류"
        result["annuity"] = {"error": conflict}
    elif app_date and reg_date and (paid_through_year is not None or ownership == "state"):
        result["annuity"] = calculate_annuity_schedule(
            reg_date, app_date, paid_through_year, extension_days=extension_days, as_of=as_of,
            additional_payment_expiry=additional_payment_expiry, supplementation_expiry=supplementation_expiry,
            supplementation_required=supplementation_required,
            claims_count=sum(1 for c in patent.get("claims") or [] if not re.fullmatch(r"\W*(?:\d+\W*)?삭제\W*", c)) or None, ownership=ownership, fee_category=fee_category,
        )
    elif paid_through_year is not None and not app_date:
        result["annuity"] = {"error": "출원일 미확인으로 연차료 계산을 보류합니다."}
    elif paid_through_year is not None and not reg_date:
        result["annuity"] = {"error": "설정등록일(registration_date)을 입력하십시오. Google Patents의 'granted' 일자는 등록공고일일 수 있습니다."}
    else:
        result["annuity"] = {"note": "registration_date와 paid_through_year를 주면 연차료 납부기한·상태를 계산합니다."}
    result["note"] = "권리 상태의 최종 확인은 특허청 등록원부로 하십시오."
    name = result["patent"]["title"] or patent_identifier
    parts = [f"'{name}'의 조회된 상태는 {result['reported_status']}입니다."]
    if "conclusion" in result["annuity"]:
        parts.append(result["annuity"]["conclusion"])
    elif result.get("warnings"):
        parts.append(result["warnings"][0])
    elif "conclusion" in result["term"]:
        parts.append(result["term"]["conclusion"])
    else:
        parts.append(result["term"]["error"])
    if result["reported_status"] == "미확인" or "conclusion" not in result["annuity"]:
        parts.append("존속 여부는 등록원부로 확인해야 합니다.")
    if expiry_gap:
        parts.append(expiry_gap)
    hint = _holder_hint(patent.get("applicants") or [patent.get("applicant") or ""]) if ownership is None else None
    if hint:
        result["ownership_hint"] = hint
        parts.insert(1, hint)
    if ownership is None and history.get("transfers"):
        latest = history["transfers"][-1]
        parts.insert(1, f"{latest['date']}에 '{latest['to']}' 앞으로 권리가 이전된 이력이 있어 공보의 권리자와 현재 권리자가 다를 수 있습니다.")
    if not result["patent"]["register_number"] and history.get("register_number"):
        parts.insert(1, f"등록번호는 {history['register_number']}로 보입니다(Google Patents 이력).")
    return lead(result, " ".join(parts))

