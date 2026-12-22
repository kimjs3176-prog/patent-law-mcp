"""원문에 없는 '효과 수치'를 요약서에서 걷어내는 결정론적 보정기.

포팅 원본: patent-summary-wizard/supabase/functions/summarize-patent/summaryGrounding.ts
(정규식·판정 순서·대체 문구를 원본과 같게 유지합니다. JS의 \\d는 ASCII 숫자이므로 [0-9]로 옮겼습니다.)

원문(초록·청구항·설명)에 없는 "30% 이상 감소", "약제 낭비를 15% 이상 방지", "손실률을 5% 미만으로 억제"처럼
AI가 지어낸 정량 효과는 사실로 읽히기 쉬우므로, 수치를 뺀 정성 표현으로 남긴다.
원문에 있는 수치(청구항의 배합비·회복률 등)와 시장 섹션은 건드리지 않는다.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional, Set, Union


@dataclass
class GroundingSource:
    title: Optional[str] = None
    abstract: Optional[str] = None
    claims: Union[List[str], str, None] = None
    description: Optional[str] = None


@dataclass
class SourceFigures:
    percent: Set[str] = field(default_factory=set)
    times: Set[str] = field(default_factory=set)


# 효과 수치를 검사하는 섹션(발명요약·농산업활용·상용화전망·기술분야). 관련시장 동향은 제외한다.
EFFECT_SECTION_RE = re.compile(
    r"(^##[ \t]*(?:기술\s*분야|발명\s*요약|농산업\s*활용|상용화\s*전망)[^\n]*\n)([\s\S]*?)(?=^##\s|\Z)", re.M
)

# 앞이 숫자·소수점·쉼표면 시작하지 않는다: '1,100'의 '100'을 따로 잡지 않고, 긴 숫자열에서 역추적이 제곱으로 늘지 않게 함
NUM = r"(?<![0-9.,])[0-9]+(?:[.,][0-9]+)*"
RANGE = rf"{NUM}(?:\s*[~∼～〜\-–]\s*{NUM})?"
EFFECT_VERB = r"(?:절감|감소|감축|저감|향상|증가|증대|개선|단축|방지|억제|줄|높|낮|늘|상승|하락|제고|축소|완화|경감)"
QUALIFIER = r"(?:이상|이하|가량|내외|정도|수준|까지|가까이|남짓)"

EFFECT_FIGURE_RE = re.compile(
    rf"(?:(?:기존|종전|관행|일반)\s*(?:[가-힣]{{1,6}}\s*)?대비\s*)?(?:약\s*|최대\s*|평균\s*)?({RANGE})\s*(%|배)\s*{QUALIFIER}?\s*(?:의\s*)?(?=\**\s*{EFFECT_VERB})"
)
CEILING_RE = re.compile(rf"(?:약\s*)?({RANGE})\s*%\s*(?:미만|이하|이내)(\**)\s*(으로|로)(?=\s)")
FLOOR_NOUN_RE = re.compile(
    rf"(?:약\s*)?({RANGE})\s*%\s*(?:이상|대)의\s*(?=\**\s*(?:신뢰도|정확도|정확성|판별률|판별\s*정확도|재현성|검출률|회수율|생존율|순도|효율))"
)
OTHER_EFFECT_FIGURE_RE = re.compile(
    rf"(?:약\s*|최대\s*|평균\s*)?({RANGE})\s*(시간|분|초|일|개월|년|회|원|kWh|킬로와트시)\s*{QUALIFIER}?\s*(?:의\s*)?(?=\**\s*{EFFECT_VERB})"
)
REVERSE_EFFECT_RE = re.compile(rf"({EFFECT_VERB}[가-힣]*\s*(?:효과|율|률)?\s*(?:은|는|이|가|:)?\s*)(?:약\s*)?({RANGE})\s*(%|배)")

_METRIC_RE = re.compile(
    r"(?:[가-힣]{0,8}(?:비용|수율|효율|정확도|신뢰도|회복률|회수율|생존율|순도|손실률|실패율|이병률|살포량|시간|에너지|소비량|노동력|감염|항균활성))"
)
_SENTENCE_RE = re.compile(r"[\s\S]+?(?:[.!?](?=\s|\Z)|\n|\Z)")
_PERF_NOUN_RE = re.compile(r"(?:회복률|회수율|정확도|신뢰도|효율|수율|생존율|순도)")

# 정성 표현을 남기려면 원문에도 같은 지표와 같은 방향의 효과가 있어야 한다.
_EFFECT_DIRECTIONS = [
    re.compile(r"절감|감소|감축|저감|단축|줄|낮|하락|축소|경감"),
    re.compile(r"향상|증가|증대|개선|높|늘|상승|제고"),
    re.compile(r"방지|억제|완화"),
]
# 근거 없는 수치에 붙은 서술어만 고친다. 관계없는 절·조사는 건드리지 않는다.
_PREDICATE = rf"(\**\s*)({EFFECT_VERB}[가-힣]*(?:\s+수\s+있[가-힣]*)?)"
_EFFECT_WITH_PREDICATE_RE = re.compile(EFFECT_FIGURE_RE.pattern + _PREDICATE)
_OTHER_WITH_PREDICATE_RE = re.compile(OTHER_EFFECT_FIGURE_RE.pattern + _PREDICATE)
_REVERSE_WITH_ENDING_RE = re.compile(REVERSE_EFFECT_RE.pattern + r"(?:이다|다)?")
_VERB_HEAD_RE = re.compile(EFFECT_VERB)
_STEM_ACTION = {"줄": "줄이", "높": "높이", "낮": "낮추", "늘": "늘리"}


def source_text(src: Optional[GroundingSource]) -> str:
    if not src:
        return ""
    claims = "\n".join(src.claims) if isinstance(src.claims, list) else str(src.claims or "")
    return "\n".join(p for p in (src.title, src.abstract, claims, src.description) if p)


def _norm_num(n: str) -> str:
    return re.sub(r"^0+(?=[0-9])", "", n.replace(",", ""))


def source_figures(src: Optional[GroundingSource]) -> SourceFigures:
    """원문에서 단위와 함께 쓰인 수치를 모은다(%·배). '73 내지 100%' 같은 범위의 하한도 포함한다."""
    text = source_text(src)

    def collect(unit: str) -> Set[str]:
        out: Set[str] = set()
        pattern = re.compile(rf"({NUM})(?:\s*(?:[~∼～〜\-–]|내지|에서|부터)\s*({NUM}))?\s*(?:{unit})")
        for m in pattern.finditer(text):
            out.add(_norm_num(m.group(1)))
            if m.group(2):
                out.add(_norm_num(m.group(2)))
        return out

    return SourceFigures(percent=collect("%|퍼센트|중량%|wt%"), times=collect("배"))


def _range_supported(rng: str, unit: str, figs: SourceFigures) -> bool:
    pool = figs.times if unit == "배" else figs.percent
    return all(_norm_num(n) in pool for n in re.split(r"\s*[~∼～〜\-–]\s*", rng))


def metric_terms(text: str) -> List[str]:
    return _METRIC_RE.findall(text)


def sentences(text: str) -> List[str]:
    return _SENTENCE_RE.findall(text)


def _contextual_support(rng: str, unit: str, sentence: str, src: GroundingSource) -> bool:
    """수치가 같다는 것만으로는(예: 성분 농도) 성능 근거가 아니다 — 같은 지표 문장에 있어야 한다."""
    terms = metric_terms(sentence)
    for excerpt in sentences(source_text(src)):
        if not _range_supported(rng, unit, source_figures(GroundingSource(description=excerpt))):
            continue
        if not re.search(EFFECT_VERB, excerpt) and not _PERF_NOUN_RE.search(excerpt):
            continue
        if any(word in terms for word in metric_terms(excerpt)):
            return True
    return False


def _qualitative_support(sentence: str, predicate: str, src: GroundingSource) -> bool:
    """수치를 뺀 정성 표현도 원문에 같은 지표·같은 방향의 효과가 있을 때만 그대로 둔다."""
    terms = metric_terms(sentence)
    direction = next((p for p in _EFFECT_DIRECTIONS if p.search(predicate)), None)
    return direction is not None and any(
        direction.search(excerpt) and any(term in terms for term in metric_terms(excerpt))
        for excerpt in sentences(source_text(src))
    )


def _soften_predicate(predicate: str, supported: bool) -> str:
    if supported:
        return predicate  # 원문에 있는 정성 표현은 그대로 (크기를 더하지 않음)
    head = _VERB_HEAD_RE.match(predicate)
    stem = head.group(0) if head else predicate
    action = _STEM_ACTION.get(stem, stem + "하")
    question = action + "는지"
    if predicate == stem:  # '절감 효과'처럼 뒤 명사를 꾸미는 꼴
        return question + " 확인이 필요한"
    adjective = re.fullmatch(r"(높|낮)(?:은|아)", predicate)
    if adjective:
        return adjective.group(1) + "은지" + (" 확인이 필요한" if predicate.endswith("은") else "는 확인이 필요해")
    if re.search(r"(?:며|면서)$", predicate):
        return question + "는 확인이 필요하며"
    if predicate.endswith("고"):
        return question + "는 확인이 필요하고"
    if re.search(r"(?:은|는|된|한|할|될|일)$", predicate):
        return question + " 확인이 필요한"
    if re.search(r"(?:해|하여|되어|시켜|줄어|늘어나)$", predicate):
        return question + "는 확인이 필요해"
    return question + "는 확인이 필요하다"


def _cleanup(body: str) -> str:
    body = re.sub(r"\*\*\s*\*\*", "", body)
    body = re.sub(r"정량적\s*(?=(?:개선\s*)?(?:효과|가치|성과))", "", body)
    body = re.sub(r"[ \t]{2,}", " ", body)
    return re.sub(r"[ \t]+([,.])", r"\1", body)


def strip_unsupported_effect_figures(summary: str, src: Optional[GroundingSource]) -> str:
    """기술분야·발명요약·농산업활용·상용화전망 섹션에서 원문에 없는 효과 수치(%, 배, 시간 등)만 완화하고,
    수치가 아닌 설명·문단·용도 표시는 그대로 둔다.

    원문을 알 수 없으면(빈 원문) 판단하지 않고 그대로 둔다.
    """
    if not summary:
        return summary
    if not source_text(src).strip():
        return summary
    assert src is not None

    def fix_sentence(sentence: str) -> str:
        changed = False

        def effect(m: re.Match) -> str:
            nonlocal changed
            if _contextual_support(m.group(1), m.group(2), sentence, src):
                return m.group(0)
            changed = True
            return m.group(3) + _soften_predicate(m.group(4), _qualitative_support(sentence, m.group(4), src))

        def ceiling(m: re.Match) -> str:
            nonlocal changed
            if _contextual_support(m.group(1), "%", sentence, src):
                return m.group(0)
            changed = True
            josa = m.group(3)
            return f"검증이 필요한 수준{m.group(2)}{'으로' if josa == '로' else josa}"

        def floor(m: re.Match) -> str:
            nonlocal changed
            if _contextual_support(m.group(1), "%", sentence, src):
                return m.group(0)
            changed = True
            return "검증이 필요한 "

        def other(m: re.Match) -> str:
            nonlocal changed
            rng, unit = m.group(1), m.group(2)
            # '100원'이 '1,100원'에, '3시간'이 '13시간'에 걸리지 않게 앞 숫자 경계를 둔다
            figure = re.compile(rf"(?<![0-9.,]){re.escape(rng)}\s*{re.escape(unit)}")
            supported = any(
                figure.search(excerpt)
                and re.search(EFFECT_VERB, excerpt)
                and any(term in metric_terms(sentence) for term in metric_terms(excerpt))
                for excerpt in sentences(source_text(src))
            )
            if supported:
                return m.group(0)
            changed = True
            return m.group(3) + _soften_predicate(m.group(4), _qualitative_support(sentence, m.group(4), src))

        def reverse(m: re.Match) -> str:
            nonlocal changed
            if _contextual_support(m.group(2), m.group(3), sentence, src):
                return m.group(0)
            changed = True
            return m.group(1) + "정량 확인이 필요하다"

        out = _EFFECT_WITH_PREDICATE_RE.sub(effect, sentence)
        out = CEILING_RE.sub(ceiling, out)
        out = FLOOR_NOUN_RE.sub(floor, out)
        out = _OTHER_WITH_PREDICATE_RE.sub(other, out)
        out = _REVERSE_WITH_ENDING_RE.sub(reverse, out)
        return _cleanup(out) if changed else sentence

    def fix_section(m: re.Match) -> str:
        heading, body = m.group(1), m.group(2)
        return heading + "".join(fix_sentence(s) for s in sentences(body))

    return EFFECT_SECTION_RE.sub(fix_section, summary)
