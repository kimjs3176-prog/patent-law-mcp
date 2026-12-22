"""청구항 수치한정과 제품 설명의 수치 1차 비교

'0.15~1.0 중량%의 밀가루'처럼 수치 옆에 적힌 대상을 찾아, 제품 설명에서 같은 대상·같은 종류의 단위로 적힌 값과 비교합니다.
대상이나 단위를 특정하지 못하면 비교하지 않고 '제품 수치 미확인'으로 남깁니다 (추측해 판정하지 않음).
"""

import re
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

# 단위 표기 → (종류, 기준 단위로 바꾸는 배수). 종류가 같은 값끼리만 비교한다
_UNITS: Dict[str, Tuple[str, float]] = {
    "중량%": ("중량비", 1), "중량퍼센트": ("중량비", 1), "wt%": ("중량비", 1), "w/w%": ("중량비", 1), "질량%": ("중량비", 1),
    "부피%": ("부피비", 1), "vol%": ("부피비", 1), "v/v%": ("부피비", 1),
    "중량부": ("중량부", 1), "%": ("%", 1), "퍼센트": ("%", 1),
    "℃": ("온도", 1), "°c": ("온도", 1), "도씨": ("온도", 1),
    "초": ("시간", 1 / 60), "분": ("시간", 1), "시간": ("시간", 60), "일": ("시간", 1440),
    "rpm": ("회전수", 1), "mpa": ("압력", 1000), "kpa": ("압력", 1), "bar": ("압력", 100),
    "㎛": ("길이", 0.001), "μm": ("길이", 0.001), "um": ("길이", 0.001), "mm": ("길이", 1), "㎜": ("길이", 1),
    "cm": ("길이", 10), "㎝": ("길이", 10), "m": ("길이", 1000),
    "㏗": ("pH", 1),  # 'pH 5.5~6.5'는 단위가 앞에 오므로 _normalize가 뒤로 옮긴다
}
# '10 분말', '3 일반'의 분·일이나 '5 mg'의 m을 단위로 읽지 않도록 단위 뒤를 확인한다 ('3분의 1' 같은 분수도 제외)
_UNIT = (
    "(?:" + "|".join(sorted((re.escape(u) for u in _UNITS if u not in ("초", "분", "시간", "일")), key=len, reverse=True)) + r")(?![A-Za-z])"
    r"|(?:시간|초|분(?!의\s*\d)|일)(?=[^가-힣]|$|간|동안|이상|이하|초과|미만|내지|에서|정도|씩|까지|의|로|을|를|에|은|는|이\s)"
)
_NUM = r"(\d{1,15}(?:,\d{3}){0,6}(?:\.\d{1,15})?)"
_SIGN = r"((?:(?<![\d.A-Za-z가-힣%℃])[-−–]|영하\s*)?)"  # 영하 온도에만 쓴다
_TOLERANCE = re.compile(rf"(?<![\d.]){_SIGN}{_NUM}\s*({_UNIT})?\s*±\s*{_NUM}\s*({_UNIT})", re.I)
_RANGE = re.compile(rf"(?<![\d.±]){_SIGN}{_NUM}\s*({_UNIT})?\s*(?:~|∼|～|〜|-|–|내지)\s*{_SIGN}{_NUM}\s*({_UNIT})", re.I)
_ONE_SIDED = re.compile(rf"(?<![\d.±]){_SIGN}{_NUM}\s*({_UNIT})\s*(이상|이하|초과|미만)", re.I)
_VALUE = re.compile(rf"(?<![\d.±]){_SIGN}{_NUM}\s*({_UNIT})", re.I)
_WORD = r"[가-힣A-Za-z]+"
_PARTICLE = re.compile(r"(?<=[가-힣])(?:으로|에서|은|는|이|가|을|를|의|에|로|와|과)$")
# 온도·시간은 원료보다 공정에 붙는다: '55~65℃에서 30~40시간 동안 건조'의 대상은 '건조'
_PROCESS = re.compile(
    r"(?:열처리|초음파|동결|건조|증숙|증자|추출|발효|숙성|가열|냉각|냉동|냉장(?!고)|살균|멸균|배양|침지|수침|불림|분쇄|혼합|교반|저장|방치|정치"
    r"|소성|농축|펀칭|팽화|압착|압출|성형|여과|세척|로스팅|반응|처리|보관|효소)"
    r"(?!물|액|실|부[^가-힣]|부[은는이가를의에]|기(?!간))"  # 추출물·건조기는 공정이 아니라 물건이다
    r"|볶|찌(?!꺼)|굽|끓|삶|식히|식힌|식힘"
)
_CLAUSE_BREAK = re.compile(r"[.,;\n]|(?:하|되|시키|찌|볶|굽|끓이|삶|식히)(?:고|며|거나)\s|(?:한|된|시킨|찐)\s*(?:후|뒤|다음)|\s(?:후|뒤|다음|이후)(?=[\s,에]|$)")
_GENERIC_PROCESS = {"처리"}  # '효소 처리'와 '살균 처리'는 다른 공정이다
_PROCESS_KINDS = ("온도", "시간", "압력", "회전수", "pH")
_NOT_TARGET = {"에서", "으로", "하에", "약", "대략", "기준", "각각", "동안", "이상", "이하", "초과", "미만", "내지", "및", "또는", "상기", "온도", "시간", "함량", "범위", "정도", "총", "전체", "단계", "공정", "조건"}


_DIMENSIONS = "직경|지름|외경|내경|길이|두께|폭|너비|높이|깊이|간격|입도|입경"
_DIMENSION_SYNONYMS = {"지름": "직경", "너비": "폭", "입경": "입도"}


_EXTRACTION_WORDS = {"열수", "냉수", "에탄올", "메탄올", "주정", "알코올", "물", "용매", "초임계", "건조", "동결건조", "발효", "농축"}
_GENERIC_NOUNS = {"추출물", "추출액", "농축액", "농축물", "분말", "가루", "용액", "수용액", "오일", "발효물", "발효액", "배양액", "건조물", "분쇄물", "혼합물", "액", "껍질", "뿌리", "잎", "줄기", "씨", "종자"}


def _float(text: str) -> float:
    return float(text.replace(",", ""))


def _scale(sign: str, value: str, unit: str) -> Tuple[str, float]:
    kind, factor = _UNITS[unit.lower()]
    v = round(_float(value) * factor, 9)
    return kind, -v if sign and kind == "온도" else v


def _word(text: str) -> str:
    stem = _PARTICLE.sub("", text)
    return stem if stem and stem not in _NOT_TARGET else ""


def _target(text: str, start: int, end: int) -> str:
    """수치에 붙은 대상: 뒤의 '…%의 밀가루' 또는 바로 앞의 '밀가루 …%'."""
    after = re.match(rf"\s*(?:이상|이하|초과|미만)?의\s*({_WORD})(?:\s+({_WORD}))?(?:\s+({_WORD}))?", text[end:end + 60])
    if after and (w := _word(after.group(1))):
        # '10%의 홍삼 추출물'
        noun = _word(after.group(2) or "")
        if noun in _EXTRACTION_WORDS and (last := _word(after.group(3) or "")) in _GENERIC_NOUNS and after.group(1) == w:
            return w + noun + last  # '10%의 홍삼 열수 추출물'
        return w + noun if noun in _GENERIC_NOUNS and after.group(1) == w else w
    before = re.search(rf"(?:({_WORD})\s+)?({_WORD})\s*(?:약|대략)?\s*$", text[max(0, start - 30):start])
    if not before:
        return ""
    w = _word(before.group(2))
    # '홍삼 추출물'과 '인삼 추출물'은 다른 원료다
    if w not in _GENERIC_NOUNS:
        return w
    source = _word(before.group(1) or "")
    if source in _EXTRACTION_WORDS and (first := re.search(rf"({_WORD})\s+{source}\s+{w}", text[max(0, start - 40):start])):
        source = _word(first.group(1)) + source  # '홍삼 열수 추출물'
    return source + w


def _dimension(text: str, start: int, end: int) -> Tuple[str, str]:
    """길이 수치의 (대상, 치수 종류): '직경 5~10mm의 노즐'과 '노즐의 직경은 12mm'는 모두 (노즐, 직경)."""
    before = re.search(rf"(?:({_WORD})\s+)?({_DIMENSIONS})(?:은|는|이|가|을|를)?\s*(?:약|대략)?\s*$", text[max(0, start - 30):start])
    if not before:
        return "", ""
    after = re.match(rf"\s*(?:이상|이하|초과|미만)?의\s*({_WORD})", text[end:])
    owner = _word(after.group(1)) if after else _word(before.group(1) or "")
    return owner, _DIMENSION_SYNONYMS.get(before.group(2), before.group(2))


def _processes(text: str, end: int) -> List[str]:
    """수치 바로 뒤 절에서 그 조건으로 하는 공정들. '85~95℃에서 100~140분 동안'처럼 이어진 수치는 건너뜁니다."""
    rest = text[end:end + 200]
    for _ in range(6):
        m = re.match(rf"[^.,;\n가-힣]{{0,3}}(?:이상|이하|미만|초과|의)?\s*(?:에서|으로|로|간|동안|및|,)?\s*(?:약\s*)?{_SIGN}{_NUM}[^가-힣A-Za-z.,;]*(?:{_NUM}\s*)?(?:{_UNIT})", rest)
        if not m:
            break
        rest = rest[m.end():]
    clause = _CLAUSE_BREAK.split(rest, maxsplit=1)[0][:60]
    broken = re.match(r"\S{0,6}", rest[len(clause):]).group(0)  # type: ignore[union-attr]
    # 어간이 끊는 말에 걸린 '찌고', '볶고'도 공정으로 본다
    return list(dict.fromkeys(re.sub(r"\s", "", w) for w in _PROCESS.findall(clause + re.split(r"[.,;\n]", broken)[0])))


def _matches(product: Dict[str, Any], limit: Dict[str, Any]) -> bool:
    if limit["processes"] and product["processes"]:
        ours, theirs = set(limit["processes"]), set(product["processes"])
        return bool((ours & theirs) - _GENERIC_PROCESS) or ours == theirs
    if limit["dimension"] or product["dimension"]:  # 노즐의 직경과 노즐의 길이는 비교하지 않는다
        return limit["dimension"] == product["dimension"] and bool(limit["target"]) and limit["target"] == product["target"]
    return bool(limit["target"]) and product["target"] == limit["target"]


def claim_limits(element: str) -> List[Dict[str, Any]]:
    """글에 적힌 수치 범위: 원문 표기, 단위 종류, 하한·상한(기준 단위), 경계 제외 여부, 대상."""
    out: List[Dict[str, Any]] = []
    covered = bytearray(len(element) + 1)

    def add(m: "re.Match[str]", kind: str, low: Optional[float], high: Optional[float], strict: bool = False) -> None:
        covered[m.start():m.end()] = b"\x01" * (m.end() - m.start())
        out.append({"text": m.group(0).strip(), "kind": kind, "low": low, "high": high, "open": strict, **_subject_of(element, m, kind)})

    for m in _TOLERANCE.finditer(element):
        sign, mid, mid_unit, tol, unit = m.groups()
        kind, center = _scale(sign, mid, mid_unit or unit)
        tol_kind, width = _scale("", tol, unit)
        if kind == tol_kind:
            add(m, kind, round(center - width, 9), round(center + width, 9))
    for m in _RANGE.finditer(element):
        low_sign, low, low_unit, high_sign, high, unit = m.groups()
        shared_minus = low_sign.startswith("영하") and not high_sign
        if shared_minus and low_unit:
            continue  # '영하 5℃ 내지 10℃'는 위쪽 값이 영상인지 영하인지 알 수 없다
        if shared_minus:
            high_sign = low_sign  # '영하 10 내지 20℃'는 둘 다 영하
        kind, hi = _scale(high_sign, high, unit)
        low_kind, lo = _scale(low_sign, low, low_unit or unit)
        if shared_minus:
            lo, hi = min(lo, hi), max(lo, hi)
        if kind == low_kind and lo <= hi:
            add(m, kind, lo, hi)
    for m in _ONE_SIDED.finditer(element):
        if covered[m.start()]:
            continue
        kind, v = _scale(m.group(1), m.group(2), m.group(3))
        word = m.group(4)
        add(m, kind, v if word in ("이상", "초과") else None, v if word in ("이하", "미만") else None, word in ("초과", "미만"))
    return out


def _subject_of(text: str, m: "re.Match[str]", kind: str) -> Dict[str, Any]:
    target = _target(text, *m.span())
    if re.search(r"(?:하여|하고|한|된|되어|시켜|에서|으로)$", target):
        target = ""
    processes = _processes(text, m.end()) if kind in _PROCESS_KINDS else []
    if kind in _PROCESS_KINDS and not processes:  # '펀칭 단계는 50~80℃에서 수행', '건조 온도는 60℃'
        lead_in = re.search(
            rf"({_PROCESS.pattern})\s*(?:단계|공정)?\s*(?:온도|시간|압력|속도|pH)?\s*(?:은|는)\s*(?:약\s*)?(?:pH\s*)?$", text[max(0, m.start() - 30):m.start()]
        )
        processes = [re.sub(r"\s", "", lead_in.group(1))] if lead_in else []
    dimension = ""
    if kind == "pH":  # 발효액의 pH와 세척수의 pH는 비교하지 않는다
        after = re.match(rf"\s*(?:이상|이하|초과|미만)?의\s*({_WORD})", text[m.end():m.end() + 40])
        before = re.search(rf"({_WORD})\s+pH\s*$", text[max(0, m.start() - 30):m.start()], re.I)
        owner = _word((after or before).group(1)) if after or before else ""  # type: ignore[union-attr]
        target = ("" if re.search(r"(?:하여|하고|한|되어|시켜|며)$", owner) else owner) + "pH"
    if kind == "길이":
        owner, dimension = _dimension(text, *m.span())
        target = owner if dimension else target
    return {"target": target, "dimension": dimension, "processes": processes}


@lru_cache(maxsize=8)
def _all_values(spec: str) -> Tuple[Dict[str, Any], ...]:
    """글에 적힌 모든 수치. 하나로 적힌 값은 하한과 상한이 같은 범위로 봅니다."""
    ranges = claim_limits(spec)
    covered = bytearray(len(spec) + 1)
    for rx in (_TOLERANCE, _RANGE, _ONE_SIDED):
        for m in rx.finditer(spec):
            covered[m.start():m.end()] = b"\x01" * (m.end() - m.start())
    for m in _VALUE.finditer(spec):
        if covered[m.start()]:
            continue
        k, v = _scale(m.group(1), m.group(2), m.group(3))
        ranges.append({"text": m.group(0).strip(), "kind": k, "low": v, "high": v, "open": False, **_subject_of(spec, m, k)})
    return tuple(ranges)


def _spec_ranges(spec: str, limit: Dict[str, Any]) -> List[Dict[str, Any]]:
    """제품 설명에서 같은 대상에 적힌 값."""
    # '중량%'로 한정한 값을 제품 설명은 그냥 '%'로 적는 경우가 많다
    kind = limit["kind"]
    return [r for r in _all_values(spec) if _matches(r, limit) and (r["kind"] == kind or (r["kind"] == "%" and kind in ("중량비", "부피비")))]


def _relation(product: Dict[str, Any], limit: Dict[str, Any]) -> str:
    """제품 범위가 청구항 범위에 대해 'inside' | 'outside' | 'overlap'."""
    inf = float("inf")
    p_lo, p_hi = (-inf if product["low"] is None else product["low"]), (inf if product["high"] is None else product["high"])
    c_lo, c_hi = (-inf if limit["low"] is None else limit["low"]), (inf if limit["high"] is None else limit["high"])
    touching_excluded = product["open"] or limit["open"]
    if p_hi < c_lo or p_lo > c_hi or (touching_excluded and (p_hi == c_lo or p_lo == c_hi)):
        return "outside"
    edge_excluded = limit["open"] and not product["open"]
    low_ok = p_lo > c_lo or (p_lo == c_lo and (c_lo == -inf or not edge_excluded))
    high_ok = p_hi < c_hi or (p_hi == c_hi and (c_hi == inf or not edge_excluded))
    return "inside" if low_ok and high_ok else "overlap"


_PH = re.compile(r"pH(?:\s*값)?(?:은|는|이|가|을|를)?\s*(\d{1,2}(?:\.\d{1,3})?(?:\s*(?:~|∼|～|〜|-|–|±|내지)\s*(?:pH\s*)?\d{1,2}(?:\.\d{1,3})?)?)(?![\d.]*\d)", re.I)


def _normalize(text: str) -> str:
    text = re.sub(r"\n+", "\n", re.sub(r"[^\S\n]+", " ", text))
    return _PH.sub(lambda m: f"pH {re.sub('pH ?', '', m.group(1), flags=re.I)}㏗", text)


def _shown(item: Dict[str, Any]) -> str:
    return f"pH {item['text'].replace('㏗', '')}" if item["kind"] == "pH" else str(item["text"])


def compare_limits(element: str, spec: str) -> List[Dict[str, Optional[str]]]:
    """수치한정마다 제품 설명의 값과 비교한 결과."""
    element, spec = (_normalize(t) for t in (element, spec))
    rows = []
    for limit in claim_limits(element):
        products = _spec_ranges(spec, limit)
        relations = {_relation(p, limit) for p in products}
        if not products:
            result = "제품 수치 미확인"
        elif relations == {"inside"}:
            result = "범위 안"
        elif relations == {"outside"}:
            result = "범위 밖"
        else:
            result = "일부만 범위 안"
        rows.append({
            "claim_limit": f"{'·'.join(limit['processes']) or ' '.join(x for x in (limit['target'].replace('pH', ''), limit['dimension']) if x)} {_shown(limit)}".strip(),
            "product_value": ", ".join(_shown(p) for p in products) or None,
            "result": result,
        })
    return rows
