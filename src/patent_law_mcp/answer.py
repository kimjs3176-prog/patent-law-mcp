"""도구 결과의 첫머리에 결론과 전제를 붙이는 공통 형식.

- conclusion: 그대로 답변 첫 문장으로 쓸 수 있는 결론 (핵심 금액·기한·판정 포함)
- assumptions: 호출자가 주지 않아 도구가 가정한 사실 중 결과를 바꿀 수 있는 것. 없으면 넣지 않는다
"""

from datetime import date
from typing import Any, Dict, Iterable, Optional

_WEEKDAYS = "월화수목금토일"


def lead(result: Dict[str, Any], conclusion: str, assumptions: Iterable[Optional[str]] = ()) -> Dict[str, Any]:
    """conclusion·assumptions를 맨 앞에 둔 새 결과를 돌려줍니다 (나머지 키 순서·값은 그대로)."""
    assumed = [a for a in assumptions if a]
    return {"conclusion": conclusion, **({"assumptions": assumed} if assumed else {}), **result}


def day_text(d: date) -> str:
    """2027-01-18(월)"""
    return f"{d.isoformat()}({_WEEKDAYS[d.weekday()]})"


def days_left_text(d: date, today: date) -> str:
    left = (d - today).days
    return "오늘까지" if left == 0 else f"{left}일 남음" if left > 0 else f"{-left}일 지남"
