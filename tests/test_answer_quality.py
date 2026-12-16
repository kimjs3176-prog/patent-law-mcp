"""실무 질문 100건. 질문과 대응하는 MCP 입력·기대 결과를 함께 관리한다."""

import asyncio
from decimal import Decimal
from itertools import product

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from patent_law_mcp.server import mcp


def call(tool, **args):
    return asyncio.run(mcp.call_tool(tool, args))[1]["result"]


# 24건
LICENSE = [
    ("실시 이력과 공동권리 관계를 모릅니다", {}, "판단보류"),
    ("단독 소유이고 계약 이력은 모릅니다", dict(has_joint_patentee=False), "판단보류"),
    ("계약한 적이 있습니다", dict(has_prior_license=True), "부적격"),
    ("계약은 없고 소유관계는 모릅니다", dict(has_prior_license=False), "조건부"),
    ("단독 소유이고 계약은 없었습니다", dict(has_prior_license=False, has_joint_patentee=False), "적격"),
    ("미실시 공동특허로 동의 여부 미상입니다", dict(has_prior_license=False, has_joint_patentee=True), "조건부"),
    ("미실시 공동특허로 동의서를 못 받았습니다", dict(has_prior_license=False, has_joint_patentee=True, joint_consent=False), "조건부"),
    ("미실시 공동특허로 동의서를 받았습니다", dict(has_prior_license=False, has_joint_patentee=True, joint_consent=True), "적격"),
]


@pytest.mark.parametrize("years,case", list(product([2, 3, 5], LICENSE)))
def test_license(years, case):
    text, args, expected = case
    question = f"등록 후 {years}년입니다. {text}. 무상실시 대상인가요?"
    r = call("evaluate_unutilized_free_license", registration_years_elapsed=years, **args)
    decision = "부적격" if years < 3 else expected
    assert r["decision"] == decision, question
    assert r["eligible_for_free_license"] is {"적격": True, "부적격": False}.get(decision), question
    assert bool(r["missing_fields"]) == (decision in ("조건부", "판단보류")), question
    assert "실시간 조회하지 않았습니다" in r["legal_audit_basis"]["latest_check"]
    if decision != "부적격":
        assert "미확인" in r["subsequent_terms"]["sme_preferential_rate"]
        assert r["next_actions"]
        if "has_joint_patentee" not in args:
            assert "단독" not in r["ownership_check"]


# 20건
@pytest.mark.parametrize("kind,rates", list(product(["등록", "처분"], [
    [1], [.6, .4], [.29, .71], [.3333, .3333, .3334], [1/3]*3,
    [.6, .3991], [.6, .4009], [.3333]*3, [.999999], [.5, .500001],
])))
def test_compensation(kind, rates):
    question = f"발명자 지분 {rates}로 {kind}보상금을 나눌 수 있나요?"
    tool, args, key = (
        ("calculate_registration_compensation", dict(right_type="patent"), "compensation_krw")
        if kind == "등록" else
        ("calculate_disposal_compensation", dict(contract_income_krw=100_000_000), "gross_compensation_krw")
    )
    args["inventor_shares"] = [dict(name=str(i), share_rate=v) for i, v in enumerate(rates)]
    if abs(sum(rates) - 1) > 1e-12:
        with pytest.raises(ToolError, match="지분 합계"):
            call(tool, **args)
        return
    r = call(tool, **args)
    total = 500_000 if kind == "등록" else 50_000_000
    payouts = [row[key] for row in r["payment_table"]]
    assert sum(payouts) == r["total_compensation_krw"] == total, question
    assert all(abs(v * total - p) < len(rates) for v, p in zip(rates, payouts)), question


# 20건
@pytest.mark.parametrize("prices,rate", list(product([
    [10000, 10001], [10000, 10001, 10000], [50000, 52000, 54000], [25], [125],
], [.02, .03, .03125, .04])))
def test_price(prices, rate):
    question = f"공장도가격 {prices}원, 연 50만 개, 점유율 20%, 기본율 {rate*100}%인 전용실시 예정가격은?"
    r = call("calculate_royalty_estimate", annual_factory_prices_krw=prices, annual_sales_quantities=[500000]*len(prices),
             share_rate=.2, base_rate=rate, license_type="exclusive")
    expected = round(Decimal(sum(prices)) * 100000 * Decimal(str(rate)))
    assert r["estimated_price_krw"] == expected, question
    assert f"{expected:,}원" in r["formula"], question
    assert bool(r["warnings"]) == (expected < 3000000)
    if sum(prices) % len(prices):
        assert f"{sum(prices):,}원 ÷ {len(prices)}" in r["formula"], question
    if rate == .03125:
        assert "3.125%" in r["formula"]


# 20건
@pytest.mark.parametrize("reg,due,as_of,category", [
    (reg, due, day, category)
    for reg, due in [("2023-12-12", "2026-12-14"), ("2023-12-13", "2026-12-14"),
                     ("2023-12-14", "2026-12-14"), ("2023-12-15", "2026-12-15")]
    for day, category in [("2026-01-01", "정상"), ("2026-12-12", "임박"), (due, "임박"),
                          ("2026-12-16", "추가납부기간"), ("2027-08-01", "회복 신청 검토")]
])
def test_dates(reg, due, as_of, category):
    question = f"{reg} 등록, 3년차까지 납부했습니다. {as_of} 기준 단건과 일괄 조회 결과는?"
    p = dict(registration_date=reg, application_date="2022-01-01", paid_through_year=3)
    one = call("calculate_annuity_schedule", **p, as_of=as_of)
    row = call("check_portfolio_annuities", patents=[dict(p, patent_id="A")], as_of=as_of)["patents"][0]
    assert row["category"] == category, question
    assert row["due_date"] == one["schedule"][0]["due_date_if_holiday_shifted"] == due, question
    assert row["status"] == one["status"], question
    if category in ("정상", "임박"):
        assert due in row["status"], question


# 16건
@pytest.mark.parametrize("item,evidence", list(product(["T-A1", "T-A2", "M2", "B1"], [" ", "\t\n", "　", "  기존 설비와 결합  "])))
def test_evidence(item, evidence):
    question = f"{item} 항목에 {evidence!r}를 인용하면 평가에 반영되나요?"
    args = dict(patent_id="A", checked_items=[dict(id=item, evidence=evidence)], trl=3)
    if not evidence.strip():
        with pytest.raises(ToolError, match="evidence"):
            call("evaluate_patent_commercialization", **args)
        return
    r = call("evaluate_patent_commercialization", **args)
    assert "대조 전" in r["evidence_status"], question
    assert any(h["evidence"] == evidence.strip() for group in r["checklist_breakdown"].values() for h in group), question
