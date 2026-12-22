// 원문에 없는 '효과 수치'를 요약서에서 걷어내는 결정론적 보정기.
// 원문(초록·청구항·설명)에 없는 "30% 이상 감소", "약제 낭비를 15% 이상 방지", "손실률을 5% 미만으로 억제"처럼
// AI가 지어낸 정량 효과는 농가가 사실로 읽기 쉬우므로, 수치만 빼고 같은 문장을 정성 표현으로 남긴다.
// 원문에 있는 수치(청구항의 배합비·회복률 등)와 시장 섹션(별도 신뢰 규칙 적용)은 건드리지 않는다.

export interface GroundingSource {
  title?: string;
  abstract?: string;
  claims?: string[] | string;
  description?: string;
}

/** 모든 기술 설명의 효과 수치를 검사한다. 별도 검증하는 시장 수치는 제외한다. */
const EFFECT_SECTION_RE = /(^##[ \t]*(?:기술\s*분야|발명\s*요약|농산업\s*활용|상용화\s*전망)[^\n]*\n)([\s\S]*?)(?=^##\s|$(?![\s\S]))/gm;

const NUM = String.raw`\d+(?:[.,]\d+)*`;
const RANGE = String.raw`${NUM}(?:\s*[~∼～〜\-–]\s*${NUM})?`;
// 효과를 나타내는 서술어(어간). 수치 바로 뒤에 와야 '효과 수치'로 본다.
const EFFECT_VERB = String.raw`(?:절감|감소|감축|저감|향상|증가|증대|개선|단축|방지|억제|줄|높|낮|늘|상승|하락|제고|축소|완화|경감)`;
const QUALIFIER = String.raw`(?:이상|이하|가량|내외|정도|수준|까지|가까이|남짓)`;

// "기존 대비 약 70% 이상 절감", "이병률 30% 이상 감소", "약제 낭비를 15% 이상 방지", "약 2.5배 향상"
const EFFECT_FIGURE_RE = new RegExp(
  String.raw`(?:(?:기존|종전|관행|일반)\s*(?:[가-힣]{1,6}\s*)?대비\s*)?(?:약\s*|최대\s*|평균\s*)?(${RANGE})\s*(%|배)\s*${QUALIFIER}?\s*(?:의\s*)?(?=\**\s*${EFFECT_VERB})`,
  "g",
);
// "실패율을 10% 미만으로 억제" → "실패율을 낮은 수준으로 억제"
const CEILING_RE = new RegExp(String.raw`(?:약\s*)?(${RANGE})\s*%\s*(?:미만|이하|이내)(\**)\s*(으로|로)(?=\s)`, "g");
// "99% 이상의 신뢰도로" → "높은 신뢰도로"
const FLOOR_NOUN_RE = new RegExp(
  String.raw`(?:약\s*)?(${RANGE})\s*%\s*(?:이상|대)의\s*(?=\**\s*(?:신뢰도|정확도|정확성|판별률|판별\s*정확도|재현성|검출률|회수율|생존율|순도|효율))`,
  "g",
);

function sourceText(src: GroundingSource | null | undefined): string {
  if (!src) return "";
  const claims = Array.isArray(src.claims) ? src.claims.join("\n") : String(src.claims ?? "");
  return [src.title, src.abstract, claims, src.description].filter(Boolean).join("\n");
}

const normNum = (n: string) => n.replace(/,/g, "").replace(/^0+(?=\d)/, "");

export interface SourceFigures { percent: Set<string>; times: Set<string> }

/**
 * 원문에서 단위와 함께 쓰인 수치를 모은다(%·배). "73 내지 100%"처럼 범위로 쓰인 하한도 포함한다.
 * 단위 없이 나온 숫자(서열번호·청구항 번호 등)는 효과 수치의 근거로 보지 않는다.
 */
export function sourceFigures(src: GroundingSource | null | undefined): SourceFigures {
  const text = sourceText(src);
  const collect = (unit: string) => {
    const out = new Set<string>();
    const re = new RegExp(String.raw`(${NUM})(?:\s*(?:[~∼～〜\-–]|내지|에서|부터)\s*(${NUM}))?\s*(?:${unit})`, "g");
    for (const m of text.matchAll(re)) {
      out.add(normNum(m[1]));
      if (m[2]) out.add(normNum(m[2]));
    }
    return out;
  };
  return { percent: collect("%|퍼센트|중량%|wt%"), times: collect("배") };
}

function rangeSupported(range: string, unit: string, figs: SourceFigures): boolean {
  const set = unit === "배" ? figs.times : figs.percent;
  return range.split(/\s*[~∼～〜\-–]\s*/).every((n) => set.has(normNum(n)));
}

// Lexical metric stems only; never rewrite Korean words or particles in the output.
const metricTerms = (text: string): string[] => text.match(/(?:[가-힣]{0,8}(?:비용|수율|효율|정확도|신뢰도|회복률|회수율|생존율|순도|손실률|실패율|이병률|살포량|시간|에너지|소비량|노동력|감염|항균활성))/g) ?? [];
const sentences = (text: string): string[] => text.match(/[\s\S]+?(?:[.!?](?=\s|$)|\n|$)/g) ?? [];

/** A matching number alone (e.g. ingredient concentration) is not evidence of performance. */
function contextualSupport(range: string, unit: string, sentence: string, src: GroundingSource): boolean {
  const terms = metricTerms(sentence);
  return sentences(sourceText(src)).some((excerpt) => {
    if (!rangeSupported(range, unit, sourceFigures({ description: excerpt }))) return false;
    if (!new RegExp(EFFECT_VERB).test(excerpt) && !/(?:회복률|회수율|정확도|신뢰도|효율|수율|생존율|순도)/.test(excerpt)) return false;
    return metricTerms(excerpt).some((word) => terms.includes(word));
  });
}

const EFFECT_DIRECTIONS = [
  /절감|감소|감축|저감|단축|줄|낮|하락|축소|경감/,
  /향상|증가|증대|개선|높|늘|상승|제고/,
  /방지|억제|완화/,
];

/** Qualitative support still needs the same metric and effect direction. */
function qualitativeSupport(sentence: string, predicate: string, src: GroundingSource | null | undefined): boolean {
  const terms = metricTerms(sentence);
  const direction = EFFECT_DIRECTIONS.find((pattern) => pattern.test(predicate));
  return !!direction && sentences(sourceText(src)).some((excerpt) =>
    direction.test(excerpt) && metricTerms(excerpt).some((term) => terms.includes(term)));
}

// Only rewrite the predicate attached to a rejected figure, never unrelated clauses or particles.
const PREDICATE = String.raw`(\**\s*)(${EFFECT_VERB}[가-힣]*(?:\s+수\s+있[가-힣]*)?)`;
function softenPredicate(predicate: string, supported: boolean): string {
  const stem = predicate.match(new RegExp(`^${EFFECT_VERB}`))?.[0] ?? predicate;
  const action = stem === "줄" ? "줄이" : stem === "높" ? "높이" : stem === "낮" ? "낮추" : stem === "늘" ? "늘리" : stem + "하";
  const question = action.endsWith("하") ? action.slice(0, -1) + "하는지" : action + "는지";
  // Keeping source-supported qualitative wording does not add magnitude (e.g. 'significant').
  if (supported) return predicate;
  // A bare effect noun modifies the following noun (절감 효과), not a sentence ending.
  if (predicate === stem) return question + " 확인이 필요한";
  // Preserve adjective direction and grammatical role (높은 수율 / 낮아 후속 처리가…).
  const adjective = /^(높|낮)(?:은|아)$/.exec(predicate);
  if (adjective) return adjective[1] + "은지" + (predicate.endsWith("은") ? " 확인이 필요한" : "는 확인이 필요해");
  if (/(?:며|면서)$/.test(predicate)) return question + "는 확인이 필요하며";
  if (/고$/.test(predicate)) return question + "는 확인이 필요하고";
  if (/(?:은|는|된|한|할|될|일)$/.test(predicate)) return question + " 확인이 필요한";
  if (/(?:해|하여|되어|시켜|줄어|늘어나)$/.test(predicate)) return question + "는 확인이 필요해";
  return question + "는 확인이 필요하다";
}

const OTHER_EFFECT_FIGURE_RE = new RegExp(String.raw`(?:약\s*|최대\s*|평균\s*)?(${RANGE})\s*(시간|분|초|일|개월|년|회|원|kWh|킬로와트시)\s*${QUALIFIER}?\s*(?:의\s*)?(?=\**\s*${EFFECT_VERB})`, "g");
const REVERSE_EFFECT_RE = new RegExp(String.raw`(${EFFECT_VERB}[가-힣]*\s*(?:효과|율|률)?\s*(?:은|는|이|가|:)?\s*)(?:약\s*)?(${RANGE})\s*(%|배)`, "g");

function cleanup(body: string): string {
  return body
    .replace(/\*\*\s*\*\*/g, "")
    // 수치를 뺀 문장에 남는 "정량적 개선 효과" 같은 표현도 정성 표현으로 맞춘다.
    .replace(/정량적\s*(?=(?:개선\s*)?(?:효과|가치|성과))/g, "")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/[ \t]+([,.])/g, "$1");
}

/**
 * 효과 수치만 완화하고 비수치 설명·문단·용도 표시를 보존한다.
 * 원문을 알 수 없으면(빈 원문) 판단하지 않고 그대로 둔다.
 */
export function stripUnsupportedEffectFigures(summary: string, src: GroundingSource | null | undefined): string {
  if (!summary) return summary;
  if (!sourceText(src).trim()) return summary;
  return summary.replace(EFFECT_SECTION_RE, (_m, heading: string, body: string) => {
    // Split only at sentence endings, not decimal points. Keep every original separator.
    const outBody = sentences(body).map((sentence: string) => {
    let changed = false;
    let out = sentence.replace(new RegExp(EFFECT_FIGURE_RE.source + PREDICATE, "g"), (full: string, range: string, unit: string, gap: string, predicate: string) => {
      if (src && contextualSupport(range, unit, sentence, src)) return full;
      changed = true;
      return gap + softenPredicate(predicate, qualitativeSupport(sentence, predicate, src));
    });
    out = out.replace(CEILING_RE, (full: string, range: string, bold: string, josa: string) => {
      if (src && contextualSupport(range, "%", sentence, src)) return full;
      changed = true;
      return `검증이 필요한 수준${bold}${josa === "로" ? "으로" : josa}`;
    });
    out = out.replace(FLOOR_NOUN_RE, (full: string, range: string) => {
      if (src && contextualSupport(range, "%", sentence, src)) return full;
      changed = true;
      return "검증이 필요한 ";
    });
    out = out.replace(new RegExp(OTHER_EFFECT_FIGURE_RE.source + PREDICATE, "g"), (full: string, range: string, unit: string, gap: string, predicate: string) => {
      const supported = sentences(sourceText(src)).some((excerpt) => {
        const figure = new RegExp(`${range.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*${unit}`);
        return figure.test(excerpt) && new RegExp(EFFECT_VERB).test(excerpt) && metricTerms(excerpt).some((term) => metricTerms(sentence).includes(term));
      });
      if (supported) return full;
      changed = true;
      return gap + softenPredicate(predicate, qualitativeSupport(sentence, predicate, src));
    });
    out = out.replace(new RegExp(REVERSE_EFFECT_RE.source + "(?:이다|다)?", "g"), (full: string, prefix: string, range: string, unit: string) => {
      if (src && contextualSupport(range, unit, sentence, src)) return full;
      changed = true;
      return prefix + "정량 확인이 필요하다";
    });
    return changed ? cleanup(out) : sentence;
    }).join("");
    return heading + outBody;
  });
}
