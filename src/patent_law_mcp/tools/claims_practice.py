"""기술이전 권리범위 1차 대조 도구

출원·회피설계 자문이 아니라, 기술이전 상담 전에 '도입 희망 기업 제품 설명'이
청구항 구성요소를 담고 있는지 키워드 수준에서 1차로 대조합니다. 침해 감정이 아닙니다.
"""

import math
import re
from typing import Annotated, Any, Dict, List

from pydantic import Field

from patent_law_mcp.answer import lead
from patent_law_mcp.tools.claim_utils import is_dependent_claim, split_claim_elements
from patent_law_mcp.tools.numeric_limits import compare_limits

_STOPWORDS = {
    "상기", "포함", "포함하는", "있어서", "특징", "특징으로", "하는", "되는", "및", "또는", "각각", "복수", "복수의",
    "일측", "타측", "구비", "형성", "형성된", "배치", "배치되어", "위한", "위해", "의한", "따라", "통해", "이용",
    "이용한", "것을", "것", "단계", "부재", "수단", "적어도", "하나", "이상", "이하", "구성", "구성된", "기준", "중량", "내지",
}
_JOSA = ("으로부터", "에서의", "으로서", "으로써", "로부터", "에서", "에게", "으로", "로서", "로써", "부터", "까지",
         "와의", "과의", "하는", "되는", "하여", "되어", "하고", "되고", "된", "한", "을", "를", "이", "가", "은", "는", "의",
         "에", "와", "과", "로", "도", "만")
_STOPWORDS |= {
    "the", "said", "and", "or", "of", "to", "for", "with", "from", "into", "onto", "on", "in", "at", "by", "an",
    "wherein", "comprising", "comprises", "including", "configured", "which", "that", "each", "least", "one", "plurality",
}
# '흔들리지 않게', '끊김 없이'는 그 구성이 없다는 뜻이 아니다
_NEGATION = re.compile(r"(?<!끊김 )(?<!빈틈 )(?<!흔들림 )(?<!막힘 )(?<!손상 )(?<!중단 )없이|없는|없음|없다|없으며|미적용|미사용|미장착|제외|생략|불필요(?!한\s+\S+[을를])|배제|않(?!게|도록)|아니|\bno\b|\bnot\b|\bwithout\b|\bnone\b|\blacks?\b")
_NEGATION_BEFORE = re.compile(r"\b(?:without|no|not|lacks?|free of|absence of)\b[\w\s-]{0,12}$")


# '카메라를 사용하지 않도록'은 카메라가 없다는 뜻이지만 '히터는 전력을 많이 사용하지 않도록'은 아니다 (사이에 다른 목적어가 있음)
_NEGATED_SO_THAT = re.compile(
    r"\S{0,4}\s*(?:[가-힣]*[^을를\s]\s+){0,3}(?:(?:사용|포함|적용|장착|설치|이용|구비)하|쓰|두|넣|거치|갖추)지\s*않(?:게|도록)"
)
# '카메라를 쓰되 제어부는 없는'의 부정은 앞의 카메라에 걸리지 않는다
_WINDOW_END = re.compile(r"[.,;\n]|으나\s|지만\s|되\s|며\s|는데\s|(?:하|되|두|쓰|있|없|이|갖추|시키)고\s(?!있)|\s대신")
_LIST_REST = re.compile(r"(?:(?:와|과)?\s*,\s*[가-힣A-Za-z0-9]+(?=\s*,|\s+및\s))*(?:(?:와|과)?\s*,\s*(?=[가-힣A-Za-z0-9]+\s+및\s))?")


def _has_final_consonant(ch: str) -> bool:
    return "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0


def _single_syllable(token: str) -> str:
    """'쌀을'→'쌀', '콩을'→'콩'. '마을'처럼 받침과 조사가 맞지 않으면 한 단어로 보고 빈 값을 돌려줍니다."""
    if len(token) == 2 and token[1] == ("을" if _has_final_consonant(token[0]) else "를"):
        return token[0]
    return ""


def _keyword_pattern(keyword: str) -> str:
    """한 글자 낱말은 '물건' 속의 '물'처럼 다른 낱말의 일부와 맞지 않도록 낱말 경계와 조사까지 확인합니다."""
    if len(keyword) == 1 and not keyword.isascii():
        return rf"(?<![가-힣]){keyword}(?=(?:을|를|이|가|은|는|의|에|과|와|로|으로|에서|도|만)?(?![가-힣]))"
    if keyword.isascii() and (m := re.fullmatch(r"([a-z]{3,})(?:ing|ed|es|s)", keyword.lower())):
        return rf"\b{m.group(1)}(?:ings?|ed|es|s|ers?|ors?|e)?\b"  # drying ↔ dry, sensors ↔ sensor
    return re.escape(keyword.lower())


def _stem(token: str) -> str:
    if token.isascii():
        return token.lower()
    for j in _JOSA:
        if token.endswith(j) and len(token) - len(j) >= 2:
            return token[: -len(j)]
    return token


def _keywords(element: str) -> List[str]:
    if re.fullmatch(r"[가-힣]", element.strip()):
        return [element.strip()]  # '물', '배'처럼 한 글자로만 된 구성요소
    element = re.sub(r"^\[(?:전제부|특징부)\]\s*", "", element)
    out: List[str] = []
    for tok in re.findall(r"[가-힣A-Za-z0-9]{2,}", element):
        if tok.isdigit() or tok in _JOSA:  # '85℃에서'의 '에서'
            continue  # 수치는 compare_limits가 단위·대상과 함께 비교한다
        single = _single_syllable(tok)
        stem = single or _stem(tok)
        if (len(stem) >= 2 or single) and stem not in _STOPWORDS and tok.lower() not in _STOPWORDS and stem not in out:
            out.append(stem)
    return out


def _present(keyword: str, spec: str) -> str:
    """'present' | 'negated' | 'absent' — 키워드 직후 짧은 범위에 부정 표현이 있으면 negated."""
    found = False
    for m in re.finditer(_keyword_pattern(keyword), spec):
        found = True
        rest = spec[m.end(): m.end() + 80]
        if re.match(r"(?:을|를)?\s*대신(?![가-힣])", rest):
            continue  # '제어부 대신 릴레이를 쓴다'
        # '이송부, 카메라 및 제어부를 포함하지 않는다'의 부정은 나열한 모두에 걸린다
        window = rest[_LIST_REST.match(rest).end():][:40]  # type: ignore[union-attr]
        # 같은 절 끝까지 (예: "급속 냉각 설비는 사용하지 않는다")
        window = _WINDOW_END.split(window)[0]
        before = re.split(r"[.,;\n]", spec[max(0, m.start() - 25): m.start()])[-1]
        if not _NEGATION.search(window) and not _NEGATED_SO_THAT.match(window) and not _NEGATION_BEFORE.search(before):
            return "present"
    return "negated" if found else "absent"


def verify_tech_transfer_scope_match(
    claim_text: Annotated[str, Field(min_length=5)],
    target_product_spec: Annotated[str, Field(min_length=5)],
) -> Dict[str, Any]:
    """독립항 구성요소별로 기업 제품 설명에 해당 키워드가 있는지 대조합니다 (구성요소 완비 원칙 1차 점검).

    Args:
        claim_text: 대상 특허의 독립항 원문 (보통 청구항 1)
        target_product_spec: 도입 희망 기업의 제품·공정 설명
    """
    elements, subject = split_claim_elements(claim_text)
    if not elements:
        raise ValueError("청구항에서 구성요소를 찾지 못했습니다. 독립항 전문을 입력하십시오.")
    spec = target_product_spec.lower()

    results = []
    for idx, element in enumerate(elements, start=1):
        keywords = _keywords(element)
        states = {k: _present(k, spec) for k in keywords}
        present = [k for k, s in states.items() if s == "present"]
        negated = [k for k, s in states.items() if s == "negated"]
        limits = compare_limits(element, target_product_spec)
        need = max(1, math.ceil(len(keywords) / 2))

        if negated:
            status, matched = "명시적 부정 (확인 필요)", False
        elif any(x["result"] == "범위 밖" for x in limits):
            status, matched = "수치 범위 밖 (확인 필요)", False
        elif keywords and len(present) >= need:
            status, matched = "키워드 대응 (구성 충족 확인 필요)", True
        elif present:
            status, matched = "부분 일치 (확인 필요)", False
        else:
            status, matched = "제품 설명에서 확인되지 않음", False
        results.append({
            "element_id": f"구성 {idx}",
            "claim_statement": element,
            "keywords": keywords,
            "matched_keywords": present,
            "negated_keywords": negated,
            **({"numeric_limits": limits} if limits else {}),
            "company_product_status": status,
            "is_matched": matched,
        })

    matched_count = sum(r["is_matched"] for r in results)
    outside = [f"{x['claim_limit']} ↔ 제품 {x['product_value']}" for e in results for x in e.get("numeric_limits", []) if x["result"] == "범위 밖"]
    unknown_limits = [x["claim_limit"] for e in results for x in e.get("numeric_limits", []) if x["result"] != "범위 밖" and x["result"] != "범위 안"]
    partial = any(r["company_product_status"].startswith("부분") for r in results)
    if matched_count == len(results):
        verdict = (
            "모든 구성요소에서 일부 키워드가 대응됩니다. 구성요소 충족이나 권리범위 포함 여부를 "
            "확정한 결과가 아니므로 원문과 제품 사양을 대조하십시오."
        )
    elif matched_count or partial:
        verdict = (
            f"{len(results)}개 구성요소 중 {matched_count}개에서 키워드가 대응됩니다. "
            "누락·부정된 표현을 확인하고 구성요소 충족 여부는 별도로 검토하십시오."
        )
    else:
        verdict = "제품 설명에서 청구항 구성요소가 확인되지 않습니다. 대상 특허나 도입 범위를 다시 검토하십시오."

    dependent = is_dependent_claim(claim_text)
    if dependent:
        verdict = "종속항만 입력됐습니다. 인용한 상위 항의 구성요소도 모두 갖춰야 하므로 독립항부터 대조하십시오. " + verdict

    if outside:
        verdict = f"제품 수치가 청구항 범위를 벗어난 구성이 있습니다: {'; '.join(outside)}. 균등 여부는 별도로 검토하십시오. " + verdict
    if unknown_limits:
        verdict += f" 제품에서 확인할 수치: {', '.join(unknown_limits)}."

    gaps = [
        f"{re.sub(r'^.(?:전제부|특징부).', '', e['claim_statement']).strip()[:30]}({e['company_product_status'].split(' (')[0]})"
        for e in results if not e["is_matched"]
    ]
    conclusion = f"구성요소 {len(results)}개 중 {matched_count}개가 제품 설명과 대응합니다."
    if gaps:
        conclusion += f" 대응이 확인되지 않은 구성: {', '.join(gaps[:5])}{f' 외 {len(gaps) - 5}개' if len(gaps) > 5 else ''}."
    if unknown_limits:
        conclusion += f" 제품에서 확인할 수치: {', '.join(unknown_limits)}."
    if dependent:
        conclusion = "종속항만 입력돼 상위 항의 구성은 대조하지 않았습니다. " + conclusion
    return lead({
        **({"warnings": ["입력한 청구항은 다른 항을 인용하는 종속항입니다. 상위 항의 구성은 대조하지 않았습니다."]} if dependent else {}),
        "claimed_subject_matter": subject or "미확인",
        "verified_elements": results,
        "matched_elements": f"{matched_count}/{len(results)}",
        "licensing_necessity_evaluation": verdict,
        "method_note": "키워드와 수치 대조이며 동의어·상위개념·균등물은 판단하지 못합니다. 수치는 대상(예: 밀가루, 건조)과 단위가 함께 적힌 경우만 비교합니다. 부정 표현('~없이', '~미적용')은 불일치로 봅니다.",
        "disclaimer": "기술이전 상담용 1차 검토 자료이며, 침해 여부 판단은 변리사 감정을 거쳐야 합니다.",
    }, conclusion + " 키워드 1차 대조이며 침해 판단이 아닙니다.")

