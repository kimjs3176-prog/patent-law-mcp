"""국가법령정보센터 원문 정기 대조

정책 YAML의 기준값이 기대는 법령·고시 조문(policies/legal_sources.yaml)을 국가법령정보센터의 현재 시행 원문과 비교합니다.

- 기준선: policies/legal_baseline.json (마지막으로 사람이 대조·확인한 버전과 조문 본문)
- check_sources(): 버전 변경, 감시 조문 본문 변경·삭제, 기준값 문구(phrases) 누락을 찾아 보고
- update_baseline(): 변경을 검토·반영한 뒤 기준선을 현재 원문으로 갱신

인증키(LAW_OC) 없이 공개 웹 화면을 읽습니다. 화면 구조가 바뀌면 오류로 알립니다 (조용히 '변경 없음'으로 처리하지 않음).
"""

import contextvars
import difflib
import hashlib
import json
import re
import time
import urllib.parse

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import yaml
from bs4 import BeautifulSoup

from patent_law_mcp import cache, law_mcp, net
from patent_law_mcp.config import today_kst

POLICY_DIR = Path(__file__).parent / "policies"
SOURCES_FILE = POLICY_DIR / "legal_sources.yaml"
BASELINE_FILE = POLICY_DIR / "legal_baseline.json"
SITE = "https://www.law.go.kr"
_HEAD = re.compile(r"(?m)^\s*(제\s*\d+\s*조(?:\s*의\s*\d+)?)\s*\(([^)\n]{1,60})\)")
_ADDENDA = re.compile(r"(?m)^\s*부\s*칙")
MAX_DIFF_LINES = 40
MAX_WORKERS = 4  # 동시에 조회할 법령 수. 하나씩 하면 원격 서버의 요청 시간 한도 안에 목록 끝까지 못 간다


class LawSourceError(RuntimeError):
    """원문을 받지 못했거나 화면 구조가 예상과 다를 때"""


# ---------------------------------------------------------------- 원문 수집
RETRY_DELAYS = net.RETRY_DELAYS
_is_transient = net.is_transient


def _with_retry(fn: Callable[[], httpx.Response], sleep: Callable[[float], None] = time.sleep) -> str:
    return net.request_with_retry(fn, sleep=sleep)


def _get(url: str) -> str:
    return _with_retry(lambda: net.http_get(url, timeout=40, follow_redirects=True))


def _post(url: str, data: Dict[str, str]) -> str:
    return _with_retry(lambda: net.http_post(url, data=data, timeout=60))


def _page_url(source: Dict[str, Any]) -> str:
    kind = "법령" if source["kind"] == "law" else "행정규칙"
    return f"{SITE}/{kind}/{urllib.parse.quote(source['name'].replace(' ', ''))}"


def resolve_version(source: Dict[str, Any], get: Callable[[str], str] = _get) -> Dict[str, str]:
    """현재 시행 중인 버전의 식별자(법령 lsiSeq·efYd, 행정규칙 admRulSeq)를 찾습니다."""
    html = get(_page_url(source))
    if source["kind"] == "law":
        seq = re.search(r"lsiSeq\s*[:=]\s*'?(\d+)", html)
        ef = re.search(r"efYd\s*[:=]\s*'?(\d{8})", html)
        if not (seq and ef):
            raise LawSourceError(f"{source['name']}: 법령 화면에서 lsiSeq·efYd를 찾지 못했습니다 (화면 구조 변경 가능).")
        return {"seq": seq.group(1), "effective_date": ef.group(1)}
    seq = re.search(r'id="admRulSeq"\s+value="(\d+)"', html) or re.search(r'admRulSeq\s*:\s*"(\d+)"', html)
    if not seq:
        raise LawSourceError(f"{source['name']}: 행정규칙 화면에서 admRulSeq를 찾지 못했습니다 (화면 구조 변경 가능).")
    return {"seq": seq.group(1), "effective_date": ""}


def _to_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    return soup.get_text("\n")


def split_articles(text: str) -> Dict[str, str]:
    """본문 텍스트를 '제N조'·'제N조의M' 단위로 나눕니다 (부칙 이후는 제외, 공백 정규화)."""
    cut = _ADDENDA.search(text)
    if cut:
        text = text[: cut.start()]
    marks = list(_HEAD.finditer(text))
    out: Dict[str, str] = {}
    for i, m in enumerate(marks):
        key = re.sub(r"\s+", "", m.group(1))
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.setdefault(key, re.sub(r"\s+", " ", text[m.start():end]).strip())
    return out


def fetch_articles(source: Dict[str, Any], version: Dict[str, str], post: Callable[[str, Dict[str, str]], str] = _post) -> Dict[str, str]:
    if source["kind"] == "law":
        html = post(f"{SITE}/LSW/lsInfoR.do", {
            "lsiSeq": version["seq"], "efYd": version["effective_date"], "chrClsCd": "010202", "ancYnChk": "0",
        })
    else:
        html = post(f"{SITE}/LSW/admRulLsInfoR.do", {"admRulSeq": version["seq"]})
    articles = split_articles(_to_text(html))
    if not articles:
        raise LawSourceError(f"{source['name']}: 본문에서 조문을 찾지 못했습니다 (화면 구조 변경 가능).")
    return articles


def fetch_current(source: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, str]]:
    version = resolve_version(source)
    return version, fetch_articles(source, version)


# ---------------------------------------------------------------- 기준선 비교
def load_sources(path: Path = SOURCES_FILE) -> List[Dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list) or not sources:
        raise LawSourceError(f"{path.name}에 sources 목록이 없습니다.")
    return sources


def _select_sources(ids: Optional[List[str]]) -> List[Dict[str, Any]]:
    sources = load_sources()
    if ids is None:
        return sources
    unknown = set(ids) - {s["id"] for s in sources}
    if unknown or not ids:
        raise LawSourceError("알 수 없거나 비어 있는 법령 점검 ID: " + (", ".join(sorted(unknown)) or "(없음)"))
    return [s for s in sources if s["id"] in ids]


def load_baseline(path: Path = BASELINE_FILE) -> Dict[str, Any]:
    if not path.exists():
        return {"verified_on": None, "sources": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _diff(old: str, new: str) -> List[str]:
    split = lambda s: re.split(r"(?<=[.。)])\s+|\s(?=[①-⑳])|\s(?=\d+\.\s)", s)  # noqa: E731
    lines = list(difflib.unified_diff(split(old), split(new), "기준선", "현재", lineterm="", n=0))
    return lines[:MAX_DIFF_LINES] + (["… (생략)"] if len(lines) > MAX_DIFF_LINES else [])


def compare_source(
    source: Dict[str, Any], base: Optional[Dict[str, Any]], version: Dict[str, str], articles: Dict[str, str]
) -> Dict[str, Any]:
    """한 법령의 현재 원문을 기준선과 비교한 결과."""
    short = source.get("short", source["name"])
    findings: List[Dict[str, Any]] = []
    base = base or {}
    base_articles = base.get("articles", {})
    version_changed = bool(base) and base.get("seq") != version["seq"]

    for art, phrases in (source.get("articles") or {}).items():
        current = articles.get(art)
        label = f"{short} {art}"
        if current is None:
            findings.append({"article": label, "type": "조문 없음", "detail": "현재 원문에서 이 조문을 찾지 못했습니다 (삭제·이동 가능)."})
            continue
        old = base_articles.get(art)
        if old is None:
            findings.append({"article": label, "type": "기준선 없음", "detail": "기준선에 이 조문이 없습니다. 원문을 확인한 뒤 --update로 기준선에 넣으십시오."})
        elif old["sha256"] != _sha(current):
            findings.append({"article": label, "type": "본문 변경", "detail": "기준선과 본문이 다릅니다.", "diff": _diff(old["text"], current)})
        for p in phrases or []:
            if re.sub(r"\s+", "", p["phrase"]) not in re.sub(r"\s+", "", current):  # 링크 등으로 끼어든 공백 무시
                findings.append({
                    "article": label, "type": "기준값 문구 없음",
                    "detail": f"'{p['phrase']}' 문구가 원문에 없습니다. 영향 받는 값: {p['policy']}",
                })

    status = "변경 있음" if findings or version_changed else "변경 없음"
    if not base:
        status = "기준선 없음"
    return {
        "id": source["id"],
        "name": source["name"],
        "status": status,
        "baseline_version": {k: base.get(k) for k in ("seq", "effective_date", "verified_on")} if base else None,
        "current_version": version,
        "version_changed": version_changed,
        "findings": findings,
        "url": _page_url(source),
    }


def upcoming_from_law_mcp(source: Dict[str, Any]) -> Dict[str, Any]:
    """법제처 국가법령정보 MCP로 현행 시행본(mst)과 공포됐지만 아직 시행되지 않은 개정(시행예정)을 받습니다. 법령만 해당."""
    data = law_mcp.call("get_upcoming_changes", {"law_name": source["name"]})
    name = str(data.get("법령명") or "")
    if re.sub(r"\s+", "", name) != re.sub(r"\s+", "", source["name"]):
        raise LawSourceError(f"{source['name']}: 법제처 MCP가 다른 법령({name or '없음'})을 돌려주었습니다.")
    cur = data.get("현행_시행본")
    scheduled = data.get("시행예정")
    if (not isinstance(cur, dict) or not str(cur.get("mst") or "").isdigit()
            or not isinstance(scheduled, list)
            or any(not isinstance(item, dict) or not item.get("시행일자") for item in scheduled)):
        raise LawSourceError(f"{source['name']}: 현행 버전 또는 시행예정 목록의 응답 형식이 올바르지 않습니다.")
    return {
        "current": {"seq": str(cur["mst"]), "effective_date": str(cur.get("ef_yd") or cur.get("시행일자") or "")},
        "upcoming": scheduled,
        "detail": {k: v for k, v in data.items() if k not in ("안내", "법령명", "법령ID", "현행_시행본", "시행예정", "출처")},
        "url": data.get("출처", ""),
    }


def _version_only_result(source: Dict[str, Any], base: Optional[Dict[str, Any]], current: Dict[str, str]) -> Dict[str, Any]:
    """원문 화면을 받지 못했을 때 법제처 MCP의 현행 버전(mst)만으로 판단한 결과."""
    changed = bool(base) and base.get("seq") != current["seq"]
    return {
        "id": source["id"],
        "name": source["name"],
        "status": "버전 변경 — 원문 검토 필요" if changed else "버전만 확인 — 원문 미확인",
        "version_changed": changed,
        "current_version": current,
        "baseline_version": {k: base.get(k) for k in ("seq", "effective_date", "verified_on")} if base else None,
        "findings": [],
        "checked_by": "법제처 국가법령정보 MCP 현행 버전 대조 (원문 화면 접속 실패로 조문 본문은 비교하지 못함)",
        "url": _page_url(source),
    }


def _attempt(fn: Callable[[Dict[str, Any]], Any], source: Dict[str, Any]) -> Tuple[Any, Optional[Exception]]:
    try:
        return fn(source), None
    except Exception as e:  # noqa: BLE001 — 법령 하나 실패가 전체 점검을 막지 않도록
        return None, e


def _collect(
    sources: List[Dict[str, Any]], fetch: Callable[[Dict[str, Any]], Any], upcoming: Optional[Callable[[Dict[str, Any]], Any]]
) -> List[Tuple[Tuple[Any, Optional[Exception]], Tuple[Any, Optional[Exception]]]]:
    """법령마다 (시행예정 조회 결과, 원문 조회 결과)를 동시에 받아 목록 순서대로 돌려줍니다."""
    def work(s: Dict[str, Any]) -> Tuple[Tuple[Any, Optional[Exception]], Tuple[Any, Optional[Exception]]]:
        ahead = _attempt(upcoming, s) if upcoming and s["kind"] == "law" else (None, None)
        return ahead, _attempt(fetch, s)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        # 요청 처리 시간 한도(contextvar)가 작업 스레드에서도 보이도록 컨텍스트를 복사해 넘긴다
        jobs = [pool.submit(contextvars.copy_context().run, work, s) for s in sources]
        return [j.result() for j in jobs]


def check_sources(
    ids: Optional[List[str]] = None,
    fetch: Callable[[Dict[str, Any]], Tuple[Dict[str, str], Dict[str, str]]] = fetch_current,
    upcoming: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """upcoming을 주면(법령만) 시행예정 개정을 함께 보고, 원문 화면을 못 받은 법령은 현행 버전 번호로라도 대조합니다."""
    sources = _select_sources(ids)
    baseline = load_baseline()
    results, partial, errors, upcoming_changes, upcoming_errors = [], [], [], [], []
    upcoming_failed: List[Dict[str, Any]] = []

    def record_upcoming(s: Dict[str, Any], info: Dict[str, Any]) -> None:
        if info["upcoming"]:
            upcoming_changes.append({"id": s["id"], "name": s["name"], "scheduled": info["upcoming"],
                                     "detail": info.get("detail") or {}, "url": info.get("url", "")})

    for s, ((info, ahead_error), (fetched, e)) in zip(sources, _collect(sources, fetch, upcoming)):
        base = baseline["sources"].get(s["id"])
        if ahead_error is not None:  # 시행예정 확인 실패는 본 점검을 막지 않음
            upcoming_errors.append({"id": s["id"], "name": s["name"], "error": f"{type(ahead_error).__name__}: {ahead_error}"[:200]})
            upcoming_failed.append(s)
        elif info is not None:
            record_upcoming(s, info)
        if e is not None:
            details = {"id": s["id"], "name": s["name"], "error": f"{type(e).__name__}: {e}"[:300],
                       "transient": _is_transient(e)}
            current = (info or {}).get("current") or {}
            if current.get("seq"):
                partial.append({**_version_only_result(s, base, current), "error": details["error"]})
            else:
                errors.append(details)
            continue
        version, articles = fetched
        results.append(compare_source(s, base, version, articles))
    # 시행예정 조회가 일시 장애(DNS 이름 해석 실패 등)로 실패한 법령은 전체 점검을 마친 뒤 한 번 더
    # 시도합니다. 점검에 걸린 시간만큼 간격이 벌어져 짧은 장애는 회복된 뒤 다시 확인할 수 있습니다.
    # 재시도까지 실패하면 미확인으로 남겨 지금처럼 점검 불완전으로 표시합니다.
    for s in upcoming_failed:
        try:
            info = upcoming(s)  # type: ignore[misc] — upcoming_failed는 upcoming이 있을 때만 채워짐
        except Exception as e:  # noqa: BLE001
            for err in upcoming_errors:
                if err["id"] == s["id"]:
                    err["error"] = f"{type(e).__name__}: {e}"[:200]
            continue
        upcoming_errors = [err for err in upcoming_errors if err["id"] != s["id"]]
        record_upcoming(s, info)
        # 원문까지 못 받아 오류로 남은 법령은 회복된 조회로 현행 버전 대조라도 합니다.
        current = info.get("current") or {}
        failed = next((e for e in errors if e["id"] == s["id"]), None)
        if failed is not None and current.get("seq"):
            errors.remove(failed)
            base = baseline["sources"].get(s["id"])
            partial.append({**_version_only_result(s, base, current), "error": failed["error"]})
    changed = [r for r in results if r["status"] != "변경 없음"] + [r for r in partial if r["version_changed"]]
    complete = not (errors or partial or upcoming_errors)
    network_only = bool(errors) and not (results or partial) and all(e["transient"] for e in errors)
    if network_only and not results:
        summary = "확인 불가 — 원문 접속 실패"
    elif errors:
        summary = "점검 오류 있음"
    elif not complete:
        summary = "일부 미확인 — 원문·시행예정 확인 필요"
    elif changed:
        summary = "변경 있음 — 원문 검토 필요"
    elif upcoming_changes:
        summary = "시행예정 개정 있음 — 검토 필요"
    else:
        summary = "변경 없음"
    return {
        "checked_on": today_kst().isoformat(),
        "baseline_verified_on": baseline.get("verified_on"),
        "summary": summary,
        "complete": complete,
        "changed": changed,
        "partial": partial,
        "unchanged": [r["name"] for r in results if r["status"] == "변경 없음"],
        "unchecked": [e["name"] for e in errors + partial],
        "errors": errors,
        "network_error_only": network_only,
        "upcoming_changes": upcoming_changes,
        "upcoming_errors": upcoming_errors,
    }


def update_baseline(
    ids: Optional[List[str]] = None,
    fetch: Callable[[Dict[str, Any]], Tuple[Dict[str, str], Dict[str, str]]] = fetch_current,
    path: Path = BASELINE_FILE,
) -> Dict[str, Any]:
    """현재 원문으로 기준선을 갱신합니다. 원문 검토와 정책 YAML 반영을 마친 뒤에만 실행하십시오."""
    baseline = load_baseline(path)
    updated = []
    for s in _select_sources(ids):
        version, articles = fetch(s)
        missing = [a for a in (s.get("articles") or {}) if a not in articles]
        if missing:
            raise LawSourceError(f"{s['name']}: 감시 조문 {', '.join(missing)}이(가) 원문에 없습니다. legal_sources.yaml을 먼저 고치십시오.")
        baseline["sources"][s["id"]] = {
            "name": s["name"],
            "verified_on": today_kst().isoformat(),
            **version,
            "articles": {a: {"sha256": _sha(articles[a]), "text": articles[a]} for a in (s.get("articles") or {})},
        }
        updated.append(s["name"])
    # 전체 대조일은 가장 오래 대조한 법령의 날짜 — --only로 일부만 갱신해도 나머지가 오늘 대조한 것처럼 보이지 않게
    old_global = baseline.get("verified_on")
    per_source = [v.get("verified_on") or old_global for v in baseline["sources"].values()]
    per_source = [d for d in per_source if d]
    baseline["verified_on"] = min(per_source) if per_source else today_kst().isoformat()
    path.write_text(json.dumps(baseline, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return {"updated": updated, "verified_on": baseline["verified_on"]}


def render_report(result: Dict[str, Any]) -> str:
    """점검 결과를 이슈 본문용 마크다운으로."""
    out = [
        "## 국가법령정보 원문 점검 결과",
        "",
        f"- 점검일: {result['checked_on']} · 기준선 대조일: {result['baseline_verified_on']}",
        f"- 결과: **{result['summary']}**",
        "",
    ]
    for r in result["changed"]:
        cur, old = r["current_version"], r["baseline_version"] or {}
        out.append(f"### [{r['name']}]({r['url']}) — {r['status']}")
        if r["version_changed"]:
            out.append(f"- 버전 변경: {old.get('seq')} ({old.get('effective_date') or '-'}) → {cur['seq']} ({cur.get('effective_date') or '-'})")
        if r.get("checked_by"):
            out.append(f"- 확인 방법: {r['checked_by']}")
        elif not r["findings"]:
            out.append("- 감시 조문 본문은 그대로입니다 (다른 조문 개정 또는 타법개정). 확인 후 기준선만 갱신하면 됩니다.")
        for f in r["findings"]:
            out.append(f"- **{f['article']}** · {f['type']} — {f['detail']}")
            if f.get("diff"):
                out += ["  ```diff", *[f"  {line}" for line in f["diff"]], "  ```"]
        out.append("")
    if result.get("partial"):
        out.append("### 현행 버전만 확인 (조문 본문 미확인)")
        for r in result["partial"]:
            old = (r["baseline_version"] or {}).get("seq") or "-"
            out.append(f"- [{r['name']}]({r['url']}): 현행 버전 {r['current_version']['seq']} / 기준선 {old} — {r['error']}")
        out.append("")
    if result.get("upcoming_changes"):
        out.append("### 시행예정 개정 (공포됐지만 아직 시행 전)")
        for u in result["upcoming_changes"]:
            dates = ", ".join(f"{x.get('시행일자', '?')} 시행({x.get('제개정구분', '')})" for x in u["scheduled"])
            out.append(f"- [{u['name']}]({u['url']}): {dates}")
        out.append("- 시행일 전에 바뀌는 조문이 정책 기준값에 영향을 주는지 미리 확인하십시오.")
        out.append("")
    if result.get("upcoming_errors"):
        out.append("### 시행예정 조회 실패 (개정 없음이 아님)")
        out += [f"- {e['name']}: {e['error']}" for e in result["upcoming_errors"]]
        out.append("")
    if result["errors"]:
        out.append("### 점검 오류")
        out += [f"- {e['name']}: {e['error']}" for e in result["errors"]]
        out.append("")
    out += [
        "### 반영 절차",
        "1. 위 링크의 원문을 읽고, 바뀐 조문이 `policies/*.yaml` 기준값·근거 조항·도구 문구에 영향을 주는지 확인합니다.",
        "2. 값이 바뀌었으면 정책 YAML과 테스트를 고칩니다 (문구에 적힌 '영향 받는 값'부터).",
        "3. `uv run python scripts/check_law_sources.py --update`로 기준선을 갱신하고 PR을 엽니다.",
    ]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- MCP 도구
def check_legal_source_updates(refresh: bool = False) -> Dict[str, Any]:
    """정책 기준값의 근거 법령·고시가 마지막 원문 대조 이후 바뀌었는지 국가법령정보센터 현재 원문으로 확인합니다.

    버전(공포·시행) 변경, 감시 조문의 본문 변경·삭제, 기준값 문구(예: '300만원', '3퍼센트') 누락을 보고합니다.
    완료된 점검만 24시간 캐시합니다. 인증키가 필요 없습니다.

    Args:
        refresh: True면 캐시를 무시하고 다시 확인
    """
    key = "v2:" + _sha(json.dumps([load_baseline(), load_sources()], ensure_ascii=False, sort_keys=True))
    if not refresh:
        hit = cache.get("legal_sources", key, ttl_hours=24)
        if hit and hit.get("complete") is True:
            return hit
    result = check_sources(upcoming=upcoming_from_law_mcp)
    for r in result["changed"]:  # MCP 응답은 diff를 짧게
        for f in r["findings"]:
            if f.get("diff"):
                f["diff"] = f["diff"][:12]
    result["how_to_use"] = (
        "complete가 true이고 summary가 '변경 없음'인 경우에만 감시 범위에서 변경이 발견되지 않았다고 전하십시오. "
        "changed의 항목은 링크된 원문과 영향 받는 기준값을 확인하십시오. "
        "unchecked와 partial에 있는 법령은 현행 조문 본문이 미확인입니다. upcoming_errors에 있는 법령은 시행예정 여부가 미확인입니다. "
        "미확인을 '변경 없음'으로 전하지 말고, 잠시 후 refresh=True로 다시 확인하십시오. "
        "upcoming_changes에 있는 법령은 공포됐지만 아직 시행 전인 개정이 있으니, 시행일 이후 적용될 답변에는 그 사실을 알리십시오. "
        "조문 원문·개정 전후 비교는 법제처 국가법령정보 MCP(get_article, compare_law_versions, get_upcoming_changes)로 확인할 수 있습니다."
    )
    if result["complete"]:
        cache.put("legal_sources", key, result)
    return result


def baseline_status() -> Dict[str, Any]:
    """도구 출력에 붙이는 원문 대조 기준일."""
    base = load_baseline()
    return {"verified_on": base.get("verified_on"), "how_to_check": "check_legal_source_updates 도구로 이후 개정 여부 확인"}
