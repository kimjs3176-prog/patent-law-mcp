"""반복 점검에서 찾아 고친 항목의 회귀 테스트."""

from datetime import date

import pytest

from patent_law_mcp.tools.contract_practice import _amounts, _durations_days, _durations_months, _period_months, review_licensing_contract
from patent_law_mcp.tools.deadlines import PortfolioPatent, calculate_annuity_schedule, check_portfolio_annuities

REG, APP = date(2024, 1, 10), date(2022, 1, 5)


# ---------------------------------------------------------------- 특허료 면제·금액 (특허법 제83조, 징수규칙 별표 1·2·5)
def test_state_owned_patent_is_exempt_and_never_reported_as_lapsed():
    r = calculate_annuity_schedule(REG, APP, 3, as_of=date(2035, 1, 1), ownership="state")
    assert r["schedule"] == [] and r["status"].startswith("특허료 면제")
    assert "면제" in r["conclusion"] and "제83조" in r["conclusion"]
    unknown = calculate_annuity_schedule(REG, APP, 3, as_of=date(2035, 1, 1))
    assert any("ownership='state'" in a for a in unknown["assumptions"])
    other = calculate_annuity_schedule(REG, APP, 3, as_of=date(2035, 1, 1), ownership="other")
    assert "assumptions" not in other


@pytest.mark.parametrize("year,right,claims,category,fee", [
    (4, "patent", 10, "none", 236_000), (7, "patent", 10, "none", 430_000), (10, "patent", 10, "none", 706_000),
    (13, "patent", 10, "none", 814_000), (4, "patent", 10, "sme", 118_000), (9, "patent", 10, "mid_size", 301_000),
    (10, "patent", 10, "mid_size", 706_000), (4, "utility_model", 5, "none", 70_000), (10, "utility_model", 5, "none", 260_000),
])
def test_annuity_fee_table(year, right, claims, category, fee):
    r = calculate_annuity_schedule(REG, date(2023, 6, 1), year - 1, right, as_of=REG, upcoming=1, claims_count=claims, fee_category=category)
    assert r["schedule"][0]["year"] == year and r["schedule"][0]["fee_krw"] == fee


@pytest.mark.parametrize("as_of,percent", [
    (date(2028, 2, 10), 3), (date(2028, 2, 11), 6), (date(2028, 6, 10), 15), (date(2028, 6, 11), 18), (date(2028, 7, 10), 18),
])
def test_late_surcharge_grows_by_month(as_of, percent):
    r = calculate_annuity_schedule(date(2025, 1, 10), APP, 3, as_of=as_of, claims_count=10)
    first = r["schedule"][0]
    assert first["late_surcharge_percent"] == percent and first["payable_now_krw"] == 236_000 * (100 + percent) // 100


def test_fee_is_withheld_when_old_table_applies_and_doubled_for_legacy_restoration():
    old = calculate_annuity_schedule(date(2020, 1, 10), date(2018, 1, 5), 3, as_of=date(2023, 1, 1), claims_count=5)
    assert old["schedule"][0]["fee_krw"] is None and "종전 금액" in old["schedule"][0]["fee_note"]
    legacy = calculate_annuity_schedule(date(2023, 2, 1), date(2021, 1, 5), 3, as_of=date(2026, 9, 1), claims_count=10, fee_category="sme")
    assert legacy["schedule"][0]["restoration_fee_krw"] == 472_000


def test_portfolio_separates_exempt_patents_and_totals_fees():
    base = dict(registration_date=REG, application_date=APP)
    r = check_portfolio_annuities([
        PortfolioPatent(patent_id="A", paid_through_year=3, claims_count=8, ownership="other", **base),
        PortfolioPatent(patent_id="B", ownership="state", **base),
    ], as_of=date(2026, 12, 22))
    assert r["summary"] == {"임박": 1, "특허료 면제": 1} and "196,000원" in r["conclusion"] and "assumptions" not in r


# ---------------------------------------------------------------- 계약서 표기
@pytest.mark.parametrize("text,amounts", [
    ("금 삼백만원", [3_000_000]), ("일금 일천오백만 원정(₩15,000,000)", [15_000_000, 15_000_000]), ("₩2,000,000", [2_000_000]),
    ("일금 이백오십만원", [2_500_000]), ("일억이천만원", [120_000_000]), ("300만 원", [3_000_000]), ("₩3,000,000원", [3_000_000]),
    ("회원 및 직원", []), ("지원금은 별도로 정한다", []),
])
def test_amount_notations(text, amounts):
    assert _amounts(text) == amounts


@pytest.mark.parametrize("text,months", [
    ("2027년 1월 1일부터 2029년 12월 31일까지", 36), ("2027. 1. 1.부터 2031. 12. 31.까지", 60), ("2027-01-01 ~ 2030-01-01", 36),
    ("2027.03.15 ~ 2030.03.14", 36), ("2027-01-01 ~ 2030-01-02", 37),
    ("2024년 2월 29일부터 2027년 2월 28일까지", 36),
])
def test_date_range_contract_period(text, months):
    assert _period_months(text) == [months]


def test_korean_duration_words():
    assert _durations_months("계약 체결일로부터 삼년으로 한다") == [36]
    assert _durations_months("사업연도 및 매년 정산") == []
    assert _durations_days("계약일부터 육십일 이내") == [60]


def test_contract_review_reads_korean_amount_and_dates():
    text = "제2조(계약기간) 계약기간은 2027년 1월 1일부터 2031년 12월 31일까지로 한다.\n제3조(최소실시료) 최소실시료 금 이백만원을 계약일부터 60일 이내에 납부한다."
    items = {c["item"]: c for c in review_licensing_contract(text, "exclusive", "national")["checklist"]}
    royalty = next(c for k, c in items.items() if k.startswith("전용실시 최소실시료"))
    term = next(c for k, c in items.items() if k.startswith("계약기간"))
    assert royalty["status"] == "FAIL" and "2,000,000원" in royalty["comment"]
    assert term["status"] == "REVIEW" and "5년" in term["comment"]
