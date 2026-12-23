"""특허 원문 수집기 (KIPRIS Plus 공식 API + Google Patents 공개 웹)

- 출원번호: KIPRIS Plus API로만 조회합니다 (환경변수 KIPRIS_API_KEY 필요).
  Google Patents는 출원번호로 직접 조회할 수 없고, 같은 숫자의 공개번호는 전혀 다른 특허이기 때문입니다.
- 등록번호·공개번호: Google Patents에서 조회한 뒤, 받은 문서의 번호가 요청 번호와 같은지 검증합니다.
  KIPRIS 키가 있으면 확인된 출원번호로 KIPRIS 공식 서지를 이어서 조회합니다.
- 어느 경로로도 확인하지 못하면 다른 특허나 가상 데이터를 대신 돌려주지 않고 found=False와 사유를 반환합니다.

KIPRIS 응답 구조는 patent-video-skill/toolkit/scripts/kipris.py의 parse()와 같은 경로를 사용합니다.
"""

import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple

import httpx
from bs4 import BeautifulSoup
from pydantic import Field

from patent_law_mcp import cache, net
from patent_law_mcp.config import settings, today_kst
from patent_law_mcp.tools.claim_utils import normalize_ws

KIPRIS_API_BASE = "https://plus.kipris.or.kr/kipo-api/kipi/patUtiModInfoSearchSevice/getBibliographyDetailInfoSearch"
GOOGLE_PATENTS_URL = "https://patents.google.com/patent/{gid}/ko"
RETRY_DELAY_SECONDS = 2.0

NumberType = Literal["auto", "application", "registration", "publication"]
_KIND_LABELS = {"application": "출원번호", "registration": "등록번호", "publication": "공개번호"}


@dataclass(frozen=True)
class KrPatentNumber:
    kind: str     # application | registration | publication
    digits: str   # 출원·공개: 13자리(10YYYYNNNNNNN), 등록: 9자리(10NNNNNNN)
    display: str
    google_id: Optional[str]

    @property
    def label(self) -> str:
        return _KIND_LABELS[self.kind]


def parse_kr_patent_number(identifier: str, number_type: NumberType = "auto") -> KrPatentNumber:
    """한국 특허 출원·등록·공개번호를 해석합니다. 형식이 맞지 않으면 ValueError를 냅니다.

    auto 판정: 7·9자리 → 등록번호, 13자리 → 출원번호.
    13자리 공개번호(10-YYYY-NNNNNNN)는 출원번호와 형식이 같으므로 number_type="publication"으로 지정해야 합니다.
    """
    text = unicodedata.normalize("NFKC", identifier).strip().upper()  # 전각 숫자도 읽는다
    if re.search(r"PCT\s*/", text):
        raise ValueError(f"'{identifier}'은(는) 국제출원번호라 조회할 수 없습니다. 국제공개번호(예: WO 2020/123456)나 국내 출원·등록번호를 입력하십시오.")
    if number_type == "auto":
        # "공개번호 10-2011-0091428"처럼 종류를 함께 적으면 그 종류로 본다 — 출원번호와 형식이 같아 숫자만으로는 다른 특허를 찾게 된다
        labels = {kind for word, kind in (("출원", "application"), ("등록", "registration"), ("공개", "publication")) if word in re.sub(r"출원\s*공개", "공개", text)}
        if len(labels) == 1:
            number_type = labels.pop()  # type: ignore[assignment]
        elif re.search(r"(?<!\d)10-\d{7}-\d{4}(?!\d)", text):
            number_type = "registration"  # 등록원부 표기 10-1099619-0000
    raw = re.sub(r"[\s\-제호]", "", text)
    m = re.fullmatch(r"KR(\d+)([AB]\d?)", raw)
    if m:
        digits, kind_code = m.groups()
        # B = 등록공보. A는 공개공보지만 Google 특허는 출원번호도 KR1020080119257A처럼 13자리+A로 적으므로
        # 13자리+A는 auto에서 출원번호로 본다 (공개번호면 number_type="publication"으로 지정)
        if kind_code.startswith("B"):
            inferred = "registration"
        elif len(digits) == 13:
            inferred = "application"
        else:
            inferred = "publication"
            if len(digits) == 11:
                digits = "10" + digits
        if number_type == "auto":
            number_type = inferred
    else:
        digits = re.sub(r"\D", "", raw)

    if number_type == "auto":
        if len(digits) in (7, 9):
            number_type = "registration"
        elif len(digits) == 13:
            # KIPRIS 등록번호 표기(1008932070000)는 연도 자리가 연도가 아니다 (patent-video-skill other_number)
            as_register = digits.startswith("10") and digits.endswith("0000") and not 1948 <= int(digits[2:6]) <= 2100
            number_type = "registration" if as_register else "application"
        else:
            raise ValueError(f"'{identifier}'은(는) 인식할 수 없는 번호 형식입니다. 예: 10-2010-0062402(출원), 10-1070281(등록)")

    if len(digits) in (9, 13) and digits.startswith("20"):
        raise ValueError("실용신안(20-)은 지원하지 않습니다. 특허(10-) 번호를 입력하십시오. "
                         "실용신안의 존속기간·등록료는 출원일과 등록일을 넣어 calculate_annuity_schedule(right_type='utility_model')로 계산할 수 있습니다.")

    if len(digits) == 9 and digits.startswith("30"):
        raise ValueError("디자인(30-)은 지원하지 않습니다. 특허(10-) 번호를 입력하십시오.")

    if number_type == "registration":
        if len(digits) == 7:
            digits = "10" + digits
        elif len(digits) == 13 and digits.startswith("10") and digits.endswith("0000"):
            digits = digits[:9]  # KIPRIS 등록번호 표기(10NNNNNNN0000)
        if not (len(digits) == 9 and digits.startswith("10")):
            raise ValueError(f"등록번호 형식이 아닙니다: '{identifier}' (예: 10-1070281)")
        return KrPatentNumber("registration", digits, f"10-{digits[2:]}", f"KR{digits}B1")

    if not (len(digits) == 13 and digits.startswith("10")):
        raise ValueError(f"{_KIND_LABELS[number_type]} 형식이 아닙니다: '{identifier}' (예: 10-2010-0062402)")
    year = int(digits[2:6])
    if not 1948 <= year <= today_kst().year + 1:
        raise ValueError(f"번호의 연도({year})가 올바르지 않습니다: '{identifier}'")
    display = f"10-{digits[2:6]}-{digits[6:]}"
    google_id = f"KR{digits[2:]}A" if number_type == "publication" else None
    return KrPatentNumber(number_type, digits, display, google_id)


def _http_get(url: str, **kwargs: Any) -> httpx.Response:
    return net.http_get(url, **kwargs)


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def _format_app(d: str) -> str:
    return f"{d[:2]}-{d[2:6]}-{d[6:13]}" if len(d) >= 13 else d


def _format_reg(d: str) -> str:
    return f"{d[:2]}-{d[2:9]}" if len(d) >= 9 else d


# ---------------------------------------------------------------- Google Patents
def parse_google_patents_html(html: str) -> Dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")

    def meta(name: str, scheme: Optional[str] = None) -> List[str]:
        attrs = {"name": name, **({"scheme": scheme} if scheme else {})}
        return [normalize_ws(m.get("content", "")) for m in soup.find_all("meta", attrs) if m.get("content")]

    def first_meta(name: str) -> str:
        values = meta(name)
        return values[0] if values else ""

    claims: List[str] = []
    section = soup.find("section", {"itemprop": "claims"})
    if section:
        for div in section.find_all("div", class_="claim", attrs={"num": True}):
            # 번호 있는 청구항 안에 중첩된 경우만 건너뜀 (US 페이지는 독립항을 번호 없는 div.claim으로 한 번 더 감쌈)
            if div.find_parent("div", class_="claim", attrs={"num": True}):
                continue
            text = re.sub(r"^\d+\s*[.)]\s*", "", normalize_ws(div.get_text(" ", strip=True)))
            if text:
                claims.append(text)

    abstract_div = soup.find("div", class_="abstract") or soup.find("section", {"itemprop": "abstract"})
    filing = soup.find(itemprop="filingDate")
    status = soup.find(itemprop="legalStatusIfi")
    cpc = []
    for li in soup.find_all("li", itemprop="classifications"):
        code = li.find(itemprop="Code")
        if li.find(itemprop="Leaf") and code and code.text.strip() not in cpc:
            cpc.append(code.text.strip())

    def number_part(value: str) -> str:
        # "KR:1020080119257A" / "KR:101070281:B1" / "KR:20100062402:A" -> 국가코드·종류코드를 뺀 번호
        m = re.search(r"KR:?(\d+)", value)
        return m.group(1) if m else ""

    events = []
    for ev in soup.find_all(attrs={"itemprop": "events"}):
        fields = {c.get("itemprop"): normalize_ws(c.get_text(" ", strip=True)) for c in ev.find_all(attrs={"itemprop": True})}
        if fields.get("title"):
            events.append({"date": fields.get("date", ""), "title": fields["title"], "type": fields.get("type", "")})

    app_d = number_part(first_meta("citation_patent_application_number"))
    reg_d = number_part(first_meta("citation_patent_number"))
    pub_d = number_part(first_meta("citation_patent_publication_number"))

    return {
        "title": first_meta("DC.title"),
        "application_number": _format_app(app_d) if app_d else "",
        "application_date": filing.text.strip() if filing else "",
        "register_number": _format_reg(reg_d) if reg_d else "",
        "publication_number": _format_app("10" + pub_d) if len(pub_d) == 11 else "",
        "applicants": meta("DC.contributor", "assignee"),
        "inventors": meta("DC.contributor", "inventor"),
        "register_status": f"{status.text.strip()} (Google 추정 상태, 공식 법적 상태 아님)" if status else "",
        "ipc_codes": [],
        "cpc_codes": cpc,
        "abstract": normalize_ws(abstract_div.get_text(" ", strip=True)) if abstract_div else "",
        "claims": claims,
        "events": events,
        "_meta_numbers": [v for v in (first_meta("citation_patent_number"), first_meta("citation_patent_publication_number")) if v],
        "_check": {"application": app_d, "registration": reg_d, "publication": ("10" + pub_d) if len(pub_d) == 11 else ""},
    }


def fetch_from_google_patents(num: KrPatentNumber) -> Tuple[Optional[Dict[str, Any]], str]:
    if not num.google_id:
        return None, "Google Patents는 출원번호로 조회할 수 없습니다 (같은 숫자의 공개번호는 다른 특허입니다)."

    url = GOOGLE_PATENTS_URL.format(gid=num.google_id)
    headers = {"Accept-Language": "ko-KR,ko;q=0.9"}
    resp = None
    for attempt in range(2):
        try:
            resp = _http_get(url, headers=headers, follow_redirects=True, timeout=settings.request_timeout_seconds)
        except httpx.HTTPError as e:
            return None, f"Google Patents 접속 실패 ({type(e).__name__})"
        if resp.status_code in (429, 503) and attempt == 0:
            time.sleep(RETRY_DELAY_SECONDS)
            continue
        break

    if resp.status_code == 404:
        return None, f"Google Patents에 {num.google_id} 문서가 없습니다 (404)."
    if resp.status_code != 200:
        return None, f"Google Patents 응답 오류 (HTTP {resp.status_code}; 429·503은 일시적 접속 제한이므로 잠시 후 재시도)"

    data = parse_google_patents_html(resp.text)
    found = data["_check"].get(num.kind, "")
    if found != num.digits:
        return None, (
            f"받은 문서의 {num.label}({found or '없음'})가 요청 번호({num.digits})와 달라 결과를 버렸습니다."
        )
    if not data["claims"]:
        return None, "문서는 찾았지만 청구항을 읽지 못했습니다 (페이지 구조 변경 가능성)."
    data["source"] = "Google Patents 공개 웹"
    return data, f"Google Patents에서 {num.label} 일치 확인"


# ---------------------------------------------------------------- KIPRIS Plus
def _text(el: Optional[ET.Element], path: str) -> str:
    if el is None:
        return ""
    n = el.find(path)
    return (n.text or "").strip() if n is not None and n.text else ""


class KiprisKeyError(LookupError):
    """인증키가 거부되었거나 일일 호출 한도를 다 썼습니다. 이후 호출도 같은 이유로 실패합니다."""


# KIPRIS는 오류도 HTTP 200과 <successYN>N</successYN>로 답한다. 아래 resultCode는 인증키·호출 한도 오류다.
# 포팅 원본: patent-video-skill/toolkit/scripts/kipris.py (_KEY_CODES, _KEY_MSG, api_check)
_KEY_CODES = {"20", "21", "22", "30", "31", "32", "33"}
_KEY_MSG = re.compile(r"KEY|LIMITED_NUMBER|ACCESS_DENIED|EXPIRED|UNREGISTERED_IP|UNSIGNED|서비스\s*키|인증\s*키|트래픽|한도", re.I)
KEY_ERROR_HELP = ("커넥터 요청 헤더 x-api-key에 넣은 본인 KIPRIS 키(로컬 실행은 KIPRIS_API_KEY)가 맞는지, "
                  "호출 한도를 넘지 않았는지 확인하십시오")
SERVER_KEY_ERROR_HELP = ("이 서버의 공용(기관) KIPRIS 키가 호출 한도를 넘었거나 동작하지 않습니다. "
                         "본인 KIPRIS Plus 키가 있으면 커넥터 요청 헤더 x-api-key로 보내 공식 검색을 쓰고, 없으면 서버 운영자에게 알리십시오")


def key_error_help() -> str:
    """키 오류 안내 — 공용 키를 쓰는 사용자에게 '본인 키를 확인하라'고 하지 않도록 키 출처별로 다르게."""
    return SERVER_KEY_ERROR_HELP if settings.kipris_key_source == "server" else KEY_ERROR_HELP


def key_used_label() -> str:
    return {"user": "사용자 본인 키(x-api-key)", "server": "서버 공용(기관) 키"}.get(settings.kipris_key_source, "")


def kipris_api_check(root: ET.Element) -> None:
    """오류 응답이면 예외를 냅니다 (인증키·한도 오류는 KiprisKeyError). item이 없는 것만으로는 오류로 보지 않습니다."""
    code = _text(root, ".//header/resultCode") or _text(root, ".//returnReasonCode")  # 뒤쪽: data.go.kr 게이트웨이 형식
    failed = (_text(root, ".//header/successYN").upper() == "N" or bool(_text(root, ".//returnReasonCode"))
              or code.strip() not in ("", "0", "00"))  # successYN이 빠진 오류 응답(예: resultCode 22 한도 초과)도 오류로
    if not failed:
        return
    msg = _text(root, ".//header/resultMsg") or _text(root, ".//returnAuthMsg") or _text(root, ".//errMsg")
    err = f"{code} {msg}".strip() or ET.tostring(root, encoding="unicode")[:300]
    raise (KiprisKeyError if code in _KEY_CODES or _KEY_MSG.search(msg) else LookupError)(err)


def mask_key(text: str, key: str) -> str:
    return text.replace(key, "***") if key else text


def parse_kipris_xml(raw: bytes) -> Dict[str, Any]:
    """KIPRIS getBibliographyDetailInfoSearch 응답 XML을 해석합니다 (patent-video-skill kipris.parse와 동일 경로)."""
    root = ET.fromstring(raw)
    kipris_api_check(root)
    item = root.find(".//item")
    if item is None:
        msg = _text(root, ".//resultMsg") or _text(root, ".//errMsg") or "응답에 특허 정보(item)가 없습니다."
        raise LookupError(msg)

    b = item.find("biblioSummaryInfoArray/biblioSummaryInfo")
    ipc = [t for t in (_text(i, "ipcNumber") for i in item.findall("ipcInfoArray/ipcInfo")) if t]
    reg_d = _digits(_text(b, "registerNumber"))
    open_d = _digits(_text(b, "openNumber"))
    return {
        "title": _text(b, "inventionTitle"),
        "application_number": _format_app(_digits(_text(b, "applicationNumber"))),
        "application_date": _text(b, "applicationDate"),
        "register_number": _format_reg(reg_d) if reg_d else "",
        "register_date": _text(b, "registerDate"),
        "publication_number": _format_app(open_d) if len(open_d) >= 13 else "",
        "register_status": _text(b, "registerStatus"),
        "ipc_codes": ipc,
        "cpc_codes": [],
        "applicants": [t for t in (_text(a, "name") for a in item.findall("applicantInfoArray/applicantInfo")) if t],
        "inventors": [t for t in (_text(a, "name") for a in item.findall("inventorInfoArray/inventorInfo")) if t],
        "abstract": _text(item, "abstractInfoArray/abstractInfo/astrtCont"),
        "claims": [t for t in (_text(c, "claim") for c in item.findall("claimInfoArray/claimInfo")) if t],
        "_check": {"application": _digits(_text(b, "applicationNumber"))},
    }


def fetch_from_kipris_api(application_digits: str, service_key: str) -> Tuple[Optional[Dict[str, Any]], str]:
    try:
        resp = _http_get(
            KIPRIS_API_BASE,
            params={"applicationNumber": application_digits, "ServiceKey": service_key},
            timeout=settings.request_timeout_seconds,
        )
    except httpx.HTTPError as e:
        return None, f"KIPRIS 접속 실패 ({type(e).__name__})"
    if resp.status_code != 200:
        return None, f"KIPRIS 응답 오류 (HTTP {resp.status_code})"
    try:
        data = parse_kipris_xml(resp.content)
    except ET.ParseError:
        return None, "KIPRIS 응답을 XML로 해석하지 못했습니다."
    except KiprisKeyError as e:
        return None, f"KIPRIS 인증키·호출 한도 오류: {mask_key(str(e), service_key)} ({key_error_help()})"
    except LookupError as e:
        return None, f"KIPRIS: {mask_key(str(e), service_key)} (인증키·출원번호를 확인하십시오)"

    if data["_check"]["application"] != application_digits:
        return None, f"KIPRIS가 다른 출원번호({data['_check']['application'] or '없음'})를 반환해 결과를 버렸습니다."
    data["source"] = "KIPRIS Plus 공식 Open API"
    data["key_used"] = key_used_label()
    return data, "KIPRIS에서 출원번호 일치 확인"


def find_application_number(num: KrPatentNumber, service_key: str) -> Tuple[str, str]:
    """등록·공개번호로 KIPRIS에서 출원번호를 찾습니다. 반환: (출원번호 13자리 또는 "", 설명). 호출 한도를 1건 씁니다.

    포팅 원본: patent-video-skill/toolkit/scripts/kipris.py (find). 번호가 정확히 같은 항목만 받습니다.
    """
    field = "registerNumber" if num.kind == "registration" else "openNumber"
    try:
        resp = _http_get(
            KIPRIS_API_BASE.rsplit("/", 1)[0] + "/getAdvancedSearch",
            params={field: num.digits + ("0000" if num.kind == "registration" else ""), "ServiceKey": service_key},
            timeout=settings.request_timeout_seconds,
        )
        if resp.status_code != 200:
            return "", f"{num.label}로 출원번호 찾기 실패 (HTTP {resp.status_code})"
        root = ET.fromstring(resp.content)
        kipris_api_check(root)
    except httpx.HTTPError as e:
        return "", f"{num.label}로 출원번호 찾기 실패 (접속 오류 {type(e).__name__})"
    except ET.ParseError:
        return "", f"{num.label} 검색 응답을 XML로 해석하지 못했습니다."
    except KiprisKeyError as e:
        return "", f"KIPRIS 인증키·호출 한도 오류: {mask_key(str(e), service_key)} ({key_error_help()})"
    except LookupError as e:
        return "", f"KIPRIS: {mask_key(str(e), service_key)}"
    for item in root.iter("item"):
        app = _digits(_text(item, "applicationNumber"))
        if len(app) == 13 and _digits(_text(item, field)).startswith(num.digits):
            return app, f"{num.label}로 출원번호 {_format_app(app)} 확인"
    return "", f"KIPRIS에 {num.label} {num.display}와 일치하는 특허가 없습니다."


# ---------------------------------------------------------------- 통합 조회
def history_facts(events: List[Dict[str, str]]) -> Dict[str, Any]:
    """Google Patents 이력에서 같은 출원의 등록·공개번호, 등록 이력일, 권리 이전 기록을 뽑습니다 (비공식 자료)."""
    facts: Dict[str, Any] = {}
    transfers = []
    for ev in events:
        title, day = ev.get("title", ""), ev.get("date", "")
        if m := re.fullmatch(r"Publication of KR10(\d{7})B\d", title):
            facts["register_number"] = f"10-{m.group(1)}"
        elif m := re.fullmatch(r"Publication of KR(?:10)?((?:19|20)\d{2})(\d{7})A", title):
            facts["publication_number"] = f"10-{m.group(1)}-{m.group(2)}"
        elif title == "Application granted":
            facts["granted_event_date"] = day
        elif m := re.match(r"Assigned to\s+(.+)", title):
            transfers.append({"date": day, "to": m.group(1).strip()})
    if transfers:
        facts["transfers"] = sorted(transfers, key=lambda t: t["date"])
    if facts:
        facts["note"] = "Google Patents 이력에서 읽은 값입니다. 등록 이력일은 등록공고일일 수 있고 권리 이전은 지분 일부일 수 있으니 등록원부로 확인하십시오."
    return facts


def fetch_patent_smart(
    patent_identifier: Annotated[str, Field(min_length=5, max_length=40)],
    number_type: NumberType = "auto",
    refresh: bool = False,
) -> Dict[str, Any]:
    """출원·등록·공개번호로 특허 서지·초록·청구항을 조회하고, 받은 문서가 요청한 번호와 일치하는지 검증합니다.

    Args:
        patent_identifier: 특허번호 (예: "10-1070281", "10-2010-0062402", "KR101070281B1",
            해외: "US10000000B2", "US 2020/0123456", "EP1000000B1", "WO 2020/123456")
        number_type: 번호 종류 ("auto", "application"(출원), "registration"(등록), "publication"(공개)).
            auto는 7·9자리를 등록번호, 13자리를 출원번호로 봅니다. 13자리 공개번호는 "공개번호 10-2011-0091428"처럼 적거나 "publication"으로 지정하십시오.
        refresh: True면 캐시를 무시하고 다시 조회

    출원번호 조회에는 KIPRIS Plus 인증키(환경변수 KIPRIS_API_KEY)가 필요합니다.
    확인하지 못하면 found=False와 시도 내역을 반환하며, 다른 특허를 대신 돌려주지 않습니다.
    """
    from patent_law_mcp.tools.foreign_patents import fetch_foreign_patent, is_foreign_identifier

    if is_foreign_identifier(patent_identifier):
        foreign_key = re.sub(r"[\s,./\-]", "", patent_identifier.upper())
        if not refresh and (hit := cache.get("patent", f"foreign:{foreign_key}")):
            return hit
        result = fetch_foreign_patent(patent_identifier)
        if result["found"]:
            cache.put("patent", f"foreign:{foreign_key}", result)
        return result

    num = parse_kr_patent_number(patent_identifier, number_type)
    key = settings.kipris_api_key
    cache_key = f"{num.kind}:{num.digits}:{'kipris' if key else 'web'}"
    if not refresh and (hit := cache.get("patent", cache_key)):
        # 다른 사용자가 조회해 둔 결과다: 요청 표기는 이번 요청 것으로, 그때 쓴 키 표시는 빼고 캐시임을 밝힌다
        hit = {**hit, "requested": {"identifier": patent_identifier, "interpreted_as": num.label, "number": num.display}, "cached": True}
        hit.pop("key_used", None)
        return hit
    attempts: List[Dict[str, str]] = []
    data: Optional[Dict[str, Any]] = None

    if num.kind == "application":
        if key:
            data, msg = fetch_from_kipris_api(num.digits, key)
            attempts.append({"source": "KIPRIS Plus", "result": msg})
        else:
            attempts.append({"source": "KIPRIS Plus", "result": "인증키(KIPRIS_API_KEY)가 설정되지 않아 조회하지 않음"})
            attempts.append({"source": "Google Patents", "result": "출원번호로는 조회할 수 없음"})
    else:
        data, msg = fetch_from_google_patents(num)
        attempts.append({"source": "Google Patents", "result": msg})
        app_digits = data["_check"]["application"] if data else ""
        found_by = "Google Patents"
        if key and not app_digits:  # Google 접속이 막혀도(429·503) 공식 경로로 이어 간다
            app_digits, fmsg = find_application_number(num, key)
            attempts.append({"source": "KIPRIS Plus", "result": fmsg})
            found_by = "KIPRIS 번호 검색"
        if key and app_digits:
            official, kmsg = fetch_from_kipris_api(app_digits, key)
            attempts.append({"source": "KIPRIS Plus", "result": kmsg})
            if official:
                official["source"] = f"KIPRIS Plus 공식 Open API (출원번호는 {found_by}에서 확인)"
                data = official

    requested = {"identifier": patent_identifier, "interpreted_as": num.label, "number": num.display}
    if not data:
        next_steps = []
        if num.kind == "application":
            next_steps.append("등록번호(10-XXXXXXX)나 공개번호로 다시 조회하십시오 (kipris.or.kr에서 출원번호로 검색하면 확인 가능).")
            if not key:
                next_steps.append("출원번호 조회에는 KIPRIS Plus 인증키가 필요합니다: 원격 커넥터는 요청 헤더 x-api-key, 로컬 실행은 환경변수 KIPRIS_API_KEY.")
            next_steps.append("입력한 13자리 번호가 공개번호라면 number_type='publication'으로 지정하십시오.")
        next_steps.append("KIPRIS 또는 공보 텍스트를 복사해 parse_raw_patent_text에 붙여넣을 수 있습니다.")
        return {
            "found": False,
            "requested": requested,
            "error": f"{num.label} {num.display}의 특허 정보를 확인하지 못했습니다.",
            "attempts": attempts,
            "next_steps": next_steps,
        }

    data.pop("_check", None)
    data.pop("_meta_numbers", None)
    applicants = data.get("applicants") or []
    history = history_facts(data.get("events") or [])
    result = {
        "found": True,
        "requested": requested,
        **data,
        **({"history": history} if history else {}),
        "applicant": ", ".join(applicants) if applicants else "미확인",
        "ipc_code": (data.get("ipc_codes") or [""])[0],
        "attempts": attempts,
    }
    # 키가 있는데 KIPRIS 확인에 실패한 결과(웹 자료 + 그 사용자의 키 오류 안내)는 공용 캐시에 남기지 않는다
    if not key or str(result.get("source", "")).startswith("KIPRIS"):
        cache.put("patent", cache_key, result)
    return result
