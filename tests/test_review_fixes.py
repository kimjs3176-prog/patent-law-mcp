"""코드 점검(2026-12)에서 찾은 문제의 회귀 테스트"""

import time
from datetime import date

import httpx
import pytest

from conftest import fixture_bytes, fixture_text
from patent_law_mcp import config, net
from patent_law_mcp.tools.contract_practice import review_licensing_contract
from patent_law_mcp.tools.employee_invention_practice import calculate_disposal_compensation
from patent_law_mcp.tools.kipris_connector import fetch_patent_smart, parse_kr_patent_number
from patent_law_mcp.tools.national_disposal import plan_national_disposal
from test_practice_tools import GOOD_CONTRACT


# ---------------------------------------------------------------- 번호 해석
def test_kr_13_digit_kind_a_is_application_in_auto_mode():
    # Google 특허는 출원번호를 KR1020080119257A로 적는다 — auto에서는 출원번호로 본다
    num = parse_kr_patent_number("KR1020100062402A")
    assert num.kind == "application"
    pub = parse_kr_patent_number("KR1020100062402A", "publication")
    assert (pub.kind, pub.google_id) == ("publication", "KR20100062402A")
    short = parse_kr_patent_number("KR20100062402A")
    assert (short.kind, short.google_id) == ("publication", "KR20100062402A")


# ---------------------------------------------------------------- 공용 캐시
def test_failed_kipris_result_not_cached_and_hit_hides_key(fake_http, monkeypatch, tmp_path):
    monkeypatch.setenv("PATENT_LAW_MCP_CACHE", str(tmp_path / "c.sqlite3"))
    monkeypatch.setenv("KIPRIS_API_KEY", "bad-key")
    fake_http.routes["KR101070281B1"] = (200, fixture_text("google_registration.html"))
    fake_http.routes["kipris.or.kr"] = (200, fixture_bytes("kipris_error.xml"))
    first = fetch_patent_smart("10-1070281")
    assert first["found"] is True and not first["source"].startswith("KIPRIS")
    fake_http.routes.pop("KR101070281B1")
    fake_http.routes.pop("kipris.or.kr")
    again = fetch_patent_smart("KR101070281B1")  # 캐시에 없으므로 다시 조회 → 경로 없음
    assert again["found"] is False


# ---------------------------------------------------------------- 요청 시간 예산
def test_retry_stops_when_budget_is_short():
    calls = []

    def flaky():
        calls.append(1)
        raise httpx.ConnectError("reset", request=httpx.Request("GET", "https://x"))

    token = config.request_deadline.set(time.monotonic() + 4)
    try:
        with pytest.raises(httpx.ConnectError):
            net.request_with_retry(flaky, sleep=lambda s: None)
    finally:
        config.request_deadline.reset(token)
    assert len(calls) == 1


def test_timeout_clamped_and_exhausted_budget_raises():
    token = config.request_deadline.set(time.monotonic() + 10)
    try:
        kwargs = {"timeout": 40}
        net._clamp_timeout(kwargs)
        assert kwargs["timeout"] <= 9
    finally:
        config.request_deadline.reset(token)
    token = config.request_deadline.set(time.monotonic() + 1)
    try:
        with pytest.raises(net.BudgetExceeded):
            net._clamp_timeout({"timeout": 40})
    finally:
        config.request_deadline.reset(token)
    kwargs = {"timeout": 40}
    net._clamp_timeout(kwargs)  # 로컬 실행(마감 없음)은 그대로
    assert kwargs["timeout"] == 40


def test_today_is_korean_date():
    assert config.today_kst() == __import__("datetime").datetime.now(config.KST).date()


# ---------------------------------------------------------------- 계약서 검토 오탐
def _status(text, prefix):
    return next(c["status"] for c in review_licensing_contract(text, "exclusive", profile="national")["checklist"] if c["item"].startswith(prefix))


@pytest.mark.parametrize("old,new,prefix", [
    ("을은 갑의 사전 서면 승인 없이 재실시권을 설정할 수 없다.", "을은 갑의 승인 없이 제3자에게 재실시권을 설정할 수 있다.", "재실시"),
    ("매출 보고서를 제출하며, 갑은 장부 열람을 요구할 수 있다.", "장부를 비치한다. 을은 매출을 갑에게 보고할 의무를 지지 아니한다.", "매출"),
    ("을이 계약일부터 2년 이내에 정당한 사유 없이 사업화에 착수하지 아니한 경우 갑은 해지할 수 있다.", "불실시를 이유로 한 해지는 인정되지 아니한다.", "불실시"),
    ("2년 이내", "10년 이내", "불실시"),
])
def test_contract_negations_not_pass(old, new, prefix):
    assert _status(GOOD_CONTRACT.replace(old, new), prefix) == "REVIEW"


def test_registration_number_is_not_license_registration():
    text = GOOD_CONTRACT.replace("제7조(등록) 전용실시권 등록 비용은 을이 부담한다.", "대상 특허 등록번호 제10-1234567호.")
    assert _status(text, "전용실시권 등록") == "WARNING"


def test_calendar_year_is_not_contract_term():
    assert _status(GOOD_CONTRACT.replace("계약기간은 3년으로", "계약기간은 2026년 1월 1일부터 3년으로"), "계약기간 3년") == "PASS"


# ---------------------------------------------------------------- 처분보상금 하한·입찰 공고
def test_floor_check_with_custom_ratio_and_no_deduction():
    r = calculate_disposal_compensation(10_000_000, [{"name": "a", "share_rate": 1}], deduct_direct_expenses=False, payout_ratio=0.2, profile="national")
    assert r["regulation_floor_check"]["difference_krw"] == 3_000_000
    assert "호출 시 입력한 조건" in r["regulation_floor_check"]["note"]


def test_bid_notice_recommended_date_avoids_holiday():
    bid = plan_national_disposal("exclusive", bid_date=date(2027, 3, 31))["bid_notice"]
    assert bid["notice_deadline"] == "2027-03-01"
    assert bid["recommended_notice_by"] == "2027-02-26"  # 3-1 삼일절에서 하루 더 앞(2-28 일·2-27 토 제외)
