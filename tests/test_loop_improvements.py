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


# ---------------------------------------------------------------- 공보 분해·구성요소 대조·법령명
GAZETTE_WITH_PAGE_BREAK = """(12) 등록특허공보(B1)
(11) 등록번호 10-2061234
(24) 등록일자 2019년12월24일
(21) 출원번호 10-2018-0012345
(22) 출원일자 2018년01월31일
(73) 특허권자
대한민국
(54) 발명의 명칭 굳지 않는 떡의
제조방법
(57) 요 약
본 발명은 떡에 관한 것이다.
청구범위
청구항 1
쌀을 침지하는 단계; 및 증자하는 단계를 포함하는 떡의 제조방법.
청구항 2
삭제
청구항 3
제1항에 있어서, 침지는 12시간인 방법.
- 2 -
등록특허 10-2061234
청구항 4
제1항의 방법으로 제조된 떡.
"""


def test_gazette_page_breaks_multiline_title_and_dates():
    from patent_law_mcp.tools.document_parser import parse_raw_patent_text

    r = parse_raw_patent_text(GAZETTE_WITH_PAGE_BREAK)
    assert r["title"] == "굳지 않는 떡의 제조방법"
    assert r["claims"][2] == "제1항에 있어서, 침지는 12시간인 방법."
    assert (r["application_date"], r["registration_date"]) == ("2018-01-31", "2019-12-24")
    assert (r["claims_count"], r["active_claims_count"]) == (4, 3)
    missing = parse_raw_patent_text(GAZETTE_WITH_PAGE_BREAK.replace("청구항 2\n삭제\n", ""))
    assert any("이어지지 않습니다" in w for w in missing["warnings"])


@pytest.mark.parametrize("claim, elements, subject", [
    ("쌀가루 50 내지 60 중량%, 물 30 중량%, 및 당 10 중량%를 포함하는 떡 조성물", ["쌀가루 50 내지 60 중량%", "물 30 중량%", "당 10 중량%"], "떡 조성물"),
    ("이송부와, 촬영부와, 제어부로 구성되는 선별 장치", ["이송부", "촬영부", "제어부"], "선별 장치"),
    ("흑미 추출물을 유효성분으로 함유하는 항산화용 조성물", ["흑미 추출물"], "항산화용 조성물"),
    ("프레임; 상기 프레임에 설치된 모터;를 구비하고, 상기 모터는 벨트를 구동하는 것을 특징으로 하는 장치",
     ["프레임", "상기 프레임에 설치된 모터", "[특징부] 상기 모터는 벨트를 구동하는"], "장치"),
    # 나열이 아닌 쉼표는 나누지 않는다
    ("쌀을 침지하고, 증자하며, 냉각하는 단계를 포함하는 방법", ["쌀을 침지하고, 증자하며, 냉각하는 단계"], "방법"),
    ("상기 본체는, 모터 및 벨트를 포함하는 장치", ["상기 본체는, 모터 및 벨트"], "장치"),
])
def test_claim_elements_without_semicolons(claim, elements, subject):
    from patent_law_mcp.tools.claim_utils import split_claim_elements

    assert split_claim_elements(claim) == (elements, subject)


def test_single_syllable_ingredient_keywords():
    from patent_law_mcp.tools.claims_practice import _keywords, _present

    assert _keywords("쌀을 침지하는 단계") == ["쌀", "침지"]
    assert "마" not in _keywords("마을을 표시하는 화면") and "마" not in _keywords("마을 표시")
    assert _present("물", "이 물건은 가열한다") == "absent"
    assert _present("물", "반죽에 물을 넣는다") == "present"


def test_law_abbreviation_and_paragraph_input():
    from patent_law_mcp.tools.law_lookup import _normalize_law_name, article_code

    assert _normalize_law_name("국가계약법 시행령") == "국가를 당사자로 하는 계약에 관한 법률 시행령"
    assert _normalize_law_name("「특허법」") == "특허법"
    assert article_code("제83조 제1항 제1호") == "008300"
    assert article_code("제15조의2제1항") == "001502"
    with pytest.raises(ValueError):
        article_code("제83조부터 제85조")


# ---------------------------------------------------------------- 신고·승계 기한, 계약 종료일
def test_disclosure_schedule_from_dates(monkeypatch):
    from patent_law_mcp.tools import employee_invention_practice as eip

    monkeypatch.setattr(eip, "today_kst", lambda: date(2026, 12, 22))
    r = eip.process_invention_disclosure("발명", ["A"], is_within_official_duties=True, profile="national",
                                         report_date=date(2026, 10, 31), prior_publication_date=date(2026, 3, 2))
    by = {row["item"]: row["deadline"] for row in r["schedule"]}
    assert by == {"승계 여부 통지": "2027-02-28", "공지예외 주장 출원": "2027-03-02"}
    assert "2027-03-02" in r["conclusion"] and "missing_fields" not in r
    late = eip.process_invention_disclosure("발명", ["A"], profile="private_company", prior_publication_date=date(2025, 1, 2))
    assert "이미 지났습니다" in late["conclusion"]
    assert "schedule" not in eip.process_invention_disclosure("발명", ["A"], profile="national")
    with pytest.raises(ValueError, match="오늘"):
        eip.process_invention_disclosure("발명", ["A"], report_date=date(2027, 1, 1))
    with pytest.raises(ValueError, match="공개일"):
        eip.process_invention_disclosure("발명", ["A"], has_prior_publication=False, prior_publication_date=date(2026, 1, 1))


def test_contract_end_date_counts_start_day():
    from patent_law_mcp.tools.national_disposal import plan_national_disposal

    term = plan_national_disposal("exclusive", contract_start_date=date(2027, 1, 1))["contract_term"]
    assert (term["latest_end_date"], term["recommended_end_date"]) == ("2030-01-01", "2029-12-31")
    capped = plan_national_disposal("exclusive", contract_start_date=date(2027, 1, 1), patent_expiry_date=date(2028, 6, 1))
    assert capped["contract_term"]["recommended_end_date"] == "2028-06-01"


def test_free_license_and_renewal_accept_dates(monkeypatch):
    from patent_law_mcp.tools import employee_invention_practice as eip

    monkeypatch.setattr(eip, "today_kst", lambda: date(2026, 12, 22))
    ok = eip.evaluate_unutilized_free_license(registration_date=date(2023, 12, 21), has_prior_license=False, has_joint_patentee=False)
    assert ok["decision"] == "적격"
    early = eip.evaluate_unutilized_free_license(registration_date=date(2023, 12, 22))
    assert early["decision"] == "부적격" and "2026-12-23" in early["conclusion"]
    with pytest.raises(ValueError, match="다릅니다"):
        eip.evaluate_unutilized_free_license(5, registration_date=date(2023, 12, 22))
    with pytest.raises(ValueError, match="registration_date"):
        eip.evaluate_unutilized_free_license()

    r = eip.evaluate_exclusive_renewal(1, 2, contract_end_date=date(2027, 3, 2), has_commercialization_record_or_effort=True)
    assert r["apply_by"] == "2027-01-29"  # 30일 전은 1월 31일(일) → 앞선 업무일
    assert "2027-01-29" in r["conclusion"]
    late = eip.evaluate_exclusive_renewal(1, 2, contract_end_date=date(2027, 1, 10))
    assert late["decision"] == "부적격"
    with pytest.raises(ValueError, match="contract_end_date"):
        eip.evaluate_exclusive_renewal(1, 2)


@pytest.mark.parametrize("term, status", [("1개월 이내", "PASS"), ("2개월 이내", "REVIEW"), ("3개월 이내", "FAIL"), ("60일 이내", "PASS")])
def test_minimum_royalty_deadline_in_months(term, status):
    from patent_law_mcp.tools.contract_practice import review_licensing_contract

    text = f"제3조(최소실시료) 을은 최소실시료 3,000,000원을 계약체결일로부터 {term}에 납부한다."
    item = next(c for c in review_licensing_contract(text, profile="national")["checklist"] if "최소실시료" in c["item"])
    assert item["status"] == status


# ---------------------------------------------------------------- 법령 점검 동시 조회
def test_legal_check_runs_concurrently_and_keeps_order_and_budget():
    import time

    from patent_law_mcp import legal_sources as ls
    from patent_law_mcp.config import remaining_budget, request_deadline

    seen = []

    def slow(source):
        seen.append(remaining_budget())
        time.sleep(0.2)
        if source["id"] == "notice":
            raise ls.LawSourceError("고시 화면 오류")
        base = ls.load_baseline()["sources"][source["id"]]
        return {"seq": base["seq"], "effective_date": ""}, {k: v["text"] for k, v in base["articles"].items()}

    sources = ls.load_sources()
    start = time.monotonic()
    token = request_deadline.set(start + 50)
    try:
        r = ls.check_sources(fetch=slow)
    finally:
        request_deadline.reset(token)
    assert time.monotonic() - start < 0.2 * len(sources) * 0.6
    assert r["unchanged"] == [s["name"] for s in sources if s["id"] != "notice"]
    assert [e["id"] for e in r["errors"]] == ["notice"]
    assert len(seen) == len(sources) and all(b is not None and b <= 50 for b in seen)  # 요청 시간 한도가 작업 스레드에도 전달됨


@pytest.mark.parametrize("applicants, expected", [
    (["대한민국"], 'ownership="state"'), (["대한민국(농촌진흥청장)"], 'ownership="state"'),
    (["대한민국", "주식회사 가나"], 'ownership="joint_with_state"'), (["주식회사 가나"], None), (["대한민국상사"], None),
])
def test_rights_status_hints_state_ownership(monkeypatch, applicants, expected):
    from patent_law_mcp.tools import deadlines, kipris_connector

    monkeypatch.setattr(kipris_connector, "fetch_patent_smart", lambda *a, **k: {
        "found": True, "title": "떡", "applicant": ", ".join(applicants), "applicants": applicants,
        "application_date": "2015-01-05", "register_date": "2017-03-02", "claims": ["떡"],
    })
    r = deadlines.check_patent_rights_status("10-1099619", paid_through_year=9)
    assert (expected in r["conclusion"]) if expected else ("ownership_hint" not in r)
    if expected:  # 원부로 확인한 값을 주면 더는 안내하지 않는다
        assert "ownership_hint" not in deadlines.check_patent_rights_status("10-1099619", paid_through_year=9, ownership="other")


def test_dispute_filing_deadline(monkeypatch):
    from patent_law_mcp.tools import national_disposal as nd

    monkeypatch.setattr(nd, "today_kst", lambda: date(2026, 12, 22))
    r = nd.guide_national_dispute("trial", True, date(2026, 12, 3))
    assert (r["filing_deadline"]["nominal_end"], r["filing_deadline"]["deadline"]) == ("2027-01-02", "2027-01-04")  # 토요일 → 월요일
    assert "2027-01-04" in r["conclusion"]
    assert "지났습니다" in nd.guide_national_dispute("trial", True, date(2026, 11, 2))["conclusion"]
    assert "filing_deadline" not in nd.guide_national_dispute("trial", True)
    with pytest.raises(ValueError, match="trial_lost"):
        nd.guide_national_dispute("litigation", decision_served_date=date(2026, 12, 1))


# ---------------------------------------------------------------- 도구 인자 설명
def test_every_tool_argument_is_described():
    """docstring의 Args 설명이 클라이언트가 보는 입력 스키마에 들어간다."""
    import asyncio

    from patent_law_mcp.server import mcp

    tools = {t.name: t.inputSchema["properties"] for t in asyncio.run(mcp.list_tools())}
    missing = [f"{name}.{arg}" for name, props in tools.items() for arg, spec in props.items() if not spec.get("description")]
    assert missing == []
    disposal = tools["plan_national_disposal"]
    assert "4. 그 밖에 지식재산처장이" in disposal["free_ground"]["description"]
    assert "7. 2회 이상 유찰" in disposal["private_contract_exception"]["description"]


@pytest.mark.parametrize("text", ["2020.03.01", "20200301", "2020년 3월 1일", "2020-3-1", "2020-03-01(일)", "2020. 3. 1.", 20200301])
def test_tools_accept_korean_date_notation(text):
    import asyncio
    import json

    from patent_law_mcp.server import mcp

    r = asyncio.run(mcp.call_tool("calculate_patent_deadline", {"base_date": text, "days": 30, "extra_holidays": ["2026.01.02"]}))
    content = r[0] if isinstance(r, tuple) else r
    assert json.loads(content[0].text)["base_date"] == "2020-03-01"


@pytest.mark.parametrize("bad", ["2026.02.30", "26.03.01", "03/01/2026", 1700000000])
def test_ambiguous_or_impossible_dates_are_rejected(bad):
    import asyncio

    from patent_law_mcp.server import mcp

    with pytest.raises(Exception):
        asyncio.run(mcp.call_tool("calculate_patent_deadline", {"base_date": bad, "days": 30}))


def test_contract_review_reads_cancellation_and_sales_performance_wording():
    """'해제'·'판매실적'으로 쓴 조항도 인식하고, 계약서 필수 기재사항(시행규칙 제9조 제2항)을 점검한다."""
    from patent_law_mcp.tools.contract_practice import review_licensing_contract

    text = """제1조(목적) 갑은 특허 제10-1099619호의 통상실시권을 을에게 허락한다.
제2조(실시기간) 실시기간은 계약체결일로부터 3년간으로 한다.
제3조(실시료) 을은 제품 판매금액의 3%를 실시료로 납부한다. 을은 매년 1월 31일까지 전년도 판매실적을 갑에게 보고하여야 한다.
제4조(실시범위) 을은 대한민국 내에서 떡류 제조에 한하여 실시한다.
제5조(양도금지) 을은 갑의 서면 동의 없이 실시권을 제3자에게 양도할 수 없다.
제6조(해제) 갑은 을이 정당한 이유 없이 2년 이상 실시하지 않은 경우 계약을 해제할 수 있다."""
    r = review_licensing_contract(text, "non_exclusive", "national")
    assert {c["status"] for c in r["checklist"]} == {"PASS"}
    barred = review_licensing_contract(text.replace("해제할 수 있다", "해제할 수 없다"), "non_exclusive", "national")
    assert any(c["status"] == "REVIEW" and "불실시" in c["item"] for c in barred["checklist"])
    unnamed = review_licensing_contract(text.replace("제10-1099619호", ""), "non_exclusive", "national")
    assert any(c["status"] == "WARNING" and "특허번호" in c["comment"] for c in unnamed["checklist"])


# ---------------------------------------------------------------- 권리범위 대조: 수치한정
@pytest.mark.parametrize("claim, spec, expected", [
    ("0.15~1.0 중량%의 밀가루를 첨가", "밀가루 2 중량%를 첨가", ["범위 밖"]),
    ("0.15~1.0 중량%의 밀가루를 첨가", "밀가루를 0.5% 첨가", ["범위 안"]),
    ("쌀가루 50 내지 60 중량%, 물 30 중량% 이하", "쌀가루 55%, 물 35%", ["범위 안", "범위 밖"]),
    ("침지는 12시간 이상", "침지 600분", ["범위 밖"]),
    ("밀가루를 1 중량% 미만", "밀가루 1 중량%", ["범위 밖"]),
    ("0.15~1.0 중량%의 밀가루를 첨가", "소금 2 중량%를 첨가", ["제품 수치 미확인"]),  # 대상이 다르면 비교하지 않음
    ("상기 단계는 50~80℃에서 수행", "60℃에서 수행", ["제품 수치 미확인"]),
    ("제1항 내지 제3항 중 3분의 1 이상, 10 분말", "", []),
    ("5 mg 이상의 분말", "", []),
])
def test_numeric_limits_are_compared_only_when_identified(claim, spec, expected):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    assert [x["result"] for x in compare_limits(claim, spec)] == expected


def test_scope_match_flags_out_of_range_value():
    from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match

    claim = "곡물을 분쇄하는 단계; 및 0.15~1.0 중량%의 밀가루를 첨가하고 펀칭하는 단계를 포함하는 떡의 제조방법."
    out = verify_tech_transfer_scope_match(claim, "곡물을 분쇄하고 밀가루 2 중량%를 첨가하고 펀칭한다")
    assert out["matched_elements"] == "1/2" and "벗어난" in out["licensing_necessity_evaluation"]
    ok = verify_tech_transfer_scope_match(claim, "곡물을 분쇄하고 밀가루 0.5 중량%를 첨가하고 펀칭한다")
    assert ok["matched_elements"] == "2/2"


@pytest.mark.parametrize("text, kind, display", [
    ("공개번호 10-2011-0091428", "publication", "10-2011-0091428"),
    ("공개특허 10-2011-0091428", "publication", "10-2011-0091428"),
    ("출원번호 10-2010-0123901", "application", "10-2010-0123901"),
    ("10-2010-0123901", "application", "10-2010-0123901"),
    ("등록번호 10-1099619-0000", "registration", "10-1099619"),
    ("10-1099619-0000", "registration", "10-1099619"),
    ("１０-1099619", "registration", "10-1099619"),
])
def test_number_label_decides_kind(text, kind, display):
    from patent_law_mcp.tools.kipris_connector import parse_kr_patent_number

    n = parse_kr_patent_number(text)
    assert (n.kind, n.display) == (kind, display)
    # 호출자가 종류를 직접 지정하면 그 값이 우선
    assert parse_kr_patent_number("공개번호 10-2011-0091428", "application").kind == "application"


def test_bid_notice_already_past_suggests_new_bid_date(monkeypatch):
    from patent_law_mcp.tools import national_disposal as nd

    monkeypatch.setattr(nd, "today_kst", lambda: date(2026, 12, 22))
    late = nd.plan_national_disposal("exclusive", bid_date=date(2026, 12, 30))
    assert late["bid_notice"]["earliest_feasible_bid_date"] == "2027-01-22"  # 공고일 다음 날부터 만 30일
    assert "입찰일을 늦춰야" in late["conclusion"] and "하면 안전" not in late["conclusion"]
    ok = nd.plan_national_disposal("exclusive", bid_date=date(2027, 1, 22))
    assert "earliest_feasible_bid_date" not in ok["bid_notice"] and "2026-12-22" in ok["conclusion"]


def test_lapsed_annuity_conclusion_is_plain():
    from patent_law_mcp.tools.deadlines import calculate_annuity_schedule

    r = calculate_annuity_schedule(date(2022, 3, 2), date(2020, 1, 5), 3, as_of=date(2026, 2, 2), ownership="other")
    assert r["conclusion"].startswith("4년차분을") and "소멸했을 가능성" in r["conclusion"] and "정당한 사유" in r["conclusion"]


def test_commercialization_checks_quotes_against_source():
    from patent_law_mcp.tools.commercialization import ChecklistHit, evaluate_patent_commercialization

    source = "본 발명의 떡은 기존의 떡에 비해 저장기간이 연장되어 장기 유통이 가능하다. 실험예 1에서 경도를 측정하였다."

    def run(quote, **kw):
        return evaluate_patent_commercialization("10-1", [ChecklistHit(id="T-A1", evidence=quote)], trl=5, **kw)

    ok = run("저장기간이 연장되어 … 경도를 측정하였다", source_text=source)
    assert "모두 원문에서 확인" in ok["evidence_status"] and "unmatched_evidence" not in ok
    fake = run("매출이 300% 증가하였다", source_text=source)
    assert fake["unmatched_evidence"] == ["T-A1"] and "잠정치" in fake["report_markdown"]
    assert fake["total_score"] == ok["total_score"]  # 대조 결과는 표시만 하고 점수 규칙은 바꾸지 않는다
    assert "대조 전" in run("매출이 300% 증가하였다")["evidence_status"]


@pytest.mark.parametrize("claim, elements", [
    ("쌀, 보리 및 밀로 이루어진 군으로부터 선택되는 하나 이상을 포함하는 조성물", ["쌀, 보리 및 밀로 이루어진 군으로부터 선택되는 하나 이상"]),
    ("쌀가루, 찹쌀가루 또는 이들의 혼합물을 포함하는 떡", ["쌀가루, 찹쌀가루 또는 이들의 혼합물"]),
    ("흑미를 에탄올, 메탄올 및 물 중에서 선택된 용매로 추출하는 단계를 포함하는 방법", ["흑미를 에탄올, 메탄올 및 물 중에서 선택된 용매로 추출하는 단계"]),
    ("쌀, 물, 및 설탕을 포함하는 떡", ["쌀", "물", "설탕"]),
])
def test_alternatives_are_not_split_into_required_elements(claim, elements):
    from patent_law_mcp.tools.claim_utils import split_claim_elements

    assert split_claim_elements(claim)[0] == elements


def test_korean_month_period_and_calendar_day():
    from patent_law_mcp.tools.contract_practice import _durations_days, _durations_months

    assert _durations_months("계약일부터 삼개월 이내") == [3]
    assert _durations_days("삼월 이십일까지") == []


@pytest.mark.parametrize("text, kind, hinted", [
    ("제1조 갑은 을에게 통상실시권을 허락한다.", "exclusive", True),
    ("제1조 갑은 을에게 전용실시권을 설정한다.", "non_exclusive", True),
    ("제1조 갑은 을에게 전용실시권을 설정한다. 을은 갑의 동의 없이 통상실시권을 허락할 수 없다.", "exclusive", False),
    ("제1조 갑은 을에게 통상실시권을 허락한다.", "non_exclusive", False),
    ("기술이전 계약서. 실시료는 100만원으로 한다.", "exclusive", False),
])
def test_contract_review_notes_license_type_mismatch(text, kind, hinted):
    from patent_law_mcp.tools.contract_practice import review_licensing_contract

    r = review_licensing_contract(text, kind)
    assert any("다시 점검" in a for a in r.get("assumptions", [])) is hinted


def test_late_renewal_states_deadline_and_unused_sale_prices_are_flagged(monkeypatch):
    from patent_law_mcp.tools import employee_invention_practice as ei
    from patent_law_mcp.tools.national_disposal import calculate_royalty_estimate

    monkeypatch.setattr(ei, "today_kst", lambda: date(2026, 12, 22))
    r = ei.evaluate_exclusive_renewal(10**7, 10**8, contract_end_date=date(2027, 1, 5), revenue_insufficient_for_period=True)
    assert "2026-12-04" in r["conclusion"] and "이미 신청했다면" in r["conclusion"]
    sale = calculate_royalty_estimate([10000], 0.2, [1000], purpose="sale", comparable_sale_prices_krw=[3_000_000])
    assert any("매매실례가격은 쓰지 않았습니다" in w for w in sale["warnings"])


@pytest.mark.parametrize("summary, expected", [
    ("저장기간이 두 배로 늘어난다.", ["두 배"]),
    ("비용이 절반으로 줄고 매출 10억원 증가가 예상된다.", ["절반", "10억원"]),
    ("경도가 약 30퍼센트 감소했다.", None),  # 원문에 30%가 있음
    ("생산비가 45퍼센트 줄었다.", ["45퍼센트"]),
    ("원료 300원료와 수 배추를 쓴다.", None),
])
def test_grounding_reports_word_figures_it_cannot_fix(summary, expected):
    from patent_law_mcp.tools.grounding import ground_summary_figures

    r = ground_summary_figures(summary, "실시예의 떡은 경도가 비교예보다 30% 감소하였다.")
    assert r.get("needs_manual_check") == expected


# ---------------------------------------------------------------- 독립 검토에서 재현된 오류
@pytest.mark.parametrize("clause", [
    "최소실시료(단위: 천원)는 5,000천원으로 하고 계약일부터 60일 이내에 납부한다.",
    "최소실시료는 만 원 단위로 산정한 금 5,000,000원으로 하고 계약일부터 60일 이내에 납부한다.",
    "최소실시료는 이 원칙에 따라 금 5,000,000원으로 하고 계약일부터 60일 이내에 납부한다.",
    "최소실시료는 금오백만원정으로 하고 계약일부터 60일 이내에 납부한다.",
])
def test_unit_words_are_not_amounts(clause):
    from patent_law_mcp.tools.contract_practice import review_licensing_contract

    assert review_licensing_contract(clause, "exclusive", "national")["checklist"][0]["status"] == "PASS"


def test_patent_term_is_not_contract_term():
    from patent_law_mcp.tools.contract_practice import review_licensing_contract

    text = "제1조 계약기간은 2027년 1월 1일부터 2029년 12월 31일까지로 하며, 특허권의 존속기간(2020년 1월 1일부터 2040년 1월 1일까지)을 넘지 못한다."
    item = next(c for c in review_licensing_contract(text, "exclusive", "national")["checklist"] if c["item"].startswith("계약기간"))
    assert item["status"] == "PASS" and "3년" in item["comment"]


@pytest.mark.parametrize("claim, spec, expected", [
    ("8 내지 20 중량%의 밀가루", "5~15 중량%의 밀가루", "일부만 범위 안"),
    ("8 내지 20 중량%의 밀가루", "15~25 중량%의 밀가루", "일부만 범위 안"),
    ("15 내지 20 중량%의 밀가루", "10~30 중량%의 밀가루", "일부만 범위 안"),
    ("15 내지 20 중량%의 밀가루", "16~18 중량%의 밀가루", "범위 안"),
    ("15 내지 20 중량%의 밀가루", "21~30 중량%의 밀가루", "범위 밖"),
    ("밀가루 10 내지 20 중량%", "밀가루 5 중량% 이상", "일부만 범위 안"),
    ("-20℃ 이하의 냉동고", "-30℃의 냉동고", "범위 안"),
    ("-20℃ 이하의 냉동고", "영하 10℃의 냉동고", "범위 밖"),
    ("-20~-10℃의 냉동고", "-15℃의 냉동고", "범위 안"),
    ("50~80℃의 오븐", "60±5℃의 오븐", "범위 안"),
    ("50~80℃의 오븐", "78±5℃의 오븐", "일부만 범위 안"),
])
def test_product_ranges_and_negative_temperatures(claim, spec, expected):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    assert [x["result"] for x in compare_limits(claim, spec)] == [expected]


@pytest.mark.parametrize("claim, elements", [
    ("사과, 배 및 감초를 포함하는 음료", ["사과", "배", "감초"]),
    ("이송부와, 촬영부와, 제어부를 포함하는 장치", ["이송부", "촬영부", "제어부"]),
    ("본체, 온도 및 습도를 측정하는 센서를 포함하는 장치", ["본체", "온도 및 습도를 측정하는 센서"]),
    ("쌀을 세척한 후, 10℃에서 건조하는 단계 및 분쇄하는 단계를 포함하는 제조방법", ["쌀을 세척한 후, 10℃에서 건조하는 단계 및 분쇄하는 단계"]),
    ("축이 회전할 수 있도록, 베어링 및 모터를 포함하는 장치", ["축이 회전할 수 있도록, 베어링 및 모터"]),
])
def test_list_split_does_not_invent_elements(claim, elements):
    from patent_law_mcp.tools.claim_utils import split_claim_elements

    assert split_claim_elements(claim)[0] == elements


def test_single_syllable_elements_are_matched():
    from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match

    assert verify_tech_transfer_scope_match("사과, 배 및 감초를 포함하는 음료", "사과와 배와 감초를 넣은 음료")["matched_elements"] == "3/3"


def test_cited_patent_is_not_taken_as_own_registration_number():
    from patent_law_mcp.tools.document_parser import parse_raw_patent_text

    cited = "공개특허공보(A)\n(11) 공개번호 10-2019-0092345\n(21) 출원번호 10-2018-0012345\n(54) 발명의 명칭 떡\n선행기술문헌\n특허문헌\n등록특허 10-1234567\n청구항 1\n쌀을 포함하는 떡."
    assert parse_raw_patent_text(cited)["register_number"] == ""
    spec = "【발명의 명칭】 떡\n【특허문헌】\n등록특허 10-1234567\n【청구항 1】\n쌀을 포함하는 떡."
    assert parse_raw_patent_text(spec)["register_number"] == ""


def test_quote_check_keeps_decimal_point_and_number_boundary():
    from patent_law_mcp.tools.commercialization import _missing_quotes

    source = "본 발명은 수율 3.5% 향상 효과가 있다."
    assert _missing_quotes({"a": "수율 35% 향상", "b": "5% 향상", "c": "“수율 3.5% 향상”"}, source) == ["a", "b"]


def test_application_publication_number_label():
    from patent_law_mcp.tools.kipris_connector import parse_kr_patent_number

    assert parse_kr_patent_number("출원공개번호 10-2011-0091428").kind == "publication"


# 실제 등록특허 10-1432584 청구항 1 (농촌진흥청 공동): 공정 조건은 원료가 아니라 공정에 붙는다
DEODEOK = (
    "더덕을 85~95℃에서 100~140분 동안 열처리하여 증숙하는 단계; 55~65℃에서 20~30시간 동안 열수 추출하여 더덕 추출물을 수득하는 단계; "
    "증숙 및 열수추출한 더덕을 55~65℃에서 30~40시간 동안 건조하는 단계; 및 건조한 더덕의 분쇄물 중량에 대해 7 ~ 10배(w/w)의 증류수를 가하고 "
    "발효 균주를 접종하여 35~37℃에서 7~10일간 혐기적 조건으로 발효시키는 단계를 포함하는, 폴리페놀의 함량이 증가된 더덕의 제조방법."
)


def test_process_conditions_of_real_claim():
    from patent_law_mcp.tools.claim_utils import split_claim_elements
    from patent_law_mcp.tools.numeric_limits import compare_limits

    elements, subject = split_claim_elements(DEODEOK)
    assert len(elements) == 4 and subject == "폴리페놀의 함량이 증가된 더덕의 제조방법"
    spec = "더덕을 90℃에서 2시간 증숙하고, 60℃에서 24시간 열수 추출한 뒤 60℃에서 20시간 건조하고 유산균을 접종하여 40℃에서 3일간 발효한다."
    results = [x["result"] for e in elements for x in compare_limits(e, spec)]
    assert results == ["범위 안"] * 5 + ["범위 밖"] * 3  # 건조 시간, 발효 온도, 발효 기간


@pytest.mark.parametrize("claim, elements, subject", [
    ("선별 장치(100)로서, 카메라를 갖는 촬영부; 및 제어부;를 포함하는 선별 장치.", ["카메라를 갖는 촬영부", "제어부"], "선별 장치"),
    ("관리 서버에 있어서, 저장부; 및 판단부를 포함하고, 상기 서버는, 상기 단말에 정보를 제공하는 농산물 관리 서버.",
     ["저장부", "판단부", "[특징부] 상기 서버는, 상기 단말에 정보를 제공하는"], "농산물 관리 서버"),
    ("이투린 A;와 펜기신 중 하나 이상의 화합물;의 합제를 유효성분으로 함유하는 방제용 조성물.",
     ["이투린 A;와 펜기신 중 하나 이상의 화합물;의 합제"], "방제용 조성물"),
])
def test_real_claim_forms(claim, elements, subject):
    from patent_law_mcp.tools.claim_utils import split_claim_elements

    assert split_claim_elements(claim) == (elements, subject)


def test_history_gives_register_number_and_transfers(monkeypatch):
    """KR20190050037A 실제 이력: 공개번호로 조회해도 등록번호와 권리 이전을 알 수 있다."""
    from patent_law_mcp.tools import deadlines, kipris_connector

    events = [
        {"date": "2019-05-10", "title": "Publication of KR20190050037A", "type": "publication"},
        {"date": "2019-08-20", "title": "Application granted", "type": "granted"},
        {"date": "2019-08-20", "title": "Publication of KR102012416B1", "type": "publication"},
        {"date": "2024-07-31", "title": "Assigned to 대한민국(관리청: 특허청장, 승계청: 농촌진흥청장)", "type": "reassignment"},
    ]
    facts = kipris_connector.history_facts(events)
    assert facts["register_number"] == "10-2012416" and facts["publication_number"] == "10-2019-0050037"
    assert facts["transfers"][0]["date"] == "2024-07-31" and kipris_connector.history_facts([]) == {}
    monkeypatch.setattr(kipris_connector, "fetch_patent_smart", lambda *a, **k: {
        "found": True, "title": "항균성 조성물", "applicants": ["전북대학교산학협력단", "대한민국(농촌진흥청장)"], "applicant": "",
        "application_number": "10-2017-0145125", "application_date": "2017-11-02", "register_number": "", "events": events, "source": "t",
    })
    r = deadlines.check_patent_rights_status("KR20190050037A")
    assert "10-2012416" in r["conclusion"] and "이전된 이력" in r["conclusion"]


def test_scope_match_warns_on_dependent_claim():
    from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match

    dep = verify_tech_transfer_scope_match("제1항에 있어서, 상기 펀칭 단계는 50~80℃에서 수행되는 제조방법.", "떡을 펀칭한다")
    assert "종속항" in dep["warnings"][0] and "독립항부터" in dep["licensing_necessity_evaluation"]
    assert "warnings" not in verify_tech_transfer_scope_match(DEODEOK, "더덕을 증숙한다")


def test_free_invention_answer_keeps_deadlines():
    """직무 범위 밖이라고 봐도 통지 기한과 공지예외 출원 기한은 발명자에게 그대로 중요하다."""
    from patent_law_mcp.tools.employee_invention_practice import process_invention_disclosure

    r = process_invention_disclosure("방법", ["가"], is_within_official_duties=False, profile="national",
                                     report_date=date(2026, 1, 5), prior_publication_date=date(2026, 1, 2))
    assert [row["item"] for row in r["schedule"]] == ["승계 여부 통지", "공지예외 주장 출원"] and "2026-05-05" in str(r["schedule"])
    assert "통지 기한" in r["conclusion"]


def test_free_license_rejection_gives_every_reason():
    from patent_law_mcp.tools.employee_invention_practice import evaluate_unutilized_free_license

    both = evaluate_unutilized_free_license(1, has_prior_license=True)["reason"]
    assert "못 미칩니다" in both and "실시(계약) 이력" in both
    assert "못 미칩니다" not in evaluate_unutilized_free_license(5, has_prior_license=True)["reason"]


@pytest.mark.parametrize("given,digits,kinds", [
    ("US 5,123,456", "5123456", ("A",)), ("US6167569", "6167569", ("B2", "B1")), ("US 5,123,456 B1", "5123456", ("B1",)),
    ("WO 99/12345", "1999012345", ("A1", "A2", "A3")), ("WO 03/012345 A2", "2003012345", ("A2",)),
])
def test_old_us_and_wo_numbers(given, digits, kinds):
    from patent_law_mcp.tools.foreign_patents import parse_foreign_number

    n = parse_foreign_number(given)
    assert (n.digits, n.kinds) == (digits, kinds)


def test_divisional_gazette_reads_original_application():
    """분할출원 공보: 존속기간은 원출원일부터 센다 (특허법 제52조 제2항)."""
    from patent_law_mcp.tools.document_parser import parse_raw_patent_text

    text = """(11) 등록번호 10-1234567
(21) 출원번호 10-2015-0012345(분할)
(22) 출원일자 2015년01월26일
(62) 원출원 특허 10-2012-0054321
원출원일자 2012년05월22일
(54) 발명의 명칭 선별 장치
(57) 요 약
선별 장치에 관한 것이다.
청구범위
청구항 1
센서와 모터를 포함하는 선별 장치.
청구항 2
제1항에 있어서, 상기 센서는 카메라인 선별 장치.
"""
    r = parse_raw_patent_text(text)
    assert (r["application_date"], r["original_application_number"], r["original_application_date"]) == ("2015-01-26", "10-2012-0054321", "2012-05-22")
    assert r["application_number"] == "10-2015-0012345" and any("2012-05-22" in w for w in r["warnings"])
    assert "청구항 2개" in r["conclusion"] and "독립항 1" in r["conclusion"]
    plain = parse_raw_patent_text(text.replace("(62) 원출원 특허 10-2012-0054321\n원출원일자 2012년05월22일\n", ""))
    assert "original_application_number" not in plain and not any("분할" in w for w in plain["warnings"])


@pytest.mark.parametrize("anticipated,flagged", [("2030-12-07", False), ("2028-03-02", True)])
def test_expiry_is_cross_checked_with_google(monkeypatch, anticipated, flagged):
    from patent_law_mcp.tools import deadlines, kipris_connector

    monkeypatch.setattr(kipris_connector, "fetch_patent_smart", lambda *a, **k: {
        "found": True, "title": "떡", "applicants": ["대한민국"], "applicant": "대한민국", "application_date": "2010-12-07",
        "register_number": "10-1099619", "events": [{"date": anticipated, "title": "Anticipated expiration", "type": "legal-status"}],
    })
    r = deadlines.check_patent_rights_status("10-1099619", as_of=date(2026, 1, 5))
    assert ("expiry_check" in r) is flagged and ("원출원일" in r["conclusion"]) is flagged


def test_royalty_warns_when_years_exceed_contract_limit():
    from patent_law_mcp.tools.national_disposal import calculate_royalty_estimate

    r = calculate_royalty_estimate([10_000], 0.3, [1000] * 5)
    assert r["estimated_price_krw"] == 450_000 and "3년 이내" in r["conclusion"] and any("5년치" in w for w in r["warnings"])
    assert "3년 이내" not in calculate_royalty_estimate([10_000], 0.3, [1000] * 3)["conclusion"]
    assert "3년 이내" not in calculate_royalty_estimate([10_000], 0.3, [1000] * 5, purpose="sale")["conclusion"]


def test_disposal_plan_rejects_expired_patent():
    from patent_law_mcp.tools.national_disposal import plan_national_disposal

    with pytest.raises(ValueError, match="처분할 권리가 없습니다"):
        plan_national_disposal("sale", patent_expiry_date=date(2020, 1, 1))


def _contract_items(text, license_type="non_exclusive"):
    r = review_licensing_contract(text, license_type, profile="national")
    return {c["item"].split("(")[0].strip(): c for c in r["checklist"]}


def test_contract_evidence_is_the_sentence_that_decided_the_status():
    items = _contract_items(
        "제2조(실시권의 범위) 을은 대한민국 내에서 위 특허의 전부를 생산, 사용, 양도할 수 있다.\n"
        "제4조(실시료) 을은 계약제품 순매출액의 3%를 실시료로 납부한다.\n"
        "제5조(보고) 을은 판매실적을 다음 해 1월 31일까지 갑에게 보고한다.\n"
        "제6조 을은 갑의 사전 서면 동의 없이 실시권을 양도하거나 재실시를 허락할 수 없다.\n제7조(계약기간) 계약기간은 3년으로 한다."
    )
    assert items["매출 보고 및 장부 열람권"]["evidence"].startswith("제5조")
    assert items["재실시권"]["status"] == "PASS" and items["재실시권"]["evidence"].startswith("제6조")
    assert items["계약 기간·실시 범위 명시"]["status"] == "PASS"
    waived = _contract_items("실시료는 매출액의 3%로 한다.\n을은 매출을 보고할 의무가 없다.")
    assert waived["매출 보고 및 장부 열람권"]["evidence"] == "을은 매출을 보고할 의무가 없다."


@pytest.mark.parametrize("text,status", [
    ("을은 통상실시권을 허락받아 제품을 생산·판매 및 양도할 수 있다.", "WARNING"),  # 제품 양도는 실시행위 (특허법 제2조)
    ("을은 실시권을 대여 또는 양도할 수 없다.", "PASS"),
    ("을은 실시권을 제3자에게 양도할 수 있다.", "REVIEW"),
])
def test_product_transfer_is_not_license_transfer(text, status):
    assert _contract_items(text)["재실시권"]["status"] == status


def test_typical_exclusive_contract_form_passes():
    """각 호로 나눈 해지 사유, 실시현황 통보, 통상실시권 허락 제한, '기간 : 3년' 표기를 읽는다."""
    from pathlib import Path

    text = (Path(__file__).parent / "fixtures" / "contract_exclusive.txt").read_text(encoding="utf-8")
    items = _contract_items(text, "exclusive")
    assert {c["status"] for c in items.values()} == {"PASS"}, items
    assert "2년 이내에 실시하지" in items["불실시 해지특약"]["evidence"]
    low = _contract_items(text.replace("최소실시료 금 삼백만원(₩3,000,000)", "최소실시료 금 이백만원"), "exclusive")
    assert low["전용실시 최소실시료 3,000,000원 이상·60일 이내 납부"]["status"] == "FAIL"  # 앞의 총 실시료 금액과 섞지 않음
    longer = _contract_items(text.replace("계약체결일로부터 3년", "계약체결일로부터 5년"), "exclusive")
    assert longer["계약기간 3년 이내"]["status"] == "REVIEW"


@pytest.mark.parametrize("text", [
    "을이 전용실시권 설정등록을 하지 못한 경우 비용은 을이 부담한다.",
    "갑은 제3자에게 통상실시권을 허락할 수 없다.",
    "갑의 승인을 받아 을에게 통상실시권을 허락한다.",
])
def test_licensor_duty_is_not_sublicense_limit(text):
    assert _contract_items(text, "exclusive")["재실시권"]["status"] == "WARNING"


def test_contract_reads_common_wordings():
    items = _contract_items(
        "가. 을은 갑의 서면 승낙을 얻어 재실시할 수 있다.\n나. 을은 특허를 전국에서 실시하며 계약기간은 36개월로 한다.\n"
        "다. 을이 2년간 사업을 개시하지 아니하거나 실시를 중단하면 갑은 해지할 수 있다."
    )
    assert items["재실시권"]["status"] == items["계약 기간·실시 범위 명시"]["status"] == items["불실시 해지특약"]["status"] == "PASS"
    late = _contract_items("을이 3년 이상 계속하여 실시하지 아니하면 갑은 해지할 수 있다.")["불실시 해지특약"]
    assert late["status"] == "REVIEW" and "3년" in late["comment"]


# ---------------------------------------------------------------- 두 번째 독립 검토에서 재현된 문제
@pytest.mark.parametrize("claim,spec,result", [
    ("영하 10 내지 20℃에서 냉동하는 단계", "영하 15℃에서 냉동한다", "범위 안"),
    ("영하 40~50℃에서 동결건조하는 단계", "-45℃에서 동결건조한다", "범위 안"),
    ("-10~20℃에서 보관하는 단계", "5℃에서 보관한다", "범위 안"),
    ("90~100℃에서 증숙하는 단계", "60℃에서 건조 후 증숙한다", "제품 수치 미확인"),
    ("90~100℃에서 추출하는 단계", "물을 넣고 추출한 다음 4℃에서 추출물을 보관한다", "제품 수치 미확인"),
    ("60~70℃에서 건조하는 단계", "건조기에 넣어 건조한 후, 5℃에서 건조물을 보관한다", "제품 수치 미확인"),
    ("40~50℃에서 효소 처리하는 단계", "효소를 넣어 처리하고, 121℃에서 살균 처리한다", "제품 수치 미확인"),
    ("40~50℃에서 효소 처리하는 단계", "60℃에서 효소 처리한다", "범위 밖"),
    ("60~70℃에서 건조하는 단계", "1차-65℃에서 건조", "범위 안"),
])
def test_second_review_numeric_limits(claim, spec, result):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    assert [r["result"] for r in compare_limits(claim, spec)] == [result]


@pytest.mark.parametrize("spec", ["시험구별 온도 " + "60℃, 65℃, 70℃, " * 2000, "60℃에서 " * 3000, "1" + " " * 16000, "1" + ",111" * 5000])
def test_numeric_comparison_stays_fast(spec):
    import time

    from patent_law_mcp.tools.numeric_limits import compare_limits

    begin = time.perf_counter()
    compare_limits("60~70℃에서 건조하는 단계", spec)
    assert time.perf_counter() - begin < 3


@pytest.mark.parametrize("citation", [
    "종래 기술은 다음과 같다.\n등록특허 10-1234567\n위 특허는 문제가 있다.\n【특허문헌】\n등록특허 10-1234567\n",
    "【특허문헌】\n등록특허 10-1234567\n- 3 -\n",
])
def test_cited_patent_is_not_own_number(citation):
    from patent_law_mcp.tools.document_parser import parse_raw_patent_text

    text = f"【발명의 명칭】 딸기 재배 장치\n【배경기술】\n{citation}【청구범위】\n【청구항 1】\n센서를 포함하는 장치."
    assert parse_raw_patent_text(text)["register_number"] == ""


def test_missing_ingredient_and_limiting_preamble_are_kept():
    from patent_law_mcp.tools.claim_utils import split_claim_elements

    assert split_claim_elements("톱밥, 미강 및 수분을 흡수하는 제올라이트를 포함하는 버섯 배지.")[0] == ["톱밥", "미강 및 수분을 흡수하는 제올라이트"]
    drone = split_claim_elements("카메라가 장착된 드론에 있어서, 농약 탱크; 및 노즐;을 포함하는 드론.")[0]
    assert drone == ["[전제부] 카메라가 장착된 드론", "농약 탱크", "노즐"]


def test_term_tied_to_patent_life_is_not_read_as_notice_period():
    text = ("제2조(계약기간) 계약기간은 특허권의 존속기간(2026년 1월 1일부터 2040년 12월 31일까지)으로 하며, "
            "만료 3개월 전까지 연장을 신청할 수 있다.")
    item = _contract_items(text, "exclusive")["계약기간 3년 이내"]
    assert item["status"] == "REVIEW" and "15년" in item["comment"]


@pytest.mark.parametrize("evidence,source,missing", [
    ("30% 이상 절감된다", "[0035] 30% 이상 절감된다.", False), ("30℃에서 배양", "온도 10, 20, 30℃에서 배양하였다", False),
    ("5배 증가", "표 2\n5배 증가", False), ("1,000 kg 처리", "1000kg 처리", False), ("5% 절감", "35% 절감", True), ("5% 절감", "3.5% 절감", True),
])
def test_quote_check_keeps_numbers_apart(evidence, source, missing):
    from patent_law_mcp.tools.commercialization import _missing_quotes

    assert bool(_missing_quotes({"M5": evidence}, source)) is missing


def test_sublicense_clause_is_not_the_main_grant():
    text = ("전용실시계약서\n제1조 갑은 을에게 특허 제10-1234567호의 전용실시를 허락한다.\n"
            "제5조 을은 갑과 협의하여 제3자에게 통상실시권을 허락할 수 있다.")
    assert "assumptions" not in review_licensing_contract(text, "exclusive", "national")


def test_figure_check_compares_whole_numbers():
    from patent_law_mcp.tools.grounding import _unhandled_figures

    assert _unhandled_figures("비용은 3,000만원이다", "비용 3000만원") == []
    assert _unhandled_figures("두 배지를 섞었다", "배지") == [] and _unhandled_figures("두 배로 늘었다", "배지") == ["두 배"]
    assert _unhandled_figures("5만원이 든다", "15만원") == ["5만원"]


def test_spaced_publication_label():
    from patent_law_mcp.tools.kipris_connector import parse_kr_patent_number

    assert parse_kr_patent_number("출원 공개번호 10-2011-0091428").kind == "publication"


@pytest.mark.parametrize("text,item,status", [
    ("갑은 을에게 매출에 관한 자료를 제출한다.", "매출 보고 및 장부 열람권", "WARNING"),
    ("을은 매출 실적에 따라 실시료를 납부하고 세금계산서를 제출한다.", "매출 보고 및 장부 열람권", "REVIEW"),
    ("최소실시료 3백만원을 계약일로부터 60일내에 납부한다.", "전용실시 최소실시료 3,000,000원 이상·60일 이내 납부", "PASS"),
    ("을이 계약일로부터 3년이 경과하도록 실시하지 않는 경우 갑은 해지할 수 있다.", "불실시 해지특약", "REVIEW"),
    ("을이 계약일로부터 2년이 경과하도록 실시하지 않는 경우 갑은 해지할 수 있다.", "불실시 해지특약", "PASS"),
    ("계약의 유효기간은 1년으로 하고 이의가 없으면 1년씩 자동 연장된다.", "계약기간 3년 이내", "REVIEW"),
    ("계약기간은 3년으로 하며, 자동 연장되지 않는다.", "계약기간 3년 이내", "PASS"),
    ("계약기간은 3년으로 하며, 종료 후 5년간 장부를 보존한다.", "계약기간 3년 이내", "PASS"),
    ("실시기간 : 2027. 1. 1. ∼ 2029. 12. 31. (3년간), 하자보증 기간은 5년으로 한다.", "계약기간 3년 이내", "PASS"),
    ("계약기간은 3년으로 하고, 만료 후 2년 연장한다.", "계약기간 3년 이내", "PASS"),
    ("계약기간은 5년으로 한다.", "계약기간 3년 이내", "REVIEW"),
    ("을은 갑에게 통보한 후 제3자에게 재실시를 허락할 수 있다.", "재실시권", "REVIEW"),
    ("을은 갑의 허락을 받아 재실시할 수 있다.", "재실시권", "PASS"),
])
def test_contract_wording_table(text, item, status):
    found = _contract_items(text, "exclusive")[item]
    assert found["status"] == status, found


@pytest.mark.parametrize("spec,matched", [
    ("이송부와 카메라를 쓰되 제어부는 없는 선별기", [True, True, False]),
    ("이송부, 카메라 및 제어부를 포함하지 않는다", [False, False, False]),
    ("이송부, 카메라를 갖추고 제어부는 생략했다", [True, True, False]),
    ("이송부가 있고, 카메라가 흔들리지 않게 고정하며 제어부 대신 릴레이를 쓴다", [True, True, False]),
    ("카메라와 제어부를 두고 이송부는 두고 있지 않다", [False, True, True]),
    ("카메라로 끊김 없이 촬영하고 이송부 및 제어부를 갖춘다", [True, True, True]),
])
def test_negation_applies_to_its_own_component(spec, matched):
    from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match

    r = verify_tech_transfer_scope_match("이송부; 카메라; 및 제어부;를 포함하는 선별 장치.", spec)
    assert [e["is_matched"] for e in r["verified_elements"]] == matched
    assert f"3개 중 {sum(matched)}개" in r["conclusion"] and ("제어부(명시적 부정)" in r["conclusion"]) is not matched[2]


def test_particle_after_temperature_is_not_a_keyword():
    from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match

    r = verify_tech_transfer_scope_match("곡물을 수침하는 단계; 및 80~90℃에서 증자하는 단계;를 포함하는 떡 제조방법.", "쌀을 물에 불린 뒤 85℃에서 찐다")
    assert r["verified_elements"][1]["keywords"] == ["증자"] and not r["verified_elements"][1]["is_matched"]
    assert "확인할 수치: 증자 80~90℃" in r["conclusion"]


def test_commercialization_conclusion_marks_tentative_scores():
    from patent_law_mcp.tools.commercialization import ChecklistHit, evaluate_patent_commercialization

    def run(source):
        return evaluate_patent_commercialization(
            "10-1234567", checked_items=[ChecklistHit(id="M5", evidence="생산비 30% 절감")], trl=6, source_text=source)["conclusion"]

    assert "잠정치" in run(None) and "source_text" in run(None)
    assert "잠정치" in run("다른 내용") and "다시 인용" in run("다른 내용")
    assert "잠정치" not in run("생산비 30% 절감된다") and "TRL 6" in run("생산비 30% 절감된다")


def test_grounding_conclusion():
    from patent_law_mcp.tools.grounding import ground_summary_figures

    assert "1개를 뺐습니다: 30%" in ground_summary_figures("생산비를 30% 절감한다.", "생산비를 절감한다.")["conclusion"]
    assert "두 배" in ground_summary_figures("저장기간이 두 배로 늘어난다.", "저장기간이 늘어난다.")["conclusion"]
    assert ground_summary_figures("떡을 만든다.", "떡을 만든다.")["conclusion"] == "뺄 수치를 찾지 못했습니다."


def test_rounded_shares_error_tells_how_to_fix():
    from patent_law_mcp.tools.employee_invention_practice import InventorShare, validate_shares

    with pytest.raises(ValueError, match="99.9%.*0.334"):
        validate_shares([InventorShare(name=n, share_rate=0.333) for n in "가나다"])
    with pytest.raises(ValueError) as e:
        validate_shares([InventorShare(name=n, share_rate=0.3) for n in "가나"])
    assert "반올림" not in str(e.value)


@pytest.mark.parametrize("claim,spec,result", [
    ("pH 5.5~6.5로 조정하는 단계", "pH 6.0으로 조정한다", "범위 안"),
    ("pH 5.5~6.5로 조정하는 단계", "pH를 7.2로 맞춘다", "범위 밖"),
    ("pH 5.5 내지 pH 6.5에서 배양하는 단계", "pH를 6으로 하여 배양한다", "범위 안"),
    ("pH 4 이하에서 추출하는 단계", "pH 3.5에서 추출한다", "범위 안"),
    ("pH 5.5~6.5에서 배양하는 단계", "pH 4에서 추출한다", "제품 수치 미확인"),
    ("pH 5.5~6.5에서 배양하는 단계", "30℃에서 배양한다", "제품 수치 미확인"),
])
def test_ph_limits(claim, spec, result):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    rows = compare_limits(claim, spec)
    assert [r["result"] for r in rows] == [result] and "㏗" not in str(rows) and "pH" in rows[0]["claim_limit"]


@pytest.mark.parametrize("claim,spec,result", [
    ("직경 5~10mm의 노즐", "노즐 직경 12mm", "범위 밖"),
    ("직경 5~10mm의 노즐", "노즐의 지름은 0.7cm이다", "범위 안"),
    ("직경 5~10mm의 노즐", "길이 50mm의 노즐", "제품 수치 미확인"),
    ("직경 5~10mm의 노즐", "직경 50mm의 배관", "제품 수치 미확인"),
    ("필름의 두께가 20~50㎛인 포장재", "필름 두께 30㎛", "범위 안"),
])
def test_dimension_limits(claim, spec, result):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    assert [r["result"] for r in compare_limits(claim, spec)] == [result]


@pytest.mark.parametrize("claim,spec,result", [
    ("홍삼 추출물 10~20 중량부", "인삼 추출물 25 중량부", "제품 수치 미확인"),
    ("홍삼 추출물 10~20 중량부", "홍삼추출물 25 중량부", "범위 밖"),
    ("홍삼 열수 추출물 10~20 중량부", "인삼 열수 추출물 25 중량부", "제품 수치 미확인"),
    ("홍삼 열수 추출물 10~20 중량부", "홍삼 열수 추출물 25 중량부", "범위 밖"),
    ("10~20 중량%의 홍삼 추출물", "홍삼 추출물 15%", "범위 안"),
    ("10~20 중량%의 홍삼 열수 추출물", "홍삼 열수 추출물 15%", "범위 안"),
    ("10~20 중량%의 밀가루", "밀가루 15%", "범위 안"),
])
def test_ingredient_names_with_generic_nouns(claim, spec, result):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    assert [r["result"] for r in compare_limits(claim, spec)] == [result]


def test_pct_application_number_message():
    from patent_law_mcp.tools.kipris_connector import parse_kr_patent_number

    with pytest.raises(ValueError, match="국제공개번호"):
        parse_kr_patent_number("PCT/KR2010/001234")


@pytest.mark.parametrize("claim,elements", [
    ("물 100 중량부에 대하여, 설탕 10~20 중량부, 소금 1~2 중량부를 포함하는 소스 조성물.", ["물 100 중량부", "설탕 10~20 중량부", "소금 1~2 중량부"]),
    ("쌀가루 100중량부에 대하여 밀가루 5 내지 10중량부, 이스트 1 내지 2중량부 및 물 40중량부를 포함하는 떡.",
     ["쌀가루 100중량부", "밀가루 5 내지 10중량부", "이스트 1 내지 2중량부", "물 40중량부"]),
    ("쌀 100 중량부에 대하여 물 50 중량부를 포함하는 죽.", ["쌀 100 중량부", "물 50 중량부"]),
])
def test_parts_by_weight_base_is_its_own_element(claim, elements):
    from patent_law_mcp.tools.claim_utils import split_claim_elements

    assert split_claim_elements(claim)[0] == elements


def test_portfolio_warns_about_repeated_patents():
    from patent_law_mcp.tools.deadlines import PortfolioPatent, check_portfolio_annuities

    def run(*ids):
        return check_portfolio_annuities([PortfolioPatent(patent_id=i, registration_date="2024-01-05", application_date="2022-01-01") for i in ids])

    assert "10-1234567" in run("10-1234567", "10-7654321", "10-1234567")["warnings"][0]
    assert "warnings" not in run("10-1234567", "10-7654321")


def test_contract_heading_alone_is_not_a_clause():
    titles = _contract_items("제5조(불실시 해지)\n제6조(매출 보고)\n을은 성실히 협조한다.")
    assert titles["불실시 해지특약"]["status"] == titles["매출 보고 및 장부 열람권"]["status"] == "REVIEW"
    full = _contract_items("제5조(불실시 해지)\n2년간 실시하지 않으면 해지할 수 있다.\n제6조(매출 보고)\n을은 매출을 보고한다.")
    assert full["불실시 해지특약"]["status"] == "PASS" and full["불실시 해지특약"]["evidence"].startswith("2년간")
    assert full["매출 보고 및 장부 열람권"]["evidence"] == "을은 매출을 보고한다."


@pytest.mark.parametrize("given,full", [
    ("직무발명규정", "국가공무원 등 직무발명의 처분ㆍ관리 및 보상 등에 관한 규정"),
    ("직무발명 규정 시행규칙", "국가공무원 등 직무발명의 처분ㆍ관리 및 보상 등에 관한 규정 시행규칙"),
    ("부정경쟁방지법", "부정경쟁방지 및 영업비밀보호에 관한 법률"),
    ("발명진흥법시행령", "발명진흥법 시행령"), ("특허법", "특허법"), ("발명진흥법 시행령", "발명진흥법 시행령"),
])
def test_law_name_short_forms(given, full):
    from patent_law_mcp.tools.law_lookup import _normalize_law_name

    assert _normalize_law_name(given) == full


def test_annex_is_directed_to_form_tool():
    from patent_law_mcp.tools.law_lookup import article_code

    with pytest.raises(ValueError, match="law_attached_form"):
        article_code("별표 1")


# ---------------------------------------------------------------- 세 번째 독립 검토에서 재현된 문제
@pytest.mark.parametrize("text,item,status", [
    ("제3조(계약기간) ① 계약기간은 계약체결일부터 5년으로 하고 비밀유지의무는 계약 종료 후 2년간 존속한다.\n② 을은 계약기간 중 6개월마다 실시실적을 갑에게 보고한다.", "계약기간 3년 이내", "REVIEW"),
    ("제8조 ① 갑은 을이 보고한 매출액을 확인하기 위하여 을의 장부를 열람할 수 있다.", "매출 보고 및 장부 열람권", "PASS"),
    ("제8조 갑이 요구하는 경우 을은 매출 장부를 제출하여야 한다.", "매출 보고 및 장부 열람권", "PASS"),
    ("갑은 을에게 실시현황 자료의 제출을 요청할 수 있으며, 을은 매년 매출실적을 갑에게 보고하여야 한다.", "매출 보고 및 장부 열람권", "PASS"),
    ("제9조 을은 제3자에게 재실시권을 허락하여서는 아니 된다.", "재실시권", "PASS"),
    ("제9조 을은 제3자에게 재실시권을 허락해서는 안 된다.", "재실시권", "PASS"),
    ("제9조 을은 제3자에게 재실시를 허락하지 못한다.", "재실시권", "PASS"),
    ("계약기간은 계약체결일부터 3년으로 하며, 자동연장 없이 만료된다.", "계약기간 3년 이내", "PASS"),
    ("계약기간은 3년으로 하고, 자동 갱신할 수 없다.", "계약기간 3년 이내", "PASS"),
    ("계약기간은 3년으로 한다. 계약기간의 자동 연장은 인정하지 않는다.", "계약기간 3년 이내", "PASS"),
    ("갑은 계약기간 3년이 경과하기 전이라도 을이 정당한 사유 없이 실시하지 아니하면 계약을 해지할 수 있다.", "불실시 해지특약", "PASS"),
])
def test_third_review_contract(text, item, status):
    found = _contract_items(text, "exclusive")[item]
    assert found["status"] == status, found


_FRUIT = "과일을 이송하는 이송부; 과일을 촬영하는 카메라; 및 등급을 판정하는 제어부;를 포함하는 과일 선별 장치."


@pytest.mark.parametrize("claim,spec,matched", [
    ("쌀을 수침하는 단계; 상기 쌀을 동결건조하는 단계; 및 분쇄하는 단계;를 포함하는 쌀가루 제조방법.",
     "쌀을 물에 수침하고 열풍으로 건조하며 분쇄한다. 동결건조 공정은 거치지 않게 하여 비용을 줄였다", [True, False, True]),
    (_FRUIT, "과일 이송부와 등급 판정 제어부를 두고, 별도의 카메라를 사용하지 않도록 설계하였다", [True, False, True]),
    (_FRUIT, "과일 선별기. 주요 구성: 이송부, 카메라, 제어부, 세척부 없음. 과일 등급을 판정하고 과일을 촬영하며 이송함", [True, True, True]),
    (_FRUIT, "과일을 이송부로 옮기고 카메라로 촬영한다. 제어부가 불필요한 전력을 차단하고 등급을 판정한다", [True, True, True]),
    ("A dispenser comprising: a housing; a spring; and a nozzle.",
     "The dispenser has a housing and a spray nozzle driven by an electric pump.", [True, False, True]),
])
def test_third_review_scope_match(claim, spec, matched):
    from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match

    assert [e["is_matched"] for e in verify_tech_transfer_scope_match(claim, spec)["verified_elements"]] == matched


# ---------------------------------------------------------------- 네 번째 독립 검토에서 재현된 문제
@pytest.mark.parametrize("claim,spec,result", [
    ("발효액의 pH는 5.5~6.5", "세척수의 pH는 8.0이다.", "제품 수치 미확인"),
    ("발효액의 pH 5.5~6.5", "발효액의 pH는 6.0이다. 세척수의 pH는 8.0이다.", "범위 안"),
    ("pH 5.5~6.5의 완충액", "완충액의 pH는 7.0이다.", "범위 밖"),
])
def test_ph_belongs_to_its_liquid(claim, spec, result):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    assert [r["result"] for r in compare_limits(claim, spec)] == [result]


@pytest.mark.parametrize("keyword,spec,state", [
    ("coating", "the device has coatings", "present"), ("sensing", "a sensor", "present"), ("spring", "a spray nozzle", "absent"),
    ("전원", "별도의 전원이 불필요한 무선 장치", "negated"), ("제어부", "제어부가 불필요한 전력을 차단한다", "present"),
    ("히터", "히터는 전력을 많이 사용하지 않도록 제어된다", "present"), ("펌프", "펌프는 공기를 포함하지 않게 액체를 이송한다", "present"),
    ("카메라", "별도의 카메라를 사용하지 않도록 설계", "negated"), ("펌프", "펌프를 두지 않게 설계하여", "negated"),
])
def test_keyword_presence(keyword, spec, state):
    from patent_law_mcp.tools.claims_practice import _present

    assert _present(keyword, spec) == state


def test_note_style_clauses_are_not_headings():
    items = _contract_items("불실시 시 계약 해지 가능\n매 분기 매출 보고")
    assert items["불실시 해지특약"]["status"] == items["매출 보고 및 장부 열람권"]["status"] == "PASS"


@pytest.mark.parametrize("claim,spec,result", [
    ("상기 펀칭 단계는 50~80℃에서 수행되는", "펀칭은 60℃에서 한다", "범위 안"),
    ("상기 펀칭 단계는 50~80℃에서 수행되는", "90℃에서 펀칭한다", "범위 밖"),
    ("상기 펀칭 단계는 50~80℃에서 수행되는", "건조 온도는 90℃이다", "제품 수치 미확인"),
    ("60~70℃에서 건조하는 단계", "건조 온도는 65℃이다", "범위 안"),
])
def test_process_named_before_the_value(claim, spec, result):
    from patent_law_mcp.tools.numeric_limits import compare_limits

    assert [r["result"] for r in compare_limits(claim, spec)] == [result]


def test_random_limits_are_never_judged_wrongly():
    """범위 안/밖을 알고 만든 문장에서 반대로 답하지 않는다 (미확인은 허용)."""
    import random

    from patent_law_mcp.tools.numeric_limits import compare_limits

    rng = random.Random(3)
    foods = ["밀가루", "설탕", "홍삼 추출물", "인삼 열수 추출물", "소금"]
    steps = ["건조", "발효", "추출", "살균", "증숙", "숙성"]
    for _ in range(600):
        low = rng.randint(5, 60)
        high = low + rng.randint(2, 30)
        inside = rng.random() < 0.5
        value = rng.randint(low, high) if inside else rng.choice([high + rng.randint(1, 20), low - rng.randint(1, 4)])
        other = rng.randint(1, 99)
        if rng.random() < 0.5:
            a, b = rng.sample(foods, 2)
            claim = rng.choice([f"{a} {low}~{high} 중량%", f"{low} 내지 {high} 중량%의 {a}"])
            spec = rng.choice([f"{b} {other}중량%, {a} {value}중량%를 섞는다", f"{a} {value} 중량%와 {b} {other} 중량%를 넣는다"])
        else:
            a, b = rng.sample(steps, 2)
            claim = rng.choice([f"{low}~{high}℃에서 {a}하는 단계", f"상기 {a} 단계는 {low}~{high}℃에서 수행되는"])
            spec = rng.choice([f"{other}℃에서 {b}한 후 {value}℃에서 {a}한다", f"{a} 단계는 {value}℃에서 수행하며 {b} 단계는 {other}℃에서 수행한다"])
        results = [r["result"] for r in compare_limits(claim, spec)]
        assert results in (["범위 안" if inside else "범위 밖"], ["제품 수치 미확인"]), (claim, spec, results)


def test_random_product_descriptions_match_known_presence():
    """있음/없음/언급 없음을 알고 만든 제품 설명과 대조 결과가 일치한다."""
    import random

    from patent_law_mcp.tools.claims_practice import verify_tech_transfer_scope_match

    rng = random.Random(7)
    parts = ["카메라", "온도 센서", "제어부", "히터", "펌프", "이송 롤러", "분사 노즐", "배터리", "통신 모듈"]
    has = ["{}을(를) 구비한다.", "본체 상부에 {}이(가) 있다."]
    lacks = ["{}은(는) 없다.", "{}을(를) 사용하지 않는다.", "별도의 {}이(가) 필요 없다."]

    def attach(template: str, noun: str) -> str:
        text = template.format(noun)
        final = (ord(noun[-1]) - 0xAC00) % 28
        for pair, (with_final, without) in {"을(를)": "을를", "은(는)": "은는", "이(가)": "이가"}.items():
            text = text.replace(pair, with_final if final else without)
        return text

    for _ in range(200):
        chosen = rng.sample(parts, 4)
        states = [rng.choice(["has", "has", "lacks", "silent"]) for _ in chosen]
        sentences = [attach(rng.choice(has if s == "has" else lacks), p) for p, s in zip(chosen, states) if s != "silent"]
        rng.shuffle(sentences)
        spec = "본 제품은 농업용 기계이다. " + " ".join(sentences)
        claim = "; ".join(chosen[:3]) + f"; 및 {chosen[3]}를 포함하는 장치."
        elements = verify_tech_transfer_scope_match(claim, spec)["verified_elements"]
        assert [e["is_matched"] for e in elements] == [s == "has" for s in states], (claim, spec)


def test_contract_clauses_judged_the_same_in_any_order():
    import random

    clauses = {
        "불실시 해지특약": (["을이 정당한 사유 없이 계약일부터 2년 이내에 실시하지 아니하면 갑은 계약을 해지할 수 있다."],
                      ["을이 실시하지 아니하더라도 갑은 계약을 해지할 수 없다.", "을이 5년 이내에 실시하지 아니하면 갑은 계약을 해지할 수 있다."]),
        "매출 보고 및 장부 열람권": (["을은 매 반기 종료 후 30일 이내에 매출실적을 갑에게 보고하여야 한다."],
                           ["을은 매출을 보고할 의무가 없다.", "갑은 을의 장부 열람을 요구할 수 없다."]),
    }
    others = ["을은 제품에 특허표시를 하여야 한다.", "갑은 특허권의 유효성을 보증하지 아니한다.", "계약기간은 계약체결일부터 3년으로 한다."]
    rng = random.Random(5)
    for _ in range(150):
        want = {name: rng.random() < 0.5 for name in clauses}
        body = [rng.choice(clauses[name][0 if good else 1]) for name, good in want.items()] + rng.sample(others, 2)
        rng.shuffle(body)
        text = "\n".join(f"제{i}조 {line}" for i, line in enumerate(body, 1))
        items = _contract_items(text)
        assert {name: items[name]["status"] == "PASS" for name in clauses} == want, text
