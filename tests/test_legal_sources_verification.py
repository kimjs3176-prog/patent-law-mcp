import pytest
from patent_law_mcp import legal_sources as ls

@pytest.fixture
def source(monkeypatch):
    s = {"id": "test", "name": "특허법", "kind": "law", "articles": {"제1조": []}}
    monkeypatch.setattr(ls, "load_sources", lambda: [s])
    monkeypatch.setattr(ls, "load_baseline", lambda: {"sources": {"test": {"seq": "1", "articles": {"제1조": {"sha256": ls._sha("본문"), "text": "본문"}}}}})
    return s

def current(s):
    return {"seq": "1", "effective_date": ""}, {"제1조": "본문"}

def upcoming(s):
    return {"current": {"seq": "1", "effective_date": ""}, "upcoming": []}

def fail(s):
    raise TimeoutError("mock timeout")

@pytest.mark.parametrize("fetch, future, complete", [(current, upcoming, True), (fail, upcoming, False), (current, fail, False), (fail, fail, False), (current, None, False)])
def test_verification(source, fetch, future, complete):
    r = ls.check_sources(fetch=fetch, upcoming=future)
    assert r["verification_complete"] is complete
    assert (r["summary"] == "변경 없음") is complete
    if not complete:
        assert not r["unchanged"]

def test_report(source):
    r = ls.check_sources(fetch=current, upcoming=fail)
    assert "시행예정 조회 오류" in ls.render_report(r)
    assert "mock timeout" in ls.render_report(r)

def test_scheduled(source):
    r = ls.check_sources(fetch=current, upcoming=lambda s: {**upcoming(s), "upcoming": [{"시행일자": "20990101"}]})
    assert r["summary"] == "시행예정 개정 있음"

@pytest.mark.parametrize("complete", [True, False])
def test_cache(source, monkeypatch, complete):
    r = ls.check_sources(fetch=current, upcoming=upcoming if complete else fail)
    monkeypatch.setattr(ls, "check_sources", lambda **kw: r)
    writes = []
    monkeypatch.setattr(ls.cache, "put", lambda *args: writes.append(args))
    ls.check_legal_source_updates(refresh=True)
    assert bool(writes) is complete

@pytest.mark.parametrize("data", [{"법령명": "특허법"}, {"법령명": "특허법", "현행_시행본": {"mst": "1"}}, {"법령명": "특허법", "현행_시행본": {"mst": "1"}, "시행예정": [{}]}])
def test_malformed(source, monkeypatch, data):
    monkeypatch.setattr(ls.law_mcp, "call", lambda *args: data)
    with pytest.raises(ls.LawSourceError):
        ls.upcoming_from_law_mcp(source)
