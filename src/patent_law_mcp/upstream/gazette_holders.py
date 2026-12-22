"""공보 첫 면의 (73) 특허권자 / (71) 출원인 이름 추출기.

포팅 원본: patent-video-skill/toolkit/scripts/kipris.py (holders_from_text, _ADDR, _CORP, _CODE, _COUNTRY, _ORG)
주소 줄(과 줄바꿈된 주소 꼬리)을 버리고 이름만 남긴다.
"""

import re
from typing import List, Optional, Tuple

_ADDR = re.compile(
    r"(특별시|광역시|특별자치|[가-힣]+도\s|[가-힣]+시\s|[가-힣]+군\s|[가-힣]+구\s|(?<![가-힣\d])[가-힣\d]+(로|길)\s*\d|번지|(?<!\d)\d+-\d+|[가-힣]+(읍|면|동)\s|\b\d{5}\b)"
)
_CORP = re.compile(r"[(（]\s*(?:주|재|사|유|학|합)\s*[)）]|㈜")  # (주)한국바이오는 주소 꼬리가 아니라 이름
_CODE = re.compile(r"\(\s*(\d{2})\s*\)")
# "주식회사 대동"의 '대동 '을 주소(…동)로 자르지 않도록 법인 형태어 + 이름 한 단어는 건너뛰고 주소를 찾는다
_CORP_WORD = re.compile(r"(?:주식회사|유한회사|유한책임회사|합자회사|재단법인|사단법인|학교법인|농업회사법인|영농조합법인|사회복지법인|의료법인)\s+\S+")
# 외국 권리자의 주소 줄은 국가 이름으로 시작한다: "미국 캘리포니아 94043 …"은 두 번째 권리자가 아님
_COUNTRY = re.compile(
    r"(미국|미합중국|일본국|일본|중국|중화인민공화국|대만|독일|독일연방공화국|영국|프랑스|스위스|네덜란드|이탈리아|스페인|"
    r"캐나다|호주|오스트레일리아|벨기에|덴마크|스웨덴|핀란드|노르웨이|오스트리아|이스라엘|싱가포르|인도)\s"
)
_ORG = re.compile(r"(원|청|청장|대학교|대학|공사|공단|재단|재단법인|센터|연구소|연구원|협회|조합|회사|주식회사|군청|시청|도청)$")


def holders_from_text(txt: str) -> Tuple[List[str], Optional[str]]:
    """(73) 특허권자(등록공보) 또는 (71) 출원인(공개공보) 아래의 이름들. 반환: (이름 목록, "73"|"71"|None)"""
    first = txt.split("=====PAGE=====")[0]
    for kind, label in (("73", r"특\s*허\s*권\s*자"), ("71", r"출\s*원\s*인")):
        m = re.search(rf"\(\s*{kind}\s*\)\s*{label}\s*", first)
        if not m:
            continue
        rest = first[m.end():]
        stop = _CODE.search(rest)  # 다음 INID 코드, 예: (72) 발명자
        block = (rest[: stop.start()] if stop else rest)[:400]
        names: List[str] = []
        for line in re.split(r"\n+", block):
            line = re.sub(r"\s+", " ", line).strip(" ,;")
            if not line or (line[0] in "(（" and not _CORP.match(line)) or re.match(r"[0-9][0-9\-]*(\s|$)", line):
                continue  # 줄바꿈된 주소 꼬리나 우편번호 (3M처럼 숫자로 시작하는 이름은 남김)
            if _COUNTRY.match(line):  # 외국 권리자의 주소
                continue
            if " " not in line:  # 한 단어는 이름 (경기도, 대구광역시, 김영동처럼 주소처럼 끝나도)
                cut = None
            else:  # 주소 줄, 또는 같은 줄에 주소가 붙은 이름
                head = _CORP.match(line) or _CORP_WORD.match(line)
                cut = _ADDR.search(line + " ", len(head.group(0)) if head else 0)
            if cut and cut.start() == 0 and _ORG.search(line) and not _ADDR.search(line + " ", cut.end()):
                cut = None  # 충청남도 농업기술원: 도 소속 기관이지 주소가 아님 (주소라면 '예산군 …'이 이어짐)
            line = (line[: cut.start()] if cut else line).strip(" ,;")
            if line and len(line) <= 60 and line not in names:
                names.append(line)
        if names:
            return names, kind
    return [], None
