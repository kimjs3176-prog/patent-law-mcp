import asyncio

import pytest

from patent_law_mcp import law_mcp
from patent_law_mcp.server import mcp
from patent_law_mcp.tools import law_proxy


@pytest.fixture
def relay(monkeypatch):
    seen = []

    def call(tool, args):
        seen.append((tool, args))
        return {"안내": "정상", "결과": [1]}

    monkeypatch.setattr(law_mcp, "call", call)
    return seen


def test_relay_drops_empty_args_and_tags_source(relay):
    r = law_proxy.law_article_as_of_date("20230510", law_name="발명진흥법", no="15")
    assert relay == [("get_law_as_of_date", {"date": "20230510", "law_name": "발명진흥법", "no": "15"})]
    assert r["source"] == law_mcp.SOURCE_NAME and r["relayed_tool"] == "get_law_as_of_date" and r["결과"] == [1]


@pytest.mark.parametrize("fn,kwargs,upstream", [
    (law_proxy.law_compare_versions, {"law_name": "특허법", "from_date": "20230101"}, "compare_law_versions"),
    (law_proxy.law_upcoming_changes, {"law_name": "발명진흥법"}, "get_upcoming_changes"),
    (law_proxy.law_three_tier, {"law_name": "발명진흥법", "no": "15"}, "get_three_tier_comparison"),
    (law_proxy.law_attached_form, {"law_name": "특허료 등의 징수규칙"}, "get_attached_form"),
    (law_proxy.law_verify_citations, {"text": "특허법 제100조에 따라"}, "verify_citations"),
    (law_proxy.law_search_precedent, {"query": "직무발명 보상", "full_text": True}, "search_precedent"),
    (law_proxy.law_get_precedent, {"case_no": "2015다254439"}, "get_precedent"),
])
def test_each_tool_maps_to_upstream(relay, fn, kwargs, upstream):
    fn(**kwargs)
    assert relay == [(upstream, kwargs)]


def test_upstream_failure_is_not_silent(monkeypatch):
    def down(tool, args):
        raise law_mcp.LawMcpError("법제처 국가법령정보 MCP 접속 실패 (ConnectError)", network=True)
    monkeypatch.setattr(law_mcp, "call", down)
    r = law_proxy.law_search_precedent(query="직무발명")
    assert r["found"] is False and r["network_error"] and "확인 불가" in r["how_to"]

    def not_found(tool, args):
        raise law_mcp.LawMcpError("법제처 국가법령정보 MCP 오류: 찾지 못했다")
    monkeypatch.setattr(law_mcp, "call", not_found)
    r = law_proxy.law_get_precedent(case_no="0000다0")
    assert r["found"] is False and not r["network_error"] and "확인 불가" not in r["how_to"] and "검색" in r["how_to"]


def test_only_patent_related_tools_are_relayed():
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    relayed = {n for n in names if n.startswith("law_")}
    assert relayed == {name for _, name, _ in law_proxy.TOOLS} and len(relayed) == 8
    assert not {"law_get_ordinance", "law_get_penalties", "law_search_ordinances", "law_explain_legal_term"} & names


@pytest.mark.parametrize("value,on", [("off", False), ("0", False), ("OFF", False), ("on", True), ("", True)])
def test_proxy_toggle(monkeypatch, value, on):
    monkeypatch.setenv("PATENT_LAW_MCP_LAW_PROXY", value)
    assert law_proxy.enabled() is on
