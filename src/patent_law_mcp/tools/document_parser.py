"""특허 공보·명세서 텍스트 파서 (로컬, 외부 API 불필요)

사용자가 붙여넣은 공보 텍스트(KIPRIS·공보 PDF 복사본) 또는 전자출원 명세서(【청구항 1】 형식)에서
서지사항·초록·청구항을 분해합니다. 찾지 못한 항목은 지어내지 않고 빈 값과 경고로 알려 줍니다.
"""

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional, Tuple

from pydantic import Field

from patent_law_mcp.answer import lead
from patent_law_mcp.tools.claim_utils import is_deleted_claim, is_dependent_claim, normalize_ws
from patent_law_mcp.upstream.gazette_holders import holders_from_text

DATA_DIR = Path(__file__).parent.parent / "data"
BUNDLED_FILE = DATA_DIR / "bundled_patents.json"

KEY_ALIASES = {
    "sorting_machine": "sorting_machine",
    "선별기": "sorting_machine",
    "과채류": "sorting_machine",
    "non_hardening_rice_cake": "non_hardening_rice_cake",
    "rice_cake": "non_hardening_rice_cake",
    "굳지않는떡": "non_hardening_rice_cake",
    "떡": "non_hardening_rice_cake",
    "black_rice_extract": "black_rice_extract",
    "흑미": "black_rice_extract",
    "smart_greenhouse": "smart_greenhouse",
    "온실": "smart_greenhouse",
    "스마트팜": "smart_greenhouse",
}


def _spaced(word: str) -> str:
    """'요약' -> '요\\s*약' : 공보 PDF 복사본의 자간 공백('요 약', '명 세 서')을 허용합니다."""
    return r"\s*".join(re.escape(ch) for ch in word)


_PAT_NO = r"\d{2}\s*-\s*\d{4}\s*-\s*\d{7}|\d{13}"
_REG_NO = r"\d{2}\s*-\s*\d{7}|\d{9}"

_ABSTRACT_START = rf"【요약】|\[요약\]|\(57\)\s*{_spaced('요약')}|^[ \t]*{_spaced('요약')}[ \t]*$"
_ABSTRACT_END = (
    rf"【대표도】|{_spaced('대표도')}|【청구|【특허청구범위】|{_spaced('특허청구의범위')}|{_spaced('특허청구범위')}"
    rf"|^[ \t]*{_spaced('청구범위')}[ \t]*$|【명세서】|^[ \t]*{_spaced('명세서')}[ \t]*$|【도면|【발명의\s*설명】"
)
_CLAIMS_START = (
    rf"【특허청구범위】|【청구범위】|{_spaced('특허청구의범위')}|{_spaced('특허청구범위')}"
    rf"|^[ \t]*{_spaced('청구범위')}[ \t]*$"
)
_CLAIMS_END = (
    rf"【발명의\s*설명】|【명세서】|^[ \t]*{_spaced('명세서')}[ \t]*$|【도면의\s*간단한\s*설명】|【요약서】|【요약】"
    rf"|【도면】|^[ \t]*{_spaced('기술분야')}[ \t]*$|^[ \t]*{_spaced('발명의설명')}[ \t]*$"
)
_CLAIM_HEADER = re.compile(r"【\s*청구항\s*(\d+)\s*】|^[ \t]*청\s*구\s*항[ \t]*(\d+)[ \t]*(?:[.:：][ \t]*|$)", re.M)


# 공보 PDF 복사본의 쪽 경계: "- 2 -", "등록특허 10-2061234", "공개특허 10-2019-0092345"
_PAGE_FURNITURE = re.compile(
    r"^[ \t]*(?:-[ \t]*\d{1,3}[ \t]*-|(?:등록|공개)특허(?:공보)?[ \t]+\d{2}-(?:\d{4}-)?\d{7})[ \t]*(?:\n|\Z)", re.M
)
_DATE = r"\d{4}\s*(?:년|[.\-/])\s*\d{1,2}\s*(?:월|[.\-/])\s*\d{1,2}"


def _strip_page_furniture(text: str) -> Tuple[str, str]:
    """쪽 번호와 머리글을 지우고 (본문, 머리글의 등록번호)를 돌려줍니다.

    '등록특허 10-…' 한 줄은 선행기술문헌에 인용한 남의 특허일 수 있으므로,
    문서 맨 앞에 있거나 되풀이되거나 쪽 번호 바로 옆에 있을 때만 머리글로 봅니다.
    """
    lines = list(_PAGE_FURNITURE.finditer(text))
    numbers = [(re.search(r"\d{2}-(?:\d{4}-)?\d{7}", m.group(0)), m) for m in lines]
    counts = Counter(n.group(0) for n, _ in numbers if n)
    page_edges = {edge for n, m in numbers if not n for edge in m.span()}
    # 배경기술·선행기술문헌에 처음 나오는 '등록특허 10-…'은 인용한 남의 특허일 수 있어 이 문서의 번호로 쓰지 않는다
    body = re.search(r"배\s*경\s*기\s*술|선행\s*기술\s*문헌|특허\s*문헌|종래\s*(?:의\s*)?기술", text)
    body_start = body.start() if body else len(text)
    before_body = {n.group(0) for n, m in numbers if n and m.start() < body_start}
    drop, heads = [], []
    for n, m in numbers:
        if not n:
            drop.append(m.span())
        elif counts[n.group(0)] > 1 or not text[: m.start()].strip() or page_edges & set(m.span()):
            own = n.group(0) in before_body
            if not own and counts[n.group(0)] < 3:
                continue
            drop.append(m.span())
            if own and "등록특허" in m.group(0):
                heads.append(n.group(0))
    for start, end in reversed(drop):
        text = text[:start] + text[end:]
    return text, heads[0] if heads else ""


def _date_field(code: str, label: str, text: str) -> str:
    """서지 날짜를 YYYY-MM-DD로. 없거나 달력에 없는 날짜면 빈 값."""
    raw = _first(rf"(?:【{label}】|\({code}\)\s*{label}|^[ \t]*{label})\s*[:：]?\s*({_DATE})", text, re.M)
    try:
        return date(*map(int, re.findall(r"\d+", raw))).isoformat() if raw else ""
    except ValueError:
        return ""


def _first(pattern: str, text: str, flags: int = 0) -> str:
    m = re.search(pattern, text, flags)
    return normalize_ws(m.group(1)) if m else ""


def _format_app_no(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    return f"{d[:2]}-{d[2:6]}-{d[6:]}" if len(d) == 13 else raw


def _format_reg_no(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    return f"{d[:2]}-{d[2:]}" if len(d) == 9 else raw


def _extract_claims(text: str) -> List[Dict[str, Any]]:
    start = re.search(_CLAIMS_START, text, re.M)
    region = text[start.end():] if start else text
    headers = list(_CLAIM_HEADER.finditer(region))
    if not headers:
        return []

    end = re.search(_CLAIMS_END, region[headers[-1].end():], re.M)
    region_end = headers[-1].end() + end.start() if end else len(region)

    claims = []
    for i, h in enumerate(headers):
        body_end = headers[i + 1].start() if i + 1 < len(headers) else region_end
        body = normalize_ws(region[h.end():body_end])
        if body:
            claims.append({"number": int(h.group(1) or h.group(2)), "text": body})
    return claims


def parse_raw_patent_text(raw_text: Annotated[str, Field(min_length=20, max_length=500_000)]) -> Dict[str, Any]:
    """공보 텍스트나 명세서에서 발명의 명칭·출원/등록/공개번호·출원인(특허권자)·IPC·초록·청구항을 분해합니다.

    지원 형식: 등록/공개특허공보 복사본("(54) 발명의 명칭", "(57) 요 약", "청구항 1"),
    전자출원 명세서("【발명의 명칭】", "【청구항 1】"). 찾지 못한 항목은 빈 값으로 두고 warnings에 기록합니다.

    Args:
        raw_text: 공보 또는 명세서 원문 (첫 면의 서지사항부터 마지막 청구항까지 그대로 붙여넣기)
    """
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    warnings: List[str] = []
    text, running_head = _strip_page_furniture(text)

    # 공보의 긴 명칭은 여러 줄로 나뉜다 — 다음 INID 코드 "(57)" 앞까지 최대 3줄
    title = _first(r"\(54\)\s*발명의\s*명칭\s*[:：]?\s*((?:[^\n]+\n\s*){1,3}?)(?=\(\d{2}\))", text) or _first(r"(?:【발명의\s*명칭】|\(54\)\s*발명의\s*명칭|발명의\s*명칭)\s*[:：]?\s*([^\n]+)", text)
    application_number = _first(rf"(?:【출원번호】|\(21\)\s*출원번호|출원번호)\s*[:：]?\s*({_PAT_NO})", text)
    register_number = _first(rf"(?:【등록번호】|\(11\)\s*등록번호|등록번호)\s*[:：]?\s*({_REG_NO})(?!\d)", text)
    publication_number = _first(rf"(?:\(11\)\s*공개번호|공개번호)\s*[:：]?\s*({_PAT_NO})", text)
    if not register_number and not re.search(r"공개특허공보|\(11\)\s*공개번호", text):
        register_number = running_head

    # 분할·변경출원은 존속기간을 원출원일부터 세므로 원출원 정보를 따로 읽는다 (특허법 제52조 제2항)
    original_number = _first(rf"(?:\(62\)\s*원출원|【원출원[^】]*】|^[ \t]*원출원(?:의\s*표시|번호)?)[^\d\n]{{0,20}}(?:\n\s*)?(?:특허|실용신안)?\s*({_PAT_NO})", text, re.M)
    original_date = _date_field("62", "원출원일자", text)
    if original_number:
        warnings.append(
            "분할·변경출원입니다. 존속기간은 이 출원의 출원일이 아니라 원출원일부터 계산하십시오 (특허법 제52조 제2항·제53조 제2항). "
            + (f"원출원일은 {original_date}입니다." if original_date else "원출원일을 읽지 못했으니 공보나 등록원부에서 확인하십시오.")
        )

    # 공보 (73)/(71): patent-video-skill holders_from_text로 이름만 추출 (주소 줄 제거)
    applicants, holder_kind = holders_from_text(text)
    if not applicants:
        single = _first(r"【(?:출원인|특허권자)】[\s\S]{0,40}?【명칭】\s*([^\n]+)", text) or _first(
            r"(?:\(73\)\s*특허권자|\(71\)\s*출원인|【특허권자】|【출원인】|특허권자|출원인)\s*[:：]?\s*([^\n]+)", text
        )
        applicants = [single] if single else []
    applicant = ", ".join(applicants)

    ipc_match = re.search(
        r"(?:【국제특허분류[^】]*】|\(51\)|국제특허분류|Int\.\s*Cl|IPC)[\s\S]{0,200}?([A-H]\d{2}[A-Z])\s*(\d{1,4}\s*/\s*\d{2,6})",
        text,
    )
    ipc_code = (ipc_match.group(1) + " " + re.sub(r"\s", "", ipc_match.group(2))) if ipc_match else ""

    abstract_match = re.search(rf"(?:{_ABSTRACT_START})\s*([\s\S]*?)(?=(?:{_ABSTRACT_END})|\Z)", text, re.M)
    abstract = normalize_ws(abstract_match.group(1)) if abstract_match else ""

    claim_items = _extract_claims(text)
    claims = [c["text"] for c in claim_items]

    for value, label in [
        (title, "발명의 명칭"),
        (applicant, "출원인/특허권자"),
        (ipc_code, "IPC"),
        (abstract, "초록"),
    ]:
        if not value:
            warnings.append(f"{label}을(를) 찾지 못했습니다.")
    if not (application_number or register_number or publication_number):
        warnings.append("출원·등록·공개번호를 찾지 못했습니다.")
    numbers = [c["number"] for c in claim_items]
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        warnings.append("청구항 번호가 1부터 이어지지 않습니다. 붙여넣을 때 빠지거나 겹친 청구항이 있는지 원문과 대조하십시오.")
    if not claims:
        warnings.append("청구항을 찾지 못했습니다. '청구항 1' 또는 '【청구항 1】' 머리말이 포함되어 있는지 확인하십시오.")

    active = [c for c in claim_items if not is_deleted_claim(c["text"])]
    independent = [c["number"] for c in active if not is_dependent_claim(c["text"])]
    number = next((f"{label} {fmt(v)}" for label, v, fmt in (
        ("등록", register_number, _format_reg_no), ("공개", publication_number, _format_app_no), ("출원", application_number, _format_app_no)) if v), "")
    conclusion = (
        (f"'{title}'" if title else "명칭을 찾지 못한 문서") + (f"({number})" if number else "")
        + (f"에서 청구항 {len(active)}개를 읽었습니다(독립항 {', '.join(map(str, independent)) or '없음'})." if active else "에서 청구항을 찾지 못했습니다.")
        + (f" 확인할 점이 {len(warnings)}가지 있습니다: {warnings[0]}" if warnings else "")
    )
    return lead({
        "title": title,
        "application_number": _format_app_no(application_number) if application_number else "",
        "register_number": _format_reg_no(register_number) if register_number else "",
        "publication_number": _format_app_no(publication_number) if publication_number else "",
        "application_date": _date_field("22", "출원일자", text),
        **({"original_application_number": _format_app_no(original_number), "original_application_date": original_date} if original_number else {}),
        "registration_date": _date_field("24", "등록일자", text),
        "applicant": applicant,
        "applicants": applicants,
        "holder_kind": {"73": "특허권자 (등록공보)", "71": "출원인 (공개공보)"}.get(holder_kind or "", "미확인"),
        "ipc_code": ipc_code,
        "abstract": abstract,
        "claims_count": len(claims),
        "active_claims_count": len(active),
        "claim_numbers": [c["number"] for c in claim_items],
        "independent_claim_numbers": independent,
        "claims": claims,
        "warnings": warnings,
        "parser_mode": "로컬 정규식 파서",
    }, conclusion)


def _load_samples() -> Dict[str, Any]:
    with open(BUNDLED_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if not k.startswith("_")}, data.get("_notice", "")


def get_bundled_sample_patent(sample_key: str = "sorting_machine") -> Dict[str, Any]:
    """도구 시연·테스트용 가상 샘플 특허를 불러옵니다. (실존 특허가 아닙니다)

    사용 가능한 sample_key (별칭):
    - 'non_hardening_rice_cake' ('떡', '굳지않는떡'): 식품 제조방법 예시
    - 'sorting_machine' ('선별기', '과채류'): 장치·방법 예시
    - 'black_rice_extract' ('흑미'): 추출 공정 예시
    - 'smart_greenhouse' ('온실', '스마트팜'): 복합 시스템 예시
    """
    if not BUNDLED_FILE.exists():
        return {"found": False, "error": "내장 샘플 데이터 파일을 찾을 수 없습니다."}

    samples, notice = _load_samples()
    clean_key = re.sub(r"\s+", "", sample_key.strip().lower())
    canonical_key = KEY_ALIASES.get(clean_key, clean_key)

    if canonical_key not in samples:
        return {
            "found": False,
            "error": f"'{sample_key}'에 해당하는 샘플이 없습니다. 실제 특허 조회는 fetch_patent_smart를 사용하십시오.",
            "available_samples": sorted(samples),
        }

    return {"found": True, "sample_key": canonical_key, **samples[canonical_key], "notice": notice}


