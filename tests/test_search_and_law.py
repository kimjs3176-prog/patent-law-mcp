import pytest

from patent_law_mcp.tools.law_lookup import article_code, get_law_article, search_laws
from patent_law_mcp.tools.patent_search import search_patents
from conftest import fixture_bytes, fixture_text


GOOGLE_JSON = """{"results": {"total_num_results": 2, "cluster": [{"result": [
  {"patent": {"title": "굳지 않는 <b>떡</b>의 제조방법", "assignee": "대한민국(농촌진흥청장)",
              "publication_number": "KR101070281B1", "filing_date": "2010-06-30", "grant_date": "2011-09-28",
              "priority_date": "2010-06-30", "publication_date": "2011-10-06", "snippet": "전분의 &quot;노화&quot;를 늦추는"}},
  {"patent": {"title": "떡 성형 장치", "assignee": "주식회사 예시", "publication_number": "KR20100060603A",
              "filing_date": "2008-11-28", "publication_date": "2010-06-07"}},
  {"patent": {"title": "Rice cake", "publication_number": "US1234567B2"}}
]}]}}"""


def test_search_without_key_falls_back_to_google(fake_http):
    fake_http.routes["patents.google.com/xhr/query"] = (200, GOOGLE_JSON)
    r = search_patents("떡", applicant="농촌진흥청", page_size=10)
    assert r["found"] is True and r["source"].startswith("Google Patents")
    first, second = r["results"]  # 한국 문헌만
    assert first["title"] == "굳지 않는 떡의 제조방법" and first["register_number"] == "10-1070281"
    assert first["snippet"] == '전분의 "노화"를 늦추는'
    assert second["open_number"] == "10-2010-0060603" and second["register_number"] == ""
    url_param = fake_http.calls[0][1]["url"]
    assert "country=KR" in url_param and "assignee=" in url_param and "after=" not in url_param
    only_2010 = search_patents("떡", year=2010, refresh=True)
    assert [x["publication_number"] for x in only_2010["results"]] == ["KR101070281B1"]


def test_search_without_key_reports_google_block_without_inventing(fake_http):
    fake_http.routes["patents.google.com/xhr/query"] = (503, "<html>Sorry...</html>")
    r = search_patents("떡")
    assert r["found"] is False and "results" not in r
    assert "503" in r["error"] and "x-api-key" in r["how_to"] and "KIPRIS_API_KEY" in r["how_to"]


def test_word_search(fake_http, monkeypatch):
    monkeypatch.setenv("KIPRIS_API_KEY", "k")
    fake_http.routes["getWordSearch"] = (200, fixture_bytes("kipris_search.xml"))
    r = search_patents("떡", page_size=20)
    assert r["total_count"] == 2 and r["search_mode"].startswith("키워드")
    first = r["results"][0]
    assert first["application_number"] == "10-2011-0012345"
    assert first["register_number"] == "10-1234567"
    assert first["applicant"] == "대한민국(농촌진흥청장)"
    assert r["results"][1]["register_number"] == ""
    assert fake_http.calls[0][1]["word"] == "떡" and fake_http.calls[0][1]["utility"] == "false"


def test_applicant_search_uses_advanced(fake_http, monkeypatch):
    monkeypatch.setenv("KIPRIS_API_KEY", "k")
    fake_http.routes["getAdvancedSearch"] = (200, fixture_bytes("kipris_search.xml"))
    search_patents("떡", applicant="농촌진흥청")
    params = fake_http.calls[0][1]
    assert params["inventionTitle"] == "떡" and params["applicant"] == "농촌진흥청"
    assert "2015" in search_patents("떡", applicant="농촌진흥청", year=2015)["warnings"][0]
    assert "warnings" not in search_patents("떡", applicant="농촌진흥청")  # 캐시를 통해 섞이지 않음


def test_search_surfaces_kipris_error(fake_http, monkeypatch):
    monkeypatch.setenv("KIPRIS_API_KEY", "bad")
    fake_http.routes["getWordSearch"] = (200, b"<response><header><successYN>N</successYN><resultCode>30</resultCode>"
                                              b"<resultMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</resultMsg></header></response>")
    r = search_patents("떡")
    assert r["found"] is False and "SERVICE_KEY_IS_NOT_REGISTERED_ERROR" in r["error"]


@pytest.mark.parametrize("given,code", [("제100조", "010000"), ("15의2", "001502"), ("제 88 조", "008800"), ("88", "008800")])
def test_article_code(given, code):
    assert article_code(given) == code


MCP_ARTICLE = {
    "법령명": "특허법", "법령_시행일자": "20251111", "조문": "제100조", "제목": "전용실시권", "본문": "제100조(전용실시권)",
    "항": [{"항번호": "①", "내용": "① 특허권자는 그 특허권에 대하여 타인에게 전용실시권을 설정할 수 있다."},
          {"항번호": "③", "내용": "③ 전용실시권자는 다음 각 호의 경우를 제외하고는",
           "호": [{"호번호": "1.", "내용": "1. 전용실시권을 실시하는 사업과 같이 이전하는 경우"}]}],
    "시행일자": "20251111", "참고자료": "[전문개정 2014.6.11]", "출처": "https://www.law.go.kr/법령/특허법/제100조",
}


def test_law_article_without_oc_uses_law_mcp(monkeypatch):
    from patent_law_mcp import law_mcp
    seen = []
    monkeypatch.setattr(law_mcp, "call", lambda tool, args: seen.append((tool, args)) or MCP_ARTICLE)
    r = get_law_article("특허법", "제100조")
    assert seen == [("get_article", {"law_name": "특허법", "no": 100})]
    assert r["found"] and r["source"] == law_mcp.SOURCE_NAME and r["article_title"] == "전용실시권"
    assert r["text"].startswith("제100조(전용실시권)\n① 특허권자는") and "\n  1. 전용실시권을" in r["text"]
    assert r["deleted"] is False and r["link"].endswith("/제100조")


def test_law_article_via_mcp_branch_and_name_mismatch(monkeypatch):
    from patent_law_mcp import law_mcp
    seen = []
    monkeypatch.setattr(law_mcp, "call", lambda tool, args: seen.append(args) or {**MCP_ARTICLE, "법령명": "특허법 시행령"})
    r = get_law_article("특허법", "15의2")
    assert seen[0] == {"law_name": "특허법", "no": 15, "branch": "2"}
    assert r["found"] is False and "특허법 시행령" in r["error"]


def test_law_article_via_mcp_deleted_and_error(monkeypatch):
    from patent_law_mcp import law_mcp
    monkeypatch.setattr(law_mcp, "call", lambda tool, args: {**MCP_ARTICLE, "조문": "제99조", "본문": "제99조 삭제 <2014.6.11>", "항": []})
    assert get_law_article("특허법", "99")["deleted"] is True

    def down(tool, args):
        raise law_mcp.LawMcpError("법제처 국가법령정보 MCP 접속 실패 (ConnectError)")
    monkeypatch.setattr(law_mcp, "call", down)
    r = get_law_article("특허법", "100")
    assert r["found"] is False and "접속 실패" in r["error"]


def test_search_laws_without_oc(monkeypatch):
    from patent_law_mcp import law_mcp
    rows = [{"MST": "283819", "법령명": "특허료 등의 징수규칙", "시행일자": "20260227", "법령구분": "총리령", "소관부처": "지식재산처"},
            {"MST": "279827", "법령명": "특허법", "시행일자": "20251111", "법령구분": "법률", "소관부처": "지식재산처"}]
    monkeypatch.setattr(law_mcp, "call", lambda tool, args: {"결과": rows})
    r = search_laws("특허법")
    assert r["found"] and r["results"][0]["name"] == "특허법" and r["results"][0]["link"].endswith("lsiSeq=279827")
    assert "LAW_OC" in search_laws("운영요령", kind="admrul")["error"]


def test_law_mcp_call_parses_envelope(monkeypatch):
    import json as _json
    import httpx as _httpx
    from patent_law_mcp import law_mcp, net
    sent = []

    def post(url, **kw):
        sent.append(_json.loads(kw["content"]))
        body = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": _json.dumps({"법령명": "특허법"})}]}}
        return _httpx.Response(200, json=body, request=_httpx.Request("POST", url))
    monkeypatch.setattr(net, "http_post", post)
    assert law_mcp.call("get_article", {"law_name": "특허법", "no": 1}) == {"법령명": "특허법"}
    assert sent[0]["method"] == "tools/call" and sent[0]["params"]["name"] == "get_article"

    def tool_error(url, **kw):
        body = {"jsonrpc": "2.0", "id": 1, "result": {"isError": True, "content": [{"type": "text", "text": "no 필요"}]}}
        return _httpx.Response(200, json=body, request=_httpx.Request("POST", url))
    monkeypatch.setattr(net, "http_post", tool_error)
    with pytest.raises(law_mcp.LawMcpError, match="no 필요"):
        law_mcp.call("get_article", {})


def test_get_law_article_picks_exact_law_and_formats(fake_http, monkeypatch):
    monkeypatch.setenv("LAW_OC", "me")
    fake_http.routes["lawSearch.do"] = (200, fixture_text("law_search.json"))
    fake_http.routes["lawService.do"] = (200, fixture_text("law_article.json"))
    r = get_law_article("특허법", "제100조")
    assert r["found"] and r["law_name"] == "특허법" and r["article_title"] == "전용실시권"
    assert "① 특허권자는" in r["text"] and "  2. 상속이나" in r["text"]
    assert "제6장" not in r["text"]
    service_params = fake_http.calls[1][1]
    assert service_params["MST"] == "222" and service_params["JO"] == "010000" and service_params["OC"] == "me"
    # API 상세링크에는 서버 OC가 들어 있으므로 응답에는 OC 없는 공개 원문 주소만 내보낸다
    assert r["link"] == "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=222"
    assert "OC=" not in str(r) and "me&" not in str(r)
    assert all("OC=" not in m.get("link", "") for m in search_laws("특허법")["results"])


def test_law_api_error_message(fake_http, monkeypatch):
    monkeypatch.setenv("LAW_OC", "me")
    fake_http.routes["lawSearch.do"] = (200, '{"result": "사용자 정보 검증에 실패하였습니다.", "msg": "IP를 등록해 주세요."}')
    r = search_laws("특허법")
    assert r["found"] is False and "검증에 실패" in r["error"]


def test_http_client_logs_do_not_expose_query_keys():
    import logging

    from patent_law_mcp import net  # noqa: F401  (import 시 로거 수준 설정)

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


def _google_page(start, n=10):
    rows = ",".join(
        '{"patent": {"title": "특허 %d", "publication_number": "KR10%07dB1", "filing_date": "%d-01-01"}}' % (i, 1000000 + i, 2010 if i % 2 else 2011)
        for i in range(start, start + n)
    )
    return '{"results": {"total_num_results": 100, "cluster": [{"result": [%s]}]}}' % rows


def test_google_paging_has_no_gaps_with_small_page_size(fake_http, monkeypatch):
    # 리뷰 1: page_size가 10보다 작아도 쪽을 넘길 때 빠지는 결과가 없어야 한다
    pages = {}

    def handler(url, **kw):
        import httpx
        page = int(kw["params"]["url"].split("page=")[1].split("&")[0])
        pages[page] = pages.get(page, 0) + 1
        return httpx.Response(200, text=_google_page(page * 10), request=httpx.Request("GET", url))

    from patent_law_mcp import net
    monkeypatch.setattr(net, "http_get", handler)
    titles = []
    for p in (1, 2, 3):
        titles += [x["title"] for x in search_patents("떡", page=p, page_size=4)["results"]]
    assert titles == [f"특허 {i}" for i in range(12)]  # 0..11 연속, 빠짐·중복 없음
    assert set(pages) == {0, 1}  # 3쪽(8~11)은 Google 0·1쪽에 걸쳐 받음


def test_google_refresh_bypasses_cache(fake_http, monkeypatch, tmp_path):
    # 리뷰 2: refresh=True면 Google 결과도 캐시를 무시한다
    monkeypatch.setenv("PATENT_LAW_MCP_CACHE", str(tmp_path / "c.sqlite3"))
    fake_http.routes["patents.google.com/xhr/query"] = (200, GOOGLE_JSON)
    search_patents("떡")
    search_patents("떡")
    assert len(fake_http.calls) == 1
    search_patents("떡", refresh=True)
    assert len(fake_http.calls) == 2


def test_google_year_filter_is_honest(fake_http):
    # 리뷰 3: 연도 거름은 받은 쪽 안에서만 — 전체 건수를 그대로 내지 않고 다른 쪽에 더 있을 수 있다고 알린다
    fake_http.routes["patents.google.com/xhr/query"] = (200, GOOGLE_JSON)
    r = search_patents("떡", year=2010)
    assert r["total_count"] is None and "다른 쪽" in r["year_filter_note"]


def test_kipris_failure_falls_back_to_google(fake_http, monkeypatch):
    # 리뷰 4: 본인 키 한도 초과 등으로 KIPRIS가 거부해도 Google로 대신 검색한다
    monkeypatch.setenv("KIPRIS_API_KEY", "quota-exceeded")
    fake_http.routes["getWordSearch"] = (200, "<response><header><resultCode>22</resultCode><resultMsg>LIMITED NUMBER OF SERVICE REQUESTS EXCEEDS</resultMsg></header></response>")
    fake_http.routes["patents.google.com/xhr/query"] = (200, GOOGLE_JSON)
    r = search_patents("떡")
    assert r["found"] is True and "KIPRIS 실패로 대체" in r["source"] and "EXCEEDS" in r["kipris_error"]


def test_shared_server_key_is_labeled_and_quota_help_points_to_own_key(fake_http, monkeypatch):
    # 원격 배포에 운영자가 넣은 공용 키: 사용자는 키 없이 공식 검색, 한도가 차면 Google 대체 + '본인 키를 보내라' 안내
    from patent_law_mcp.config import request_kipris_key, settings
    monkeypatch.setenv("KIPRIS_API_KEY", "org-key")
    token = request_kipris_key.set("")  # 원격 요청인데 사용자가 키를 보내지 않음
    try:
        assert settings.kipris_key_source == "server"
        fake_http.routes["getWordSearch"] = (200, fixture_text("kipris_search.xml"))
        r = search_patents("떡")
        assert r["source"] == "KIPRIS Plus 공식 Open API" and r["key_used"] == "서버 공용(기관) 키"

        fake_http.routes.clear()
        fake_http.routes["getWordSearch"] = (200, "<response><header><resultCode>22</resultCode><resultMsg>LIMITED NUMBER OF SERVICE REQUESTS EXCEEDS</resultMsg></header></response>")
        fake_http.routes["patents.google.com/xhr/query"] = (200, GOOGLE_JSON)
        r = search_patents("떡", refresh=True)
        assert r["found"] and "KIPRIS 실패로 대체" in r["source"]
        assert "공용(기관) KIPRIS 키" in r["kipris_error"] and "x-api-key" in r["kipris_error"] and "org-key" not in str(r)
    finally:
        request_kipris_key.reset(token)


def test_key_source_local_and_user(monkeypatch):
    from patent_law_mcp.config import request_kipris_key, settings
    assert settings.kipris_key_source == ""
    monkeypatch.setenv("KIPRIS_API_KEY", "mine")
    assert settings.kipris_key_source == "user"  # 로컬 실행의 환경변수 키는 본인 키
    token = request_kipris_key.set("header-key")
    try:
        assert settings.kipris_key_source == "user" and settings.kipris_api_key == "header-key"
    finally:
        request_kipris_key.reset(token)


@pytest.mark.parametrize("body, label, expected", [
    ("제15조의2(예시) 본문", "제15조의2", True),
    ("제15조의2(예시) 본문", None, True),
    ("제15조(예시) 본문", "제15조의2", False),
    ("제15조의3(예시) 본문", None, False),
    ("제15조의3(예시) 본문", "제15조의3", False),
    ("번호 없는 본문", "제15조의2", True),
    ("번호 없는 본문", None, False),
])
def test_law_mcp_checks_branch_and_body_before_caching(monkeypatch, body, label, expected):
    from patent_law_mcp import cache, law_mcp
    saved = []
    monkeypatch.setattr(cache, "get", lambda *a, **kw: None)
    monkeypatch.setattr(cache, "put", lambda *a: saved.append(a))
    monkeypatch.setattr(law_mcp, "call", lambda *_: {**MCP_ARTICLE, "조문": label, "본문": body, "항": []})
    result = get_law_article("특허법", "제15조의2")
    assert result["found"] is expected
    assert bool(saved) is expected
    if expected:
        assert saved[0][1].startswith("mcp:v2:")
    else:
        assert "text" not in result
