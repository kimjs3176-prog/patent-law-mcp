"""도구 인자로 받는 날짜 형식

KIPRIS와 공보는 '2010.12.07', '20101207', '2010년 12월 7일'로 적으므로, 조회 결과를 그대로 다른 도구에 넣어도
읽히게 한다. 두 자리 연도나 월·일 순서처럼 뜻이 갈리는 표기는 받지 않는다.
"""

import re
from datetime import date
from typing import Annotated, Any

from pydantic import BeforeValidator

_SEPARATED = re.compile(r"(\d{4})\s*(?:년|[.\-/])\s*(\d{1,2})\s*(?:월|[.\-/])\s*(\d{1,2})\s*(?:일|\.)?\s*(?:\([월화수목금토일]\))?")
_COMPACT = re.compile(r"(\d{4})(\d{2})(\d{2})")


def parse_date(value: Any) -> Any:
    """한국식 날짜 표기를 date로 바꿉니다. 해당하지 않는 값은 그대로 돌려줘 pydantic이 판단하게 합니다."""
    text = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    m = _SEPARATED.fullmatch(text) or _COMPACT.fullmatch(text)
    if not m:
        if isinstance(value, int):
            raise ValueError("날짜는 YYYY-MM-DD 형식으로 입력하십시오 (예: 2026-03-01).")
        return value
    try:
        return date(*map(int, m.groups()))
    except ValueError:
        raise ValueError(f"달력에 없는 날짜입니다: '{text}'") from None


KDate = Annotated[date, BeforeValidator(parse_date)]
