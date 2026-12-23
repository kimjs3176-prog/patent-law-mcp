"""공보 첫 면의 (73) 특허권자 / (71) 출원인 이름 추출기.

포팅 원본: patent-video-skill/toolkit/scripts/kipris.py (holders_from_text, _ADDR, _CORP, _CODE, _COUNTRY, _PROVINCE, _ORG)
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
_PROVINCE = re.compile(r"서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주")
_ORG = re.compile(r"(원|청|청장|대학교|대학|공사|공단|재단|재단법인|센터|연구소|연구원|협회|조합|회사|주식회사|군청|시청|도청)$")


# 원본과 다른 점: "대한민국 김연구"의 이름을 주소(…구·동)로 잘라 공동 권리자를 빠뜨리지 않는다
_STATE_AND_PERSON = re.compile(rf"대한민국 (?!(?:{_PROVINCE.pattern}))[가-힣]{{2,4}}")
# 줄바꿈된 주소 꼬리("3층 310", "지하 1층", "트 111동 803호")나 우편번호 (3M처럼 숫자로 시작하는 이름은 남김)
_TAIL = re.compile(r"[Bb지하 ]*[0-9][0-9\-]*(?:번지|층|호|동)?(\s|$)")
_UNIT_END = re.compile(r"[0-9]+\s*(?:동|층)\s*[0-9]+\s*호?$|\s[0-9]+호$")


def _joined_lines(block: str) -> List[str]:
    """줄바꿈으로 끊긴 주소를 잇는다: 닫히지 않은 괄호("…(봉명동,유" / "성자이)")와 "…1406" / "호 (다대동)"."""
    lines: List[str] = []
    deep = 0
    for line in re.split(r"\n+", block):
        line = re.sub(r"\s+", " ", line).strip(" ;" if deep else " ,;")
        if not line:
            continue
        if deep > 0 or lines and re.match(r"(?:호|동|층|번지)(?=[\s(,]|$)", line) and re.search(r"[0-9]$", lines[-1]):
            lines[-1] += line
        else:
            lines.append(line)
        deep = lines[-1].count("(") - lines[-1].count(")")
        if deep > 0 and len(lines[-1]) > 200:  # 끝내 닫히지 않는 괄호
            deep = 0
    return lines


def holders_from_text(txt: str) -> Tuple[List[str], Optional[str]]:
    """(73) 특허권자(등록공보) 또는 (71) 출원인(공개공보) 아래의 이름들. 반환: (이름 목록, "73"|"71"|None)"""
    first = txt.split("=====PAGE=====")[0]
    for kind, label in (("73", r"특\s*허\s*권\s*자"), ("71", r"출\s*원\s*인")):
        m = re.search(rf"\(\s*{kind}\s*\)\s*{label}\s*", first)
        if not m:
            continue
        rest = first[m.end():]
        stop = _CODE.search(rest)  # 다음 INID 코드, 예: (72) 발명자
        block = rest[: min(stop.start(), 3000)] if stop else rest[:400]  # 공동 권리자가 많으면 400자를 넘는다
        names: List[str] = []
        for line in _joined_lines(block):
            line = line.strip(" ,;")
            if not line or (line[0] in "(（" and not _CORP.match(line)) or _TAIL.match(line) or _UNIT_END.search(line):
                continue
            if _COUNTRY.match(line):  # 외국 권리자의 주소
                continue
            if " " not in line or _STATE_AND_PERSON.fullmatch(line):  # 한 단어는 이름 (경기도, 대구광역시, 김영동처럼 주소처럼 끝나도)
                cut = None
            else:  # 주소 줄, 또는 같은 줄에 주소가 붙은 이름
                head = _CORP.match(line) or _CORP_WORD.match(line)
                cut = _ADDR.search(line + " ", len(head.group(0)) if head else 0)
            if cut and cut.start() == 0 and _ORG.search(line) and not _ADDR.search(line + " ", cut.end()):
                cut = None  # 충청남도 농업기술원: 도 소속 기관이지 주소가 아님 (주소라면 '예산군 …'이 이어짐)
            line = (line[: cut.start()] if cut else line).strip(" ,;")
            if cut and _PROVINCE.fullmatch(line):  # 경기 수원시 …: 도 이름을 줄여 써도 주소
                continue
            if line.startswith("대한민국 ") and "(" not in line and not _ORG.search(line):  # 한 줄에 적힌 공동 권리자: 대한민국 홍길동
                if "대한민국" not in names:
                    names.append("대한민국")
                line = line[5:].strip()
            if line and len(line) <= 60 and line not in names and line.count("(") == line.count(")"):
                names.append(line)
        if names:
            return names, kind
    return [], None
