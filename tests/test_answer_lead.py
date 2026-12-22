"""답변 첫머리(conclusion)와 가정 표시(assumptions), 모르는 사실을 단정하지 않는지 확인"""

from datetime import date

import pytest

from patent_law_mcp.tools.contract_practice import design_licensing_terms, review_licensing_contract
from patent_law_mcp.tools.deadlines import (
    calculate_annuity_schedule, calculate_patent_deadline, calculate_patent_term, check_patent_rights_status, check_portfolio_annuities,
)
from patent_law_mcp.tools.employee_invention_practice import (
    calculate_disposal_compensation, evaluate_exclusive_renewal, evaluate_unutilized_free_license, process_invention_disclosure,
)
from patent_law_mcp.tools.national_disposal import (
    calculate_registration_compensation, calculate_royalty_estimate, get_trustee_obligations, guide_national_dispute, plan_national_disposal,
)
from test_practice_tools import GOOD_CONTRACT

DAY = date(2026, 12, 22)
ONE = [{"name": "김연구", "share_rate": 1}]


@pytest.mark.parametrize("result", [
    lambda: process_invention_disclosure("발명", ["A"]),
    lambda: process_invention_disclosure("발명", ["A"], is_within_official_duties=False),
    lambda: process_invention_disclosure("발명", ["A"], profile="private_company"),
    lambda: calculate_disposal_compensation(50_000_000, ONE),
    lambda: evaluate_unutilized_free_license(5),
    lambda: evaluate_unutilized_free_license(1),
    lambda: evaluate_exclusive_renewal(1, 2, 40),
    lambda: calculate_registration_compensation("patent", ONE),
    lambda: calculate_registration_compensation("patent", ONE, reduction_ground="unauthorized_filing_after_report"),
    lambda: calculate_royalty_estimate([10_000], 0.3),
    lambda: calculate_royalty_estimate([10_000], 0.3, purpose="sale"),
    lambda: calculate_royalty_estimate([10_000], 0.3, purpose="sale", comparable_sale_prices_krw=[1_000_000, 3_000_000]),
    lambda: plan_national_disposal("sale"),
    lambda: plan_national_disposal("non_exclusive", free_ground=3),
    lambda: get_trustee_obligations(DAY, contract_end_dates=[date(2026, 1, 1)], organization_change_date=DAY, disposal_income_krw=100),
    lambda: guide_national_dispute("trial", trial_lost=True),
    lambda: guide_national_dispute("litigation"),
    lambda: design_licensing_terms("10-1", "exclusive"),
    lambda: review_licensing_contract(GOOD_CONTRACT),
    lambda: calculate_patent_deadline(date(2026, 1, 1), days=30),
    lambda: calculate_patent_term(date(2020, 1, 1)),
    lambda: calculate_annuity_schedule(date(2020, 1, 1), date(2018, 1, 1), as_of=DAY),
    lambda: check_portfolio_annuities([{"patent_id": "A", "registration_date": "2020-01-01", "application_date": "2018-01-01"}], as_of=DAY),
])
def test_every_practice_tool_leads_with_a_conclusion(result):
    r = result()
    assert next(iter(r)) == "conclusion"
    assert r["conclusion"].endswith(".") and ".." not in r["conclusion"] and "None" not in r["conclusion"]
    assert r.get("assumptions") != []


def test_compensation_states_what_was_assumed():
    r = calculate_disposal_compensation(50_000_000, ONE)
    assert "25,000,000원" in r["conclusion"] and "원천징수 후 확정" in r["conclusion"]
    assert any("받은 적이 없다고" in a for a in r["assumptions"]) and any("재직 중이라고" in a for a in r["assumptions"])
    full = calculate_disposal_compensation(
        50_000_000, [{"name": "A", "share_rate": 1, "employment_status": "retired", "tax_free_used_this_year_krw": 0}], direct_expenses_krw=1)
    assert "assumptions" not in full


def test_unknown_payment_history_is_not_reported_as_lapsed():
    r = calculate_annuity_schedule(date(2020, 1, 1), date(2018, 1, 1), as_of=DAY)
    assert r["decision"] == "판단보류" and r["missing_fields"] == ["paid_through_year"] and r["paid_through_year"] is None
    assert "소멸" not in r["status"] and "2027-01-04(월)" in r["conclusion"]
    late = calculate_annuity_schedule(date(2020, 8, 3), date(2018, 1, 1), as_of=DAY)
    assert "7년차분을 아직 내지 않았다면 2027-02-03(수)까지" in late["conclusion"]
    # 4년차 기한 전이면 설정등록 때 낸 3년분으로 확정된다
    fresh = calculate_annuity_schedule(date(2025, 1, 2), date(2023, 1, 1), as_of=DAY)
    assert "decision" not in fresh and fresh["status"].startswith("정상")


def test_lapsed_patent_shows_only_the_missed_year():
    r = calculate_annuity_schedule(date(2020, 1, 1), date(2018, 1, 1), 3, as_of=DAY)
    assert r["status"].startswith("연차료 미납으로 소멸") and len(r["schedule"]) == 1


def test_free_exclusive_without_exception_is_undecided_not_competitive():
    r = plan_national_disposal("exclusive", free_ground=1, bid_date=date(2027, 3, 2))
    assert r["decision"] == "판단보류" and r["missing_fields"] == ["private_contract_exception"]
    assert not r["method"].startswith("경쟁입찰") and r["bid_notice"] is None
    assert not any("일 전까지 명칭" in s for s in r["procedure_steps"])


def test_competitive_plan_sets_price_before_notice_and_rejects_expired_patent():
    steps = plan_national_disposal("exclusive")["procedure_steps"]
    price = next(i for i, s in enumerate(steps) if s.startswith("예정가격"))
    assert price < next(i for i, s in enumerate(steps) if s.startswith("입찰일"))
    assert sum(s.startswith("예정가격") for s in steps) == 1
    with pytest.raises(ValueError, match="존속기간 만료일"):
        plan_national_disposal("exclusive", contract_start_date=date(2027, 1, 1), patent_expiry_date=date(2026, 1, 1))


def test_disclosure_does_not_fill_unknown_facts():
    r = process_invention_disclosure("발명", ["A"])
    assert r["missing_fields"] == ["is_within_official_duties", "has_prior_publication"] and "미확인" in r["novelty_risk"]
    known = process_invention_disclosure("발명", ["A"], has_prior_publication=True, is_within_official_duties=True)
    assert "missing_fields" not in known and "12개월" in known["conclusion"]


def test_contract_review_lists_problems_by_priority():
    text = GOOD_CONTRACT.replace("3,000,000원", "1,000,000원").replace("제7조(등록) 전용실시권 등록 비용은 을이 부담한다.", "")
    r = review_licensing_contract(text, profile="national")
    assert r["priority_actions"][0].startswith("[수정]") and r["priority_actions"][1].startswith("[조항 추가]")
    assert "2개를 손봐야" in r["conclusion"]


def test_rights_status_conclusion(monkeypatch):
    monkeypatch.setattr("patent_law_mcp.tools.kipris_connector.fetch_patent_smart", lambda *_, **__: {
        "found": True, "title": "벼 재배", "application_date": "2018-01-01", "register_date": "2020-01-01", "register_status": "등록"})
    r = check_patent_rights_status("10-1234567", as_of=DAY)
    assert "등록입니다" in r["conclusion"] and "등록원부로 확인" in r["conclusion"]
