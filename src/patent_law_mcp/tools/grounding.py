"""요약문 수치 근거 확인

작성된 요약문에서 원문에 정량 근거가 없는 효과 수치('30% 절감', '2배 향상' 등)를 찾아 수치를 빼고,
그 서술어만 '확인이 필요하다'로 완화합니다 (원문에 같은 방향의 정성 표현이 있으면 서술어는 유지). 판정 규칙은 patent-summary-wizard summaryGrounding.ts를 옮긴 것입니다
(upstream/summary_grounding.py, scripts/sync_upstream.py로 변경 추적).
"""

import re
from typing import Annotated, Any, Dict, List, Literal

from pydantic import Field

from patent_law_mcp.answer import lead
from patent_law_mcp.upstream import summary_grounding

_FIGURE_TOKEN_RE = re.compile(r"(?<![0-9.,])[0-9]+(?:[.,][0-9]+)*(?:\s*[~∼～〜\-–]\s*[0-9]+(?:[.,][0-9]+)*)?\s*(?:%|배|시간|분|초|일|개월|년|회|원|kWh|킬로와트시)")


def _figure_tokens(text: str) -> List[str]:
    return [re.sub(r"\s+", "", t) for t in _FIGURE_TOKEN_RE.findall(text)]


SectionMode = Literal["auto", "sections_only", "whole_text"]


def _scope_label(whole: bool, text: str) -> str:
    if not whole:
        return "기술분야·발명요약·농산업활용·상용화전망 섹션"
    # 전체 텍스트를 '## 발명요약' 한 섹션으로 감싸 검사하므로, 본문 안의 다른 '## ' 제목 뒤는 검사 범위 밖이다
    if re.search(r"^##\s", text, re.M):
        return "전체 텍스트 중 첫 '## ' 제목 앞까지 (그 뒤 섹션은 검사하지 않음 — section_mode='sections_only'를 쓰거나 제목을 빼고 다시 실행)"
    return "전체 텍스트"


# 업스트림 규칙이 수치로 보지 않는 표기. 문장을 고치지는 않고 원문에 없으면 직접 확인하도록 알린다
_WORD_FIGURE_RE = re.compile(
    r"(?<![\d.,])\d[\d,.]{0,20}\s*퍼센트|(?<![가-힣])(?:두|세|네|다섯|여섯|열|수|몇|수십)\s*배(?=[^가-힣]|$|로|의|가|를|는|나|이상|이하|정도|까지|증|향|감|높|많)|절반|반감"
    r"|(?<![\d.,])\d[\d,.]{0,20}\s*(?:천|백|십)?\s*(?:만|억|조)\s*(?:원|톤|명|개)|(?<![\d.,])\d[\d,.]{0,20}\s*원(?![가-힣]*료)"
)


def _unhandled_figures(text: str, source: str) -> List[str]:
    """고쳐지지 않은 수치 표현 중 원문에 같은 표현(퍼센트는 %도)이 없는 것."""
    def plain(t: str) -> str:
        return re.sub(r"\s|(?<=\d),(?=\d{3}(?!\d))", "", t).replace("퍼센트", "%")

    src = plain(source)
    found = [m.group(0).strip() for m in _WORD_FIGURE_RE.finditer(text)]
    return list(dict.fromkeys(f for f in found if not re.search((r"(?<![\d.])" if f[0].isdigit() else "") + re.escape(plain(f)), src)))


def ground_summary_figures(
    summary_text: Annotated[str, Field(min_length=1, max_length=50_000)],
    source_text: Annotated[str, Field(min_length=1, max_length=300_000)],
    section_mode: SectionMode = "auto",
) -> Dict[str, Any]:
    """작성된 요약문에서 원문에 없는 효과 수치('30% 절감', '2배 향상', '3시간 단축', '99% 이상의 신뢰도' 등)를 찾아
    수치를 빼고 그 서술어만 '확인이 필요하다'로 완화합니다. 같은 문장의 다른 설명은 그대로 둡니다. (patent-summary-wizard summaryGrounding 포팅)

    원문의 같은 지표 문장에 같은 수치가 있을 때만 수치를 남깁니다 (성분 농도 등 다른 맥락의 같은 숫자는 근거로 보지 않음).

    Args:
        summary_text: 점검할 요약문
        source_text: 대조할 특허 원문 (초록·청구항·명세서)
        section_mode: "auto"(요약문에 '## 발명요약' 같은 제목이 있으면 그 섹션만, 없으면 전체),
            "sections_only"(업스트림과 같이 기술분야·발명요약·농산업활용·상용화전망 섹션만), "whole_text"(전체)
    """
    has_sections = bool(summary_grounding.EFFECT_SECTION_RE.search(summary_text))
    whole = section_mode == "whole_text" or (section_mode == "auto" and not has_sections)
    src = summary_grounding.GroundingSource(description=source_text)
    if whole:
        wrapped = f"## 발명요약\n{summary_text}"
        sanitized = summary_grounding.strip_unsupported_effect_figures(wrapped, src)[len("## 발명요약\n"):]
    else:
        sanitized = summary_grounding.strip_unsupported_effect_figures(summary_text, src)

    before, after = _figure_tokens(summary_text), _figure_tokens(sanitized)
    removed = list(before)
    for t in after:
        if t in removed:
            removed.remove(t)
    unhandled = _unhandled_figures(sanitized, source_text)
    if removed:
        conclusion = f"원문에 근거가 없는 수치 {len(removed)}개를 뺐습니다: {', '.join(removed)}. sanitized_text를 쓰십시오."
    elif sanitized != summary_text:
        conclusion = "원문 근거가 부족한 표현을 완화했습니다. sanitized_text를 쓰십시오."
    else:
        conclusion = "뺄 수치를 찾지 못했습니다."
    if unhandled:
        conclusion += f" 직접 확인할 표현이 {len(unhandled)}개 있습니다: {', '.join(unhandled)}."
    return lead({
        "sanitized_text": sanitized,
        "changed": sanitized != summary_text,
        "removed_figures": removed,
        **({"needs_manual_check": unhandled, "warnings": [
            f"자동으로 고치지 못한 표현이 원문에 없습니다: {', '.join(unhandled)}. 원문 근거를 확인하거나 문장에서 빼십시오."
        ]} if unhandled else {}),
        "scope": _scope_label(whole, summary_text),
        "upstream": "patent-summary-wizard summaryGrounding.ts",
    }, conclusion)
