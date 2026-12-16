"""국가법령정보 원문 대조 장치 — 네트워크 없이 가짜 원문으로 점검"""

import json

import httpx
import pytest

from patent_law_mcp import legal_sources as ls

NOTICE = {"id": "notice", "kind": "admrul", "name": "업무 운영요령", "short": "고시",
          "articles": {"제9조": [{"phrase": "300만원", "policy": "exclusive_licensing.minimum_royalty_amount"}], "제10조": []}}
ART9 = "제9조(최소실시료) ① 전용실시권자는 실시료의 일부로서 300만원 이상의 금액을 계약일로부터 60일 이내에 납부하여야 한다."
ART10 = "제10조(전용실시계약의 갱신) ④ 만료되는 날을 기준으로 30일 전까지 신청해야 한다."


def _install(tmp_path, monkeypatch, source):
    src = tmp_path / "legal_sources.yaml"
    src.write_text(json.dumps({"sources": [source]}, ensure_ascii=False), encoding="utf-8")
    base = tmp_path / "legal_baseline.json"
    monkeypatch.setattr(ls, "SOURCES_FILE", src)
    monkeypatch.setattr(ls, "BASELINE_FILE", base)
    monkeypatch.setattr(ls, "load_sources", lambda path=src: ls.yaml.safe_load(src.read_text(encoding="utf-8"))["sources"])
    monkeypatch.setattr(ls, "load_baseline", lambda path=base: json.loads(base.read_text(encoding="utf-8")) if base.exists() else {"verified_on": None, "sources": {}})
    ls.update_baseline(fetch=lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": ART9, "제10조": ART10}), path=base)
    return base


@pytest.fixture
def setup(tmp_path, monkeypatch):
    return _install(tmp_path, monkeypatch, NOTICE)


@pytest.fixture
def law_setup(tmp_path, monkeypatch):
    return _install(tmp_path, monkeypatch, {**NOTICE, "id": "regulation", "kind": "law", "name": "어떤 규정"})


def test_split_articles_handles_branch_numbers_and_addenda():
    text = "제1조(목적) 이 법은...\n제81조의3(회복) ① 2개월 이내\n제82조(삭제)\n 부 칙\n제1조(시행일) 공포한 날"
    arts = ls.split_articles(text)
    assert list(arts) == ["제1조", "제81조의3", "제82조"]
    assert arts["제81조의3"].startswith("제81조의3(회복)")


def test_unchanged(setup):
    r = ls.check_sources(fetch=lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": ART9, "제10조": ART10}))
    assert r["summary"] == "변경 없음" and r["changed"] == []


def test_amount_change_is_reported_with_affected_policy(setup):
    new9 = ART9.replace("300만원", "500만원")
    r = ls.check_sources(fetch=lambda s: ({"seq": "2", "effective_date": ""}, {"제9조": new9, "제10조": ART10}))
    src = r["changed"][0]
    assert src["version_changed"] is True
    types = {f["type"] for f in src["findings"]}
    assert types == {"본문 변경", "기준값 문구 없음"}
    missing = next(f for f in src["findings"] if f["type"] == "기준값 문구 없음")
    assert "exclusive_licensing.minimum_royalty_amount" in missing["detail"]
    report = ls.render_report(r)
    assert "+" in report and "500만원" in report and "기준선을 갱신" in report


def test_version_only_change_and_deleted_article(setup):
    r = ls.check_sources(fetch=lambda s: ({"seq": "3", "effective_date": ""}, {"제9조": ART9, "제10조": ART10}))
    assert r["changed"][0]["findings"] == [] and r["changed"][0]["version_changed"]
    assert "감시 조문 본문은 그대로" in ls.render_report(r)
    gone = ls.check_sources(fetch=lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": ART9}))
    assert gone["changed"][0]["findings"][0]["type"] == "조문 없음"


def test_phrase_match_ignores_inserted_spaces(setup):
    spaced = ART9.replace("300만원", "300만 원")
    r = ls.check_sources(fetch=lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": spaced, "제10조": ART10}))
    assert not any(f["type"] == "기준값 문구 없음" for c in r["changed"] for f in c["findings"])


def test_fetch_error_is_not_silent(setup):
    def boom(s):
        raise ls.LawSourceError("화면 구조 변경")
    r = ls.check_sources(fetch=boom)
    assert r["summary"] == "점검 오류 있음" and "화면 구조 변경" in r["errors"][0]["error"]


def test_update_refuses_when_watched_article_missing(setup):
    with pytest.raises(ls.LawSourceError, match="제10조"):
        ls.update_baseline(fetch=lambda s: ({"seq": "4", "effective_date": ""}, {"제9조": ART9}), path=setup)


def test_resolve_version_parsers():
    law = {"kind": "law", "name": "특허법"}
    v = ls.resolve_version(law, get=lambda u: "var lsiSeq : '279827', efYd : '20251111'")
    assert v == {"seq": "279827", "effective_date": "20251111"}
    adm = {"kind": "admrul", "name": "고시"}
    assert ls.resolve_version(adm, get=lambda u: '<input id="admRulSeq" value="2100000267008" />')["seq"] == "2100000267008"
    with pytest.raises(ls.LawSourceError):
        ls.resolve_version(law, get=lambda u: "<html>점검 중</html>")


def test_bundled_baseline_covers_every_watched_article():
    base = json.loads(ls.BASELINE_FILE.read_text(encoding="utf-8"))
    assert base["verified_on"]
    for s in ls.load_sources():
        arts = base["sources"][s["id"]]["articles"]
        assert set(s["articles"]) <= set(arts), s["id"]
        for art, phrases in s["articles"].items():
            for p in phrases or []:
                assert p["phrase"].replace(" ", "") in arts[art]["text"].replace(" ", ""), (s["id"], art, p["phrase"])


def test_audit_block_shows_verified_on():
    from patent_law_mcp.tools.national_disposal import plan_national_disposal

    assert plan_national_disposal("non_exclusive")["legal_audit_basis"]["source_text_verified_on"]


def test_partial_update_keeps_global_date_at_oldest(setup, monkeypatch):
    # 리뷰 7: --only로 일부만 갱신해도 전체 대조일은 가장 오래된 법령 기준
    base = json.loads(setup.read_text(encoding="utf-8"))
    base["sources"]["other"] = {"name": "다른 법령", "verified_on": "2020-01-01", "articles": {}}
    setup.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    ls.update_baseline(ids=["notice"], fetch=lambda s: ({"seq": "9", "effective_date": ""}, {"제9조": ART9, "제10조": ART10}), path=setup)
    after = json.loads(setup.read_text(encoding="utf-8"))
    assert after["verified_on"] == "2020-01-01" and after["sources"]["notice"]["verified_on"] != "2020-01-01"


def _resp(status, text="ok"):
    return httpx.Response(status, text=text, request=httpx.Request("GET", "https://www.law.go.kr/"))


def test_transient_errors_are_retried():
    calls, slept = [], []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("Connection reset by peer")
        if len(calls) == 2:
            return _resp(503)
        return _resp(200, "본문")

    assert ls._with_retry(flaky, sleep=slept.append) == "본문"
    assert len(calls) == 3 and len(slept) == 2


def test_non_transient_errors_are_not_retried():
    calls = []

    def not_found():
        calls.append(1)
        return _resp(404)

    with pytest.raises(httpx.HTTPStatusError):
        ls._with_retry(not_found, sleep=lambda _: None)
    assert len(calls) == 1


def test_retry_gives_up_after_limit():
    calls = []

    def down():
        calls.append(1)
        raise httpx.ConnectError("reset")

    with pytest.raises(httpx.ConnectError):
        ls._with_retry(down, sleep=lambda _: None)
    assert len(calls) == 3


def test_network_failure_is_reported_as_unchecked(setup):
    def reset(s):
        raise httpx.ConnectError("Connection reset by peer")
    r = ls.check_sources(fetch=reset)
    assert r["summary"] == "확인 불가 — 원문 접속 실패" and r["network_error_only"]
    assert r["unchanged"] == [] and len(r["unchecked"]) == len(r["errors"]) > 0


def test_structure_error_is_not_network_only(setup):
    def boom(s):
        raise ls.LawSourceError("화면 구조 변경")
    r = ls.check_sources(fetch=boom)
    assert not r["network_error_only"] and r["unchecked"]


def _upcoming(seq, scheduled=()):
    return lambda s: {"current": {"seq": seq, "effective_date": "20251001"}, "upcoming": list(scheduled), "detail": {}, "url": "u"}


def test_upcoming_changes_are_reported(law_setup):
    ok = lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": ART9, "제10조": ART10})
    r = ls.check_sources(fetch=ok, upcoming=_upcoming("1", [{"시행일자": "20270101", "제개정구분": "일부개정"}]))
    assert r["upcoming_changes"] and r["upcoming_changes"][0]["scheduled"][0]["시행일자"] == "20270101"
    assert "시행예정 개정" in ls.render_report(r) and "20270101" in ls.render_report(r)


def test_version_fallback_when_page_unreachable(law_setup):
    def reset(s):
        raise httpx.ConnectError("Connection reset by peer")
    same = ls.check_sources(fetch=reset, upcoming=_upcoming("1"))
    assert "미확인" in same["summary"] and not same["errors"] and not same["unchanged"]
    assert same["complete"] is False and same["unchecked"] == ["어떤 규정"]
    assert same["partial"][0]["status"].startswith("버전만 확인")
    assert "현행 버전만 확인" in ls.render_report(same)
    moved = ls.check_sources(fetch=reset, upcoming=_upcoming("2"))
    c = moved["changed"][0]
    assert c["version_changed"] and c["status"].startswith("버전 변경") and "법제처" in c["checked_by"]
    assert "확인 방법" in ls.render_report(moved)


def test_upcoming_failure_does_not_block_check(law_setup):
    def down(s):
        raise RuntimeError("mcp down")
    ok = lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": ART9, "제10조": ART10})
    r = ls.check_sources(fetch=ok, upcoming=down)
    assert "미확인" in r["summary"] and r["upcoming_errors"]
    assert r["unchanged"] == ["어떤 규정"] and r["complete"] is False
    assert "시행예정 조회 실패" in ls.render_report(r) and "mcp down" in ls.render_report(r)


def test_upcoming_retry_after_full_check_recovers(law_setup):
    # 일시 장애(DNS 등)로 첫 조회가 실패해도 전체 점검 후 재시도에서 회복되면 미확인으로 남지 않음
    calls = []

    def flaky(s):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("법제처 국가법령정보 MCP 접속 실패 (ConnectError: [Errno -5] No address associated with hostname)")
        return _upcoming("2", [{"시행일자": "20270101", "제개정구분": "일부개정"}])(s)

    ok = lambda s: ({"seq": "2", "effective_date": ""}, {"제9조": ART9, "제10조": ART10})
    r = ls.check_sources(fetch=ok, upcoming=flaky)
    assert len(calls) == 2
    assert r["upcoming_errors"] == [] and r["complete"] is True
    assert r["changed"] and r["upcoming_changes"][0]["scheduled"][0]["시행일자"] == "20270101"
    assert r["summary"] == "변경 있음 — 원문 검토 필요"  # 종료 코드 1(이슈만 갱신)에 해당


def test_upcoming_retry_still_failing_keeps_error(law_setup):
    calls = []

    def down(s):
        calls.append(1)
        raise RuntimeError(f"mcp down {len(calls)}")

    ok = lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": ART9, "제10조": ART10})
    r = ls.check_sources(fetch=ok, upcoming=down)
    assert len(calls) == 2  # 전체 점검 후 한 번만 더 시도
    assert r["complete"] is False and "mcp down 2" in r["upcoming_errors"][0]["error"]
    assert "시행예정 조회 실패" in ls.render_report(r)


def test_upcoming_retry_recovers_version_fallback(law_setup):
    # 원문 조회까지 실패한 법령도 재시도로 회복된 현행 버전으로 대조해 오류에서 부분 확인으로 옮김
    calls = []

    def flaky(s):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("DNS 실패")
        return _upcoming("2")(s)

    def reset(s):
        raise httpx.ConnectError("Connection reset by peer")

    r = ls.check_sources(fetch=reset, upcoming=flaky)
    assert r["upcoming_errors"] == [] and r["errors"] == []
    assert r["partial"][0]["version_changed"] is True and r["changed"][0]["id"] == "regulation"
    assert r["complete"] is False  # 조문 본문은 여전히 미확인


def test_upcoming_is_skipped_for_admin_rules(setup):
    def never(s):
        raise AssertionError("행정규칙은 법제처 MCP 시행예정 조회 대상이 아님")
    ok = lambda s: ({"seq": "1", "effective_date": ""}, {"제9조": ART9, "제10조": ART10})
    assert ls.check_sources(fetch=ok, upcoming=never)["upcoming_errors"] == []


def test_upcoming_from_law_mcp_rejects_other_law(monkeypatch):
    monkeypatch.setattr(ls.law_mcp, "call", lambda tool, args: {"법령명": "다른 법", "현행_시행본": {"mst": "9"}, "시행예정": []})
    with pytest.raises(ls.LawSourceError, match="다른 법령"):
        ls.upcoming_from_law_mcp({"name": "특허법"})
    monkeypatch.setattr(ls.law_mcp, "call", lambda tool, args: {"법령명": "특허법", "현행_시행본": {"mst": "279827", "ef_yd": "20251111"},
                                                                "시행예정": [{"시행일자": "20270101"}], "출처": "x"})
    r = ls.upcoming_from_law_mcp({"name": "특허법"})
    assert r["current"] == {"seq": "279827", "effective_date": "20251111"} and r["upcoming"][0]["시행일자"] == "20270101"


@pytest.mark.parametrize("ids", [[], ["unknown"], ["notice", "unknown"]])
def test_unknown_selection_is_rejected_before_check_or_write(setup, ids):
    old = setup.read_bytes()

    def unexpected(_):
        pytest.fail("잘못된 ID로 원문 조회를 시작하면 안 됨")

    with pytest.raises(ls.LawSourceError, match="점검 ID"):
        ls.check_sources(ids=ids, fetch=unexpected)
    with pytest.raises(ls.LawSourceError, match="점검 ID"):
        ls.update_baseline(ids=ids, fetch=unexpected, path=setup)
    assert setup.read_bytes() == old


@pytest.mark.parametrize("failure", ["body", "upcoming", None])
def test_mcp_caches_only_complete_checks(law_setup, monkeypatch, failure):
    saved = []

    def fetch(_):
        if failure == "body":
            raise httpx.ConnectError("test")
        return {"seq": "1", "effective_date": ""}, {"제9조": ART9, "제10조": ART10}

    def upcoming(_):
        if failure == "upcoming":
            raise ls.LawSourceError("test")
        return _upcoming("1")(_)

    real_check = ls.check_sources
    monkeypatch.setattr(ls, "check_sources", lambda **_: real_check(fetch=fetch, upcoming=upcoming))
    monkeypatch.setattr(ls.cache, "get", lambda *_args, **_kw: {"summary": "변경 없음"})  # 이전 포맷은 무시
    monkeypatch.setattr(ls.cache, "put", lambda *args: saved.append(args))
    result = ls.check_legal_source_updates()
    assert result["complete"] == (failure is None)
    assert bool(saved) == (failure is None)
    if saved:
        assert saved[0][1].startswith("v2:")


def test_cache_key_changes_even_if_baseline_date_stays_the_same(law_setup, monkeypatch):
    keys = []
    monkeypatch.setattr(ls.cache, "get", lambda _ns, key, **_kw: keys.append(key) or {"complete": True})
    ls.check_legal_source_updates()
    baseline = json.loads(law_setup.read_text())
    baseline["sources"]["regulation"]["seq"] = "2"
    law_setup.write_text(json.dumps(baseline))
    ls.check_legal_source_updates()
    assert len(set(keys)) == 2


@pytest.mark.parametrize("bad", [None, {}, ["bad item"], [{"제개정구분": "일부개정"}]])
def test_invalid_upcoming_list_is_not_taken_for_empty(monkeypatch, bad):
    monkeypatch.setattr(ls.law_mcp, "call", lambda *_: {
        "법령명": "특허법", "현행_시행본": {"mst": "279827"}, "시행예정": bad,
    })
    with pytest.raises(ls.LawSourceError, match="응답 형식"):
        ls.upcoming_from_law_mcp({"name": "특허법"})
