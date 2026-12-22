"""청구항 수치한정과 제품 설명의 수치 1차 비교

'0.15~1.0 중량%의 밀가루'처럼 수치 옆에 적힌 대상을 찾아, 제품 설명에서 같은 대상·같은 종류의 단위로 적힌 값과 비교합니다.
대상이나 단위를 특정하지 못하면 비교하지 않고 '제품 수치 미확인'으로 남깁니다 (추측해 판정하지 않음).
"""

import re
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
}
# '10 분말', '3 일반'의 분·일이나 '5 mg'의 m을 단위로 읽지 않도록 단위 뒤를 확인한다 ('3분의 1' 같은 분수도 제외)
_UNIT = (
    "(?:" + "|".join(sorted((re.escape(u) for u in _UNITS if u not in ("초", "분", "시간", "일")), key=len, reverse=True)) + r")(?![A-Za-z])"
    r"|(?:시간|초|분(?!의\s*\d)|일)(?=[^가-힣]|$|간|동안|이상|이하|초과|미만|내지|에서|정도|씩|까지|의|로|을|를|에|은|는|이\s)"
)
_NUM = r"(\d+(?:,\d{3})*(?:\.\d+)?)"
_RANGE = re.compile(rf"(?<![\d.]){_NUM}\s*({_UNIT})?\s*(?:~|∼|～|〜|-|–|내지|에서)\s*{_NUM}\s*({_UNIT})", re.I)
_ONE_SIDED = re.compile(rf"(?<![\d.]){_NUM}\s*({_UNIT})\s*(이상|이하|초과|미만)", re.I)
_VALUE = re.compile(rf"(?<![\d.]){_NUM}\s*({_UNIT})", re.I)
_WORD = r"[가-힣A-Za-z]+"
_PARTICLE = re.compile(r"(?<=[가-힣])(?:으로|에서|은|는|이|가|을|를|의|에|로|와|과)$")
_NOT_TARGET = {"약", "대략", "기준", "각각", "동안", "이상", "이하", "초과", "미만", "내지", "및", "또는", "상기", "온도", "시간", "함량", "범위", "정도", "총", "전체", "단계", "공정", "조건"}


def _float(text: str) -> float:
    return float(text.replace(",", ""))


def _scale(value: str, unit: str) -> Tuple[str, float]:
    kind, factor = _UNITS[unit.lower()]
    return kind, round(_float(value) * factor, 9)


def _word(text: str) -> str:
    stem = _PARTICLE.sub("", text)
    return stem if stem and stem not in _NOT_TARGET else ""


def _target(text: str, start: int, end: int) -> str:
    """수치에 붙은 대상: 뒤의 '…%의 밀가루' 또는 바로 앞의 '밀가루 …%'."""
    after = re.match(rf"\s*(?:이상|이하|초과|미만)?의\s*({_WORD})", text[end:])
    if after and (w := _word(after.group(1))):
        return w
    before = re.search(rf"({_WORD})\s*(?:약|대략)?\s*$", text[max(0, start - 20):start])
    return _word(before.group(1)) if before else ""


def claim_limits(element: str) -> List[Dict[str, Any]]:
    """구성요소의 수치한정: 원문 표기, 단위 종류, 하한·상한(기준 단위), 경계 포함 여부, 대상."""
    out: List[Dict[str, Any]] = []
    spans: List[Tuple[int, int]] = []
    for m in _RANGE.finditer(element):
        low, low_unit, high, unit = m.groups()
        kind, hi = _scale(high, unit)
        low_kind, lo = _scale(low, low_unit or unit)
        if kind != low_kind or lo > hi:
            continue
        spans.append(m.span())
        out.append({"text": m.group(0), "kind": kind, "low": lo, "high": hi, "open": False, "target": _target(element, *m.span())})
    for m in _ONE_SIDED.finditer(element):
        if any(s <= m.start() < e for s, e in spans):
            continue
        kind, v = _scale(m.group(1), m.group(2))
        word = m.group(3)
        out.append({
            "text": m.group(0), "kind": kind, "open": word in ("초과", "미만"), "target": _target(element, *m.span()),
            "low": v if word in ("이상", "초과") else None, "high": v if word in ("이하", "미만") else None,
        })
    return out


def _spec_values(spec: str, kind: str, target: str) -> List[Tuple[str, float]]:
    found = []
    for m in _VALUE.finditer(spec):
        k, v = _scale(m.group(1), m.group(2))
        # '중량%'로 한정한 값을 제품 설명은 그냥 '%'로 적는 경우가 많다
        if (k == kind or (k == "%" and kind in ("중량비", "부피비"))) and _target(spec, *m.span()) == target:
            found.append((m.group(0), v))
    return found


def _inside(v: float, limit: Dict[str, Any]) -> bool:
    lo, hi, strict = limit["low"], limit["high"], limit["open"]
    return (lo is None or (v > lo if strict else v >= lo)) and (hi is None or (v < hi if strict else v <= hi))


def compare_limits(element: str, spec: str) -> List[Dict[str, Optional[str]]]:
    """수치한정마다 제품 설명의 값과 비교한 결과."""
    rows = []
    for limit in claim_limits(element):
        values = _spec_values(spec, limit["kind"], limit["target"]) if limit["target"] else []
        if not values:
            result = "제품 수치 미확인"
        elif all(_inside(v, limit) for _, v in values):
            result = "범위 안"
        elif any(_inside(v, limit) for _, v in values):
            result = "일부 값만 범위 안"
        else:
            result = "범위 밖"
        rows.append({
            "claim_limit": f"{limit['target']} {limit['text']}".strip(),
            "product_value": ", ".join(t for t, _ in values) or None,
            "result": result,
        })
    return rows
