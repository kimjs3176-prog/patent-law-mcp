import pytest

from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match
from patent_law_mcp.tools.contract_practice import design_licensing_terms, review_licensing_contract
from patent_law_mcp.tools.document_parser import get_bundled_sample_patent
from patent_law_mcp.tools.employee_invention_practice import calculate_disposal_compensation, evaluate_exclusive_renewal, evaluate_unutilized_free_license

GOOD_CONTRACT = """제1조(목적) 갑은 특허 제10-1070281호의 전용실시권을 을에게 설정한다.
제2조(계약기간) 계약기간은 3년으로 한다. 실시지역은 대한민국, 실시분야는 식품 제조로 한다.
제3조(최소실시료) 을은 최소실시료로 금 3,000,000원을 계약체결일로부터 60일 이내에 납부한다.
제4조(해지) 을이 계약일부터 2년 이내에 정당한 사유 없이 사업화에 착수하지 아니한 경우 갑은 해지할 수 있다.
제5조(보고) 을은 매 사업연도 종료 후 60일 이내에 매출 보고서를 제출하며, 갑은 장부 열람을 요구할 수 있다.
제6조(재실시) 을은 갑의 사전 서면 승인 없이 재실시권을 설정할 수 없다.
제7조(등록) 전용실시권 등록 비용은 을이 부담한다."""


# ---------------------------------------------------------------- 처분보상금
def test_compensation_rejects_share_total_not_one():
    with pytest.raises(ValueError, match="지분 합계"):
        calculate_disposal_compensation(50_000_000, [{"name": "A", "share_rate": 0.7}, {"name": "B", "share_rate": 0.2}])


def test_compensation_rejects_percent_input():
    with pytest.raises(Exception):
        calculate_disposal_compensation(50_000_000, [{"name": "A", "share_rate": 70}, {"name": "B", "share_rate": 30}])


def test_compensation_totals_and_tax_split():
    r = calculate_disposal_compensation(
        50_000_000,
        [
            {"name": "A", "share_rate": 0.7},
            {"name": "B", "share_rate": 0.3, "employment_status": "retired", "tax_free_used_this_year_krw": 2_000_000},
        ],
        direct_expenses_krw=6_000_000,
    )
    assert r["total_compensation_krw"] == 22_000_000
    a, b = r["payment_table"]
    assert a["gross_compensation_krw"] + b["gross_compensation_krw"] == 22_000_000
    assert a["income_type"].startswith("근로소득") and a["estimated_tax_krw"] is None
    assert b["income_type"].startswith("기타소득")
    assert b["tax_free_krw"] == 5_000_000  # 연 700만 원 - 기수령 200만 원
    assert b["estimated_tax_krw"] == round(1_600_000 * 0.22)


def test_compensation_rounding_keeps_total():
    r = calculate_disposal_compensation(1_000_001, [{"name": n, "share_rate": 1 / 3} for n in "ABC"][:2] + [{"name": "C", "share_rate": 1 - 2 / 3}])
    assert sum(row["gross_compensation_krw"] for row in r["payment_table"]) == r["total_compensation_krw"]


# ---------------------------------------------------------------- 계약 설계·검토
def test_design_rejects_free_text_choices():
    with pytest.raises(ValueError):
        design_licensing_terms("x", license_type="전용실시")
    with pytest.raises(ValueError):
        design_licensing_terms("x", company_scale="중소기업")


def test_non_exclusive_has_no_exclusive_clauses_and_uses_sales():
    # 국유특허: 시행규칙 제11조 — 공장도가격 × 점유율 × 기본율 3%
    r = design_licensing_terms("x", "non_exclusive", "sme", expected_sales_annual=500_000_000, share_rate=0.5)
    clauses = " ".join(c["clause"] for c in r["mandatory_practice_clauses"])
    assert "전용실시" not in clauses and "갱신" not in clauses
    assert r["financial_terms"]["estimated_annual_running_royalty_krw"] == 7_500_000
    assert "시행규칙 제11조" in r["financial_terms"]["rate_basis"]
    no_share = design_licensing_terms("x", "non_exclusive", "sme", expected_sales_annual=500_000_000)
    assert "estimated_annual_running_royalty_krw" not in no_share["financial_terms"]
    assert "점유율" in no_share["financial_terms"]["estimate_basis"]


def test_exclusive_mentions_bidding_and_minimum_royalty():
    r = design_licensing_terms("x", "exclusive", "farmer")
    assert r["financial_terms"]["lump_sum_fee_krw"] == 3_000_000
    assert any("경쟁입찰" in p for p in r["required_procedures"])
    exceptions = r["financial_terms"]["private_contract_exceptions"]
    assert len(exceptions) == 7 and exceptions[6].startswith("7. 2회 이상 유찰")  # 규정 제11조 제2항 단서


def test_review_negations_are_not_pass():
    r = review_licensing_contract("갑은 최소실시료를 면제한다. 을이 불실시하더라도 갑은 해지할 수 없다. 매출 보고 의무는 없다.")
    status = {c["item"].split(" ")[0]: c["status"] for c in r["checklist"]}
    assert status["전용실시"] == "REVIEW" and status["불실시"] == "REVIEW" and status["매출"] == "REVIEW"
    assert not r["compliance_summary"].startswith("자동 점검 항목 이상 없음")


def test_review_good_contract_passes():
    r = review_licensing_contract(GOOD_CONTRACT)
    assert {c["status"] for c in r["checklist"]} == {"PASS"}


def test_review_amount_below_minimum_fails():
    r = review_licensing_contract(GOOD_CONTRACT.replace("3,000,000원", "1,000,000원"))
    assert r["compliance_summary"].startswith("수정 필요")


# ---------------------------------------------------------------- 무상실시·갱신
def test_free_license_joint_owner_and_sme_rate():
    # 고시 제3조 제2항은 신청자 규모를 제한하지 않음, 제4조 제4항 공동권리자 동의서, 제7조 기본율 2%로
    r = evaluate_unutilized_free_license(5, "large", has_prior_license=False, has_joint_patentee=True, joint_consent=True)
    assert r["eligible_for_free_license"] is True
    assert len(r["cautions"]) == 1 and "고시 제4조 제4항" in r["cautions"][0]
    sme = evaluate_unutilized_free_license(5, "sme")
    assert "기본율을 2%로 낮추어 적용할 수 있음 (고시 제7조)" in sme["subsequent_terms"]["sme_preferential_rate"]


def test_free_license_not_eligible_before_threshold():
    assert evaluate_unutilized_free_license(2)["eligible_for_free_license"] is False


def test_renewal_five_grounds_and_conditions():
    # 고시 제10조 제1항 각 호 5개 사유, 제2항 협의 허락, 제3항 사업화 실적 요건, 제4항 30일 전 신청
    assert len(evaluate_exclusive_renewal(10, 5, 45)["all_grounds"]) == 5
    none_apply = dict(followup_research_or_regulatory_tests=False, diplomatic_or_defense_need=False, only_licensee_can_practice=False,
                      inventor_info_unavailable=False, revenue_insufficient_for_period=False)
    assert evaluate_exclusive_renewal(10, 5, 45, **none_apply)["assessment"].startswith("갱신 사유 없음")
    # 확인하지 않은 사유가 있으면 '사유 없음'으로 단정하지 않는다
    assert evaluate_exclusive_renewal(10, 5, 45)["decision"] == "판단보류"
    r = evaluate_exclusive_renewal(10, 5, 45, inventor_info_unavailable=True, has_commercialization_record_or_effort=True)
    assert r["assessment"].startswith("갱신 사유 충족") and r["verified_renewal_grounds"][0].startswith("5.")
    assert r["decision"] == "적격"
    # 제3항 전제 요건을 모르면 충족으로 단정하지 않는다
    unknown = evaluate_exclusive_renewal(10, 5, 45, inventor_info_unavailable=True)
    assert unknown["decision"] == "판단보류" and unknown["missing_fields"] == ["has_commercialization_record_or_effort"]
    assert evaluate_exclusive_renewal(5, 10, 45)["verified_renewal_grounds"][0].startswith("1. 사업화수익")
    assert evaluate_exclusive_renewal(10, 5, 45, revenue_insufficient_for_period=True, has_commercialization_record_or_effort=True)["assessment"].startswith("제1항 사유는 없으나")
    assert evaluate_exclusive_renewal(5, 10, 45, has_commercialization_record_or_effort=False)["assessment"].startswith("갱신 불가")
    assert evaluate_exclusive_renewal(5, 10, 10)["assessment"].startswith("신청 기한 경과")


# ---------------------------------------------------------------- 권리범위 대조
def test_scope_match_respects_negation():
    claim = get_bundled_sample_patent("sorting_machine")["claims"][0]
    r = verify_tech_transfer_scope_match(claim, "과채류 포장용 골판지 박스. 컨베이어 벨트 없이 수작업으로 포장하며 조명이나 센서부는 없음.")
    assert r["matched_elements"] == "0/4"
    assert "컨베이어" in r["verified_elements"][0]["negated_keywords"]


def test_scope_match_full():
    claim = get_bundled_sample_patent("sorting_machine")["claims"][0]
    spec = ("과채류를 컨베이어 모듈로 이송하면서 상부 조명부가 850nm 근적외선 광을 조사하고, 분광 센서부가 투과 광 스펙트럼으로 "
            "당도를 산출하여 솔레노이드 액추에이터가 등급별로 분류 배출하는 선별기")
    r = verify_tech_transfer_scope_match(claim, spec)
    assert r["matched_elements"] == "4/4"
    assert r["claimed_subject_matter"] == "과채류 비파괴 당도 선별 장치"


# ---------------------------------------------------------------- 번들링·타겟팅


def test_scope_negation_reaches_end_of_clause():
    claim = "쌀가루를 증자하는 단계; 및 펀칭된 떡을 급속 냉각하는 단계;를 포함하는 떡의 제조방법."
    spec = "쌀가루를 쪄서 떡을 만들고 상온에서 자연 냉각한다. 급속 냉각 설비는 사용하지 않는다."
    r = verify_tech_transfer_scope_match(claim, spec)
    assert "급속" in r["verified_elements"][1]["negated_keywords"]
    assert r["verified_elements"][1]["is_matched"] is False


def test_audit_notes_are_scoped_to_the_tool():
    review = review_licensing_contract("계약기간은 3년으로 한다.")
    assert review["legal_audit_basis"]["unverified_items"] == []
    assert "/" not in review["legal_audit_basis"]["policy_file"]
    comp = calculate_disposal_compensation(1_000_000, [{"name": "A", "share_rate": 1.0}])
    assert any("처분보상금" in n for n in comp["legal_audit_basis"]["unverified_items"])


def test_review_permissive_sublicense_is_not_pass():
    r = review_licensing_contract(GOOD_CONTRACT.replace("을은 갑의 사전 서면 승인 없이 재실시권을 설정할 수 없다.", "을은 재실시권을 설정할 수 있다."))
    item = next(c for c in r["checklist"] if c["item"].startswith("재실시권"))
    assert item["status"] == "REVIEW" and "동의" in item["comment"]


def test_compensation_net_payout_unknown_when_tax_not_estimated():
    r = calculate_disposal_compensation(30_000_000, [{"name": "A", "share_rate": 1.0}], direct_expenses_krw=2_000_000)
    row = r["payment_table"][0]
    assert row["taxable_krw"] == 7_000_000 and row["estimated_tax_krw"] is None
    assert row["net_payout_krw"] is None and "미산정" in row["net_payout_note"]
    taxed = calculate_disposal_compensation(
        30_000_000, [{"name": "A", "share_rate": 1.0, "marginal_income_tax_rate": 0.24}], direct_expenses_krw=2_000_000
    )["payment_table"][0]
    assert taxed["net_payout_krw"] == 14_000_000 - taxed["estimated_tax_krw"]


def test_design_warns_national_contract_over_three_years():
    r = design_licensing_terms("10-0000000", license_type="exclusive", contract_period_years=5, profile="national")
    assert any("5년은 3년 상한" in w for w in r["warnings"])
    assert "warnings" not in design_licensing_terms("10-0000000", contract_period_years=3, profile="national")
