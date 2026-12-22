"""청구항 텍스트 공통 처리 유틸리티

요약·권리범위 매칭·번들링 도구가 같은 기준으로 청구항을 해석하도록
독립항/종속항 판별, 삭제 청구항 판별, 구성요소 분해, 기술 유형 판별을 한곳에 모았습니다.
"""

import re
from typing import List, Tuple

_DEPENDENT_RE = re.compile(
    r"(?:제\s*\d+\s*항|청구항\s*\d+)[^.;]{0,40}?(?:에\s*있어서|에\s*따른|에\s*의한|중\s*어느)"
)

_DEPENDENT_EN_RE = re.compile(r"\b(?:of|in|to|according to|as claimed in|as recited in|as defined in)\s+claims?\s+\d+", re.I)
_TRANSITION_EN_RE = re.compile(
    r"\b(?:comprising|consisting essentially of|consisting of|including|which comprises|characterized in that|wherein)\b\s*:?", re.I
)


def is_english(text: str) -> bool:
    letters = re.findall(r"[A-Za-z가-힣]", text or "")
    return bool(letters) and sum(1 for ch in letters if ch.isascii()) / len(letters) > 0.6


_TRANSITION_RE = re.compile(
    r"[;；]?\s*(?:을|를)?\s*(?:유효\s*성분으로\s*)?"
    r"(?:포함하여\s*(?:이루어지는|이루어진|구성되는|구성된)|(?:포함|구비|함유)하(?:는|고|며)|(?:포함|구비|함유)한)(?![가-힣])"
    r"|(?:으로|로)\s*(?:이루어진|이루어지는|구성된|구성되는)(?!\s*(?:군|그룹))"  # "A 및 B로 이루어진 군"은 선택지 나열
)
# "~를 구비하고, 상기 …인 것을 특징으로 하는 X": 이 연결형 뒤는 특징부
_LINKING_RE = re.compile(r"하(?:고|며)$")
_FEATURE_RE = re.compile(r"특징으로\s*하는\s")
_CLAUSE_END_RE = re.compile(r"(?:하고|되고|이고|하며|되며|이며|하여|되어|하거나|되거나|면서|있어서|에서|[가-힣](?:은|는|에)"
    # '세척한 후,', '가열 시,', '회전할 수 있도록,' 같은 부사절
    r"|\s(?:후|뒤|시|때|전|경우|다음)|[가-힣]{2}[후시]|이후|도록|통해|따라|위해|으로|(?:하|되|이)면)$"
)
# 나열 조사로 끝난 것처럼 보이는 낱말
_NOUNS_IN_GWA = ("결과", "성과", "경과", "통과", "초과", "투과", "학과", "약과", "한과", "석과", "견과", "열과")


def _strip_list_particle(part: str) -> str:
    """'이송부와' → '이송부', '콩과' → '콩'. 받침이 맞지 않으면('사과', '효과') 낱말의 일부로 보고 그대로 둡니다."""
    m = re.search(r"([가-힣])([와과])$", part)
    if not m or part.endswith(_NOUNS_IN_GWA):
        return part
    has_final = (ord(m.group(1)) - 0xAC00) % 28 != 0
    return part[:-1] if has_final == (m.group(2) == "과") else part

_PREAMBLE_RE = re.compile(r"\s*[^,;；]{2,80}(?:로서|에\s*있어서)\s*,\s*")

METHOD_WORDS = ("방법", "공정", "제조법", "method", "process")
APPARATUS_WORDS = ("장치", "시스템", "모듈", "기기", "센서", "설비", "기구", "apparatus", "system", "device", "machine", "assembly")
COMPOSITION_WORDS = ("조성물", "화합물", "추출물", "균주", "제제", "소재", "composition", "compound", "extract", "strain", "formulation")

TECH_TYPE_LABELS = {
    "method": "공정 및 제조방법 (Process/Method)",
    "apparatus": "장치 및 시스템 (Apparatus/System)",
    "composition": "바이오·화학 소재 및 조성물 (Composition/Bio)",
    "mixed": "물건·방법 복합 (Product + Method)",
    "product": "물건 (Product)",
}


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def is_deleted_claim(claim: str) -> bool:
    c = normalize_ws(claim).strip("().[] ")
    return c == "삭제" or (len(c) <= 6 and "삭제" in c)


def is_dependent_claim(claim: str) -> bool:
    head = normalize_ws(claim)[:80]
    return bool(_DEPENDENT_RE.search(head) or _DEPENDENT_EN_RE.search(head))


def _split_inline_list(body: str) -> List[str]:
    """세미콜론 없이 "A, B 및 C" / "A와, B와, C"로 나열한 구성요소를 나눕니다. 나열이 아니면 그대로 둡니다."""
    if re.search(r"(?:군|그룹)(?:으로부터|에서|중)|중에서\s*선택|선택(?:된|되는)|또는", body):
        return [body]  # 선택지(마쿠쉬) 나열은 하나만 있으면 되므로 각각을 필수 구성요소로 나누지 않는다
    if base := re.match(r"([^,;]{1,40}?\s*100\s*(?:중량부|부피부|질량부))(?:에\s*대(?:하여|해|해서)|를?\s*기준으로|당)\s*,?\s*(.+)$", body):
        # '물 100 중량부에 대하여, 설탕 …중량부, 소금 …중량부': 항목마다 함량이 있으면 둘뿐이어도 나열이다
        listed = [p.strip() for p in re.split(r"[,，]\s*(?!\d)", base.group(2)) if p.strip()]
        amounts = all(re.search(r"\d\s*(?:중량부|부피부|질량부)$", p) for p in listed)
        return [base.group(1).strip(), *(listed if amounts and "및" not in base.group(2) else _split_inline_list(base.group(2)))]
    parts = [p.strip() for p in re.split(r"[,，]\s*(?!\d)", body) if p.strip()]
    if len(parts) < 2 or any(_CLAUSE_END_RE.search(p) for p in parts[:-1]):
        return [body]
    last = re.sub(r"^(?:및|또는)\s+", "", parts[-1])
    if last == parts[-1]:
        tail = [p.strip() for p in re.split(r"\s+및\s+", last) if p.strip()]
        # "온도 및 습도를 측정하는 센서"는 센서 하나다. 어디까지 한 구성인지 알 수 없으면 나누지 않는다
        if len(tail) > 1 and re.match(r"(?!이를|상기)\S+[을를]\s", tail[-1]) and not re.search(r"(?:단계|공정|과정)$", tail[-2]):
            tail = [last]  # 마지막 묶음만 나누지 않고 앞의 항목은 나눈다 — 빠진 구성을 놓치지 않기 위함
        parts[-1:] = tail
    else:
        parts[-1] = last
    stripped = [_strip_list_particle(p) for p in parts[:-1]] + parts[-1:]
    if len(parts) < 3 and "및" not in body and stripped == parts:
        return [body]
    return stripped


def split_claim_elements(claim: str) -> Tuple[List[str], str]:
    """청구항을 (구성요소 목록, 청구 대상)으로 분해합니다.

    예) "A; B; 및 C;를 포함하는 선별 장치." -> (["A", "B", "C"], "선별 장치")
    전환부("~를 포함하는") 뒤의 청구 대상은 구성요소로 보지 않습니다.
    """
    text = normalize_ws(claim)
    if is_english(text):
        # 영문: 전제부 + 전환부(comprising 등) + 구성요소 — 한국어와 순서가 반대
        text = re.sub(r"^\d+\s*[.)]\s*", "", text)
        m = _TRANSITION_EN_RE.search(text)
        subject, body = (text[: m.start()].strip(" ,"), text[m.end():]) if m else ("", text)
        subject = re.sub(r"^(?:an?|the)\s+", "", subject, flags=re.I)
        parts = [re.sub(r"^(?:and|or)\s+", "", p.strip(" ,.")) for p in re.split(r";", body)]
        return [p for p in parts if len(p) >= 2], subject
    matches = list(_TRANSITION_RE.finditer(text))
    if matches:
        last = matches[-1]
        for m in reversed(matches):
            rest = text[m.end():]
            if _LINKING_RE.search(m.group(0)) and ";" not in rest and _FEATURE_RE.search(rest):
                last = m
                break
        body = text[: last.start()]
        subject = text[last.end():].strip(" .,")
    else:
        body, subject = text, ""

    # "~ 장치로서, …" "~ 서버에 있어서, …": 전제부는 첫 구성요소에서 떼고, 청구 대상을 되풀이한 말이 아니면 따로 남긴다 (종속항의 "제1항에 있어서"는 둔다)
    preamble = _PREAMBLE_RE.match(body)
    parts = []
    if preamble and matches and not is_dependent_claim(text):
        body = body[preamble.end():]
        stated = re.sub(r"(?:로서|에\s*있어서)\s*,\s*$", "", preamble.group(0)).strip()
        known = re.sub(r"\s", "", subject)
        if any(re.sub(r"(?<=.)(?:의|를|을|용|인|와|과)$", "", w) not in known for w in re.sub(r"\(\d+[a-z]?\)", "", stated).split()):
            parts.append(f"[전제부] {stated}")  # '카메라가 장착된 드론에 있어서'의 한정은 버리지 않는다
    # "A;와 B;의 합제"처럼 조사로 시작하는 조각은 앞 조각에 이어진 말이다
    chunks = re.split(r"[;；](?!\s*(?:와|과|의|을|를)\s)", body)
    for p in chunks if len([c for c in chunks if c.strip()]) > 1 or not matches else _split_inline_list(body.strip(" ;；")):
        p = re.sub(r"^(?:및|또는)\s+", "", p.strip(" ,"))
        if len(p) >= 2 or re.fullmatch(r"[가-힣]", p):  # '쌀', '물' 같은 한 글자 원료
            parts.append(p)

    # "~를 포함하고, (특징부)하는 것을 특징으로 하는 X": 특징부는 구성요소, X가 청구 대상
    feature = re.search(r"^(.*?)(?:것을|을|를)?\s*특징으로\s*하는\s+(.+)$", subject)
    if feature:
        characterizing = re.sub(r"\s+(?:하는|되는|인)\s*$|\s+$", "", feature.group(1).strip(" ,"))
        subject = feature.group(2).strip(" .")
        if len(characterizing) >= 4:
            parts.append(f"[특징부] {characterizing}")
    elif limitation := re.match(r"(상기\s.*(?:하는|되는|시키는|인|한|된))\s+([^,]{2,80})$", subject):
        # "~를 포함하고, 상기 제어부는 …하는 X": '특징으로 하는'이 없어도 뒤의 한정은 구성요소다
        parts.append(f"[특징부] {limitation.group(1)}")
        subject = limitation.group(2)
    return parts, subject


def _classify_title_part(part: str) -> str:
    if is_english(part):
        low = part.lower()
        for kind, words in (("method", METHOD_WORDS), ("apparatus", APPARATUS_WORDS), ("composition", COMPOSITION_WORDS)):
            if any(re.search(rf"\b{w}\b", low) for w in words if w.isascii()):
                return kind
        return "product"
    words = part.strip().split()
    last = words[-1] if words else ""
    if any(k in last for k in METHOD_WORDS):
        return "method"
    if any(k in last for k in COMPOSITION_WORDS):
        return "composition"
    if any(k in last for k in APPARATUS_WORDS):
        return "apparatus"
    return "product"


def detect_technology_kind(title: str, main_claim: str = "") -> str:
    """발명의 명칭(없으면 청구항 1의 청구 대상)으로 기술 유형 키를 판별합니다.

    "~장치 및 ~방법"처럼 물건과 방법이 함께 청구된 경우 'mixed'를 반환합니다.
    """
    source = (title or "").strip()
    if not source and main_claim:
        _, subject = split_claim_elements(main_claim)
        source = subject or normalize_ws(main_claim)[-30:]
    if not source:
        return "product"

    kinds = {_classify_title_part(p) for p in re.split(r"\s+및\s+|\s+and\s+|,\s*", source, flags=re.I) if p.strip()}
    if "method" in kinds and len(kinds) > 1:
        return "mixed"
    for k in ("method", "apparatus", "composition"):
        if k in kinds:
            return k
    return "product"


def detect_technology_type(title: str, main_claim: str = "") -> str:
    return TECH_TYPE_LABELS[detect_technology_kind(title, main_claim)]
