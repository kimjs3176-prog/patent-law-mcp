"""최고 강도 코드 점검(2026-12-17)에서 찾은 문제의 회귀 테스트"""

import asyncio
import http.server
import threading
import time
from datetime import date

import httpx
import pytest
from test_practice_tools import GOOD_CONTRACT

from patent_law_mcp import law_mcp, net
from patent_law_mcp.tools import law_lookup
from patent_law_mcp.tools.contract_practice import (
    _amounts,
    _durations_days,
    _sentences,
    design_licensing_terms,
    review_licensing_contract,
)
from patent_law_mcp.tools.deadlines import (
    calculate_annuity_schedule,
    check_portfolio_annuities,
)
from patent_law_mcp.tools.employee_invention_practice import (
    calculate_disposal_compensation,
)
from patent_law_mcp.tools.foreign_patents import parse_foreign_number
from patent_law_mcp.tools.grounding import ground_summary_figures
from patent_law_mcp.tools.national_disposal import (
    calculate_registration_compensation,
    get_trustee_obligations,
    plan_national_disposal,
)
from patent_law_mcp.tools.patent_search import _is_utility_model
from patent_law_mcp.upstream.commercialization_score import parse_patent_date
from patent_law_mcp.upstream.gazette_holders import holders_from_text


def _status(result, keyword):
    return next(c["status"] for c in result["checklist"] if keyword in c["item"])


# ---------------------------------------------------------------- 세후 금액
def test_fully_tax_free_employee_gets_net_equal_to_payout():
    r = calculate_disposal_compensation(1_000_000, [{"name": "A", "share_rate": 1}])
    row = r["payment_table"][0]
    assert row["taxable_krw"] == 0 and row["estimated_tax_krw"] == 0
    assert row["net_payout_krw"] == row["gross_compensation_krw"] > 0 and "net_payout_note" not in row


# ---------------------------------------------------------------- 계약서 점검
@pytest.mark.parametrize("clause", [
    "제6조(재실시) 을은 갑의 승인 없이 재실시권을 설정할 수 있으며, 제3자에게 양도는 할 수 없다.",
    "제6조(재실시) 재실시권 설정에 갑의 동의는 필요하지 않다.",
    "제6조(재실시) 을은 갑의 승인을 얻지 아니하고 재실시권을 설정할 수 있다.",
])
def test_permissive_sublicense_in_compound_clause_is_flagged(clause):
    text = GOOD_CONTRACT.replace("제6조(재실시) 을은 갑의 사전 서면 승인 없이 재실시권을 설정할 수 없다.", clause)
    assert _status(review_licensing_contract(text, profile="national"), "재실시권") == "REVIEW"


@pytest.mark.parametrize("clause", [
    "제4조(해지) 을이 사업화에 착수하지 아니하더라도 갑은 계약을 해지할 수는 없다.",
    "제4조(해지) 을이 사업화에 착수하지 아니하여도 갑은 계약을 해지하지는 못한다.",
])
def test_termination_negations_with_particles(clause):
    text = GOOD_CONTRACT.replace("제4조(해지) 을이 계약일부터 2년 이내에 정당한 사유 없이 사업화에 착수하지 아니한 경우 갑은 해지할 수 있다.", clause)
    assert _status(review_licensing_contract(text, profile="national"), "불실시") == "REVIEW"


def test_calendar_year_is_not_a_diligence_period_but_months_are():
    base = "제4조(해지) 을이 계약일부터 2년 이내에 정당한 사유 없이 사업화에 착수하지 아니한 경우 갑은 해지할 수 있다."
    year = GOOD_CONTRACT.replace(base, "제4조(해지) 을이 2027년 내에 사업화에 착수하지 아니한 경우 갑은 해지할 수 있다.")
    assert _status(review_licensing_contract(year, profile="national"), "불실시") == "PASS"
    months = GOOD_CONTRACT.replace(base, "제4조(해지) 을이 36개월 이내에 사업화에 착수하지 아니한 경우 갑은 해지할 수 있다.")
    assert _status(review_licensing_contract(months, profile="national"), "불실시") == "REVIEW"


def test_report_exemption_wording_is_flagged():
    text = GOOD_CONTRACT.replace("갑은 장부 열람을 요구할 수 있다.", "을의 장부 열람 의무는 면제한다.")
    assert _status(review_licensing_contract(text, profile="national"), "매출 보고") == "REVIEW"


def test_contract_term_counts_months():
    text = GOOD_CONTRACT.replace("계약기간은 3년으로 한다.", "계약기간은 3년 6개월로 한다.")
    r = review_licensing_contract(text, profile="national")
    item = next(c for c in r["checklist"] if c["item"].startswith("계약기간"))
    assert item["status"] == "REVIEW" and "3년 6개월" in item["comment"]


@pytest.mark.parametrize(("clause", "expected"), [
    ("제7조(등록) 을은 전용실시권을 특허청에 등록하여야 한다.", "PASS"),
    ("제7조(등록) 본 전용실시권은 특허원부에 등록하는 것으로 한다.", "PASS"),
    ("제7조(등록) 을은 전용실시권의 설정등록을 하지 아니한다.", "REVIEW"),
    ("제7조(비용) 등록 비용(연차료)은 갑이 부담한다.", "WARNING"),
])
def test_exclusive_registration_clause(clause, expected):
    text = GOOD_CONTRACT.replace("제7조(등록) 전용실시권 등록 비용은 을이 부담한다.", clause)
    assert _status(review_licensing_contract(text, profile="national"), "전용실시권 등록") == expected


def test_korean_amounts_dates_and_sentence_split():
    assert _amounts("최소실시료 1억 2백만원") == [102_000_000]
    assert _amounts("금 10,000,000원") == [10_000_000]
    assert _durations_days("3월 31일까지 납부하되 30일 이내") == [30]
    assert "2027. 1. 1." in _sentences("계약일은 2027. 1. 1.부터 한다. 다음.")[0]


def test_long_digit_runs_are_linear():
    s = "1" * 20_000
    t = time.monotonic()
    review_licensing_contract("최소실시료 " + s + " 원. 매출 " + s, profile="national")
    ground_summary_figures("## 발명요약\n효과는 " + s + "% 절감된다.", "원문 " + s)
    assert time.monotonic() - t < 2


def test_non_national_zero_farmer_rate_warns_and_display_keeps_precision():
    r = design_licensing_terms("x", "exclusive", "farmer", profile="private_company", expected_sales_annual=10**9)
    assert any("무상 실시로 설계" in w for w in r.get("warnings", []))
    nat = design_licensing_terms("x", "non_exclusive", "sme", profile="national", share_rate=0.333, expected_sales_annual=10**9)
    assert "0.999%" in nat["financial_terms"]["running_royalty_rate"]


# ---------------------------------------------------------------- 사업화 평가 보조
def test_patent_date_parsing_variants():
    assert parse_patent_date("2008. 1. 5.") == date(2008, 1, 5)
    assert parse_patent_date("2010.1.12 (우선일 2009.11.22)") == date(2010, 1, 12)
    assert parse_patent_date("20100112") == date(2010, 1, 12)


def test_figure_grounding_respects_number_boundary():
    r = ground_summary_figures("처리 시간을 3시간 단축한다.", "기존 공정 대비 처리 시간을 13시간 단축한다.")
    assert r["changed"]


def test_whole_text_scope_reports_unchecked_tail():
    r = ground_summary_figures("요약 본문.\n## 기타\n30% 절감된다.", "원문", section_mode="whole_text")
    assert "첫 '## ' 제목 앞까지" in r["scope"]


def test_corporate_name_is_not_cut_as_address():
    assert holders_from_text("(73) 특허권자\n주식회사 대동\n(72) 발명자\n홍길동")[0] == ["주식회사 대동"]


# ---------------------------------------------------------------- 번호
def test_us_serial_number_is_rejected_and_utility_models_detected():
    with pytest.raises(ValueError, match="serial"):
        parse_foreign_number("US 12/345,678")
    assert _is_utility_model("KR200401234Y1") and _is_utility_model("KR20100001234U")
    assert not _is_utility_model("KR101070281B1")


# ---------------------------------------------------------------- 연차료
def test_restoration_window_survives_term_expiry():
    r = calculate_annuity_schedule(date(2008, 6, 1), date(2005, 1, 31), paid_through_year=16, as_of=date(2025, 2, 1))
    assert "2025-03-04까지" in r["status"] and len(r["schedule"]) == 1
    later = calculate_annuity_schedule(date(2008, 6, 1), date(2005, 1, 31), paid_through_year=16, as_of=date(2026, 6, 1))
    assert later["status"].startswith("존속기간 만료") and not later["schedule"]


def test_portfolio_keeps_other_rows_when_one_is_invalid():
    r = check_portfolio_annuities([
        {"patent_id": "a", "registration_date": "2020-01-01", "application_date": "2019-01-01"},
        {"patent_id": "b", "registration_date": "2018-01-01", "application_date": "2019-01-01"},
    ], as_of=date(2026, 12, 17))
    by_id = {p["patent_id"]: p for p in r["patents"]}
    assert by_id["b"]["category"] == "입력 오류" and "설정등록일" in by_id["b"]["error"]
    assert by_id["a"]["category"] != "입력 오류"


def test_nested_models_reject_misspelled_keys():
    with pytest.raises(Exception, match="shar_rate|extra"):
        calculate_disposal_compensation(1_000_000, [{"name": "A", "share_rate": 1, "shar_rate": 0.5}])


# ---------------------------------------------------------------- 국유특허 처분
def test_registration_compensation_partial_prior_payment():
    shares = [{"name": "a", "share_rate": 1}]
    unknown = calculate_registration_compensation("patent", shares, already_paid_for_same_invention=True, number_of_rights=3)
    assert unknown["decision"] == "판단보류" and unknown["missing_fields"] == ["rights_already_paid"]
    partial = calculate_registration_compensation("patent", shares, already_paid_for_same_invention=True, number_of_rights=3, rights_already_paid=1)
    single = calculate_registration_compensation("patent", shares)
    assert partial["total_compensation_krw"] == 2 * single["total_compensation_krw"]
    assert calculate_registration_compensation("patent", shares, already_paid_for_same_invention=True)["payable"] is False


def test_free_exclusive_disposal_has_no_minimum_royalty_step():
    r = plan_national_disposal("exclusive", free_ground=1)
    steps = " ".join(r["procedure_steps"])
    assert "최소실시료" not in steps.replace("최소실시료 납부 단계 없음", "")


def test_trustee_change_notice_deadline_moves_past_weekend():
    r = get_trustee_obligations(as_of=date(2026, 12, 17), organization_change_date=date(2026, 12, 17))
    assert r["change_notice_due"]["deadline"] == "2027-01-18"


# ---------------------------------------------------------------- 법령 조회·통신
def test_mcp_branch_article_field_name(monkeypatch):
    codes = law_lookup._returned_article_codes({"조문번호": "81", "가지번호": "3"}, "")
    assert codes == [law_lookup.article_code("제81조의3")]


def test_law_mcp_client_handles_sse_and_null_error(monkeypatch):
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\\"ok\\": 1}"}]}}\n\n'
    monkeypatch.setattr(net, "request_with_retry", lambda fn, **_: sse)
    assert law_mcp.call("x", {}) == {"ok": 1}
    monkeypatch.setattr(net, "request_with_retry", lambda fn, **_: '{"jsonrpc":"2.0","id":1,"error":"bad"}')
    with pytest.raises(law_mcp.LawMcpError) as e:
        law_mcp.call("x", {})
    assert not e.value.network
    monkeypatch.setattr(net, "request_with_retry", lambda fn, **_: "[]")
    with pytest.raises(law_mcp.LawMcpError):
        law_mcp.call("x", {})


def test_law_mcp_4xx_is_not_a_network_failure(monkeypatch):
    def raise_404(fn, **_):
        req = httpx.Request("POST", law_mcp.ENDPOINT)
        raise httpx.HTTPStatusError("nf", request=req, response=httpx.Response(404, request=req))
    monkeypatch.setattr(net, "request_with_retry", raise_404)
    with pytest.raises(law_mcp.LawMcpError) as e:
        law_mcp.call("x", {})
    assert not e.value.network


def test_open_api_failure_falls_back_to_law_mcp(monkeypatch):
    monkeypatch.setenv("LAW_OC", "rejected")
    monkeypatch.setattr(law_lookup, "_search", lambda *a, **k: (_ for _ in ()).throw(LookupError("인증 실패")))
    monkeypatch.setattr(law_lookup.cache, "get", lambda *a, **k: None)
    monkeypatch.setattr(law_lookup, "_article_via_law_mcp", lambda name, jo: {"found": True, "law_name": name})
    r = law_lookup.get_law_article("특허법", "제100조")
    assert r["found"] and "Open API 조회 실패" in r["note"]


def test_budget_exceeded_is_transient():
    assert net.is_transient(net.BudgetExceeded("x", request=None))


class _SlowHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "100")
        self.end_headers()
        for _ in range(100):
            self.wfile.write(b"x")
            self.wfile.flush()
            time.sleep(0.05)

    def log_message(self, *_):
        pass


def test_trickling_body_stops_at_total_timeout(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        t = time.monotonic()
        with pytest.raises(net.BudgetExceeded):
            net._send("GET", f"http://127.0.0.1:{server.server_port}/", {"timeout": 1})  # http_get은 conftest가 막아 둠
        assert time.monotonic() - t < 3
    finally:
        server.shutdown()


def test_vercel_get_mcp_returns_405():
    from patent_law_mcp import vercel_app

    sent = []

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "http.request", "body": b""}

    scope = {"type": "http", "method": "GET", "path": "/mcp", "headers": []}
    asyncio.run(vercel_app.mcp_app(scope, receive, send))
    assert sent[0]["status"] == 405
