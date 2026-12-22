"""법령·고시·기관 규정 정책 테이블 매니저 (기관 유형별 프로파일)

프로파일
- national: 국유특허 (국가공무원 등 직무발명 규정·지식재산처 고시) — kipo_notice_rules.yaml
- public_research: 대학 산학협력단·정부출연연구기관 (기술이전법·발명진흥법·기관 규정) — public_research.yaml
- private_company: 민간 기업 (발명진흥법 직무발명 보상·사내 규정) — private_company.yaml

기본 프로파일은 환경변수 PATENT_LAW_MCP_PROFILE(기본 national)로, 파일 자체는 PATENT_LAW_MCP_POLICY_FILE로 바꿀 수 있습니다.
도구마다 profile 인자로 호출 단위 선택도 됩니다. 파일이 바뀌면 다음 조회 때 자동으로 다시 읽고,
필수 키가 없거나 형식이 틀리면 PolicyError를 냅니다 (코드 안에 별도 기본값 없음).
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import yaml

POLICY_DIR = Path(__file__).parent
LEGAL_BASELINE_FILE = POLICY_DIR / "legal_baseline.json"
DEFAULT_POLICY_FILE = POLICY_DIR / "kipo_notice_rules.yaml"
PROFILE_FILES = {
    "national": DEFAULT_POLICY_FILE,
    "public_research": POLICY_DIR / "public_research.yaml",
    "private_company": POLICY_DIR / "private_company.yaml",
}
ProfileName = Literal["national", "public_research", "private_company"]
_NUM = (int, float)
_OPT_NUM = (int, float, type(None))

COMMON_SCHEMA: Dict[str, Dict[str, tuple]] = {
    "metadata": {"profile_type": (str,), "notice_name": (str,), "notice_id": (str,), "effective_date": (str,), "parent_regulation": (str,)},
    "articles": {"disposal_compensation": (str,), "exclusive_license_registration": (str,), "tax_free_limit": (str,)},
    "contract_practice": {
        "due_diligence_years": (int,),
        "sales_report_deadline_days": (int,),
        "exclusive_lump_sum_multiplier": _NUM,
        "exclusive_running_multiplier": _NUM,
        "reference_rates_by_scale": (dict,),
    },
    "disposal_compensation": {"payout_ratio": _OPT_NUM, "deduct_direct_expenses": (bool,), "deductible_items": (list,)},
    "income_tax": {"tax_free_limit_annual": (int,), "retired_withholding_rate": _NUM, "local_income_tax_ratio": _NUM},
}

NATIONAL_SCHEMA: Dict[str, Dict[str, tuple]] = {
    "articles": {
        k: (str,)
        for k in (
            "free_license", "joint_patentee_consent", "licensee_limit", "free_license_paid_conversion",
            "sme_renewal_rate", "exclusive_minimum_royalty", "exclusive_renewal", "exclusive_competitive_bidding",
            "non_exclusive_private_contract", "free_disposal_grounds", "exclusive_renewal_private_contract",
            "registration_compensation", "royalty_estimation", "contract_term", "bid_notice",
            "private_contract_application", "contract_items", "disposal_result_notice", "ledger",
            "trustee_contract_approval", "quarterly_report", "trustee_change_notice", "trustee_scope",
            "trustee_no_extra_payment", "trustee_settlement", "contribution_compensation", "opinion_hearing",
            "sale_price_basis", "free_use_by_state_agency", "exclusive_bidder_plan", "invention_report_documents",
            "succession_considerations", "registration_request", "applicant_name_annotation",
            "compensation_reduction", "trial_procedure", "litigation_procedure",
        )
    },
    "unutilized_free_license": {
        "unutilized_years_threshold": (int,),
        "max_free_license_years": (int,),
        "sme_renewal_base_rate": _NUM,
        "joint_patentee_written_consent_required": (bool,),
    },
    "exclusive_licensing": {
        "minimum_royalty_amount": (int,),
        "payment_deadline_days": (int,),
        "competitive_bidding_required": (bool,),
        "private_contract_exceptions": (list,),
    },
    "exclusive_renewal": {"application_deadline_days_before_expiry": (int,), "grounds": (dict,)},
    "registration_compensation": {"patent": (int,), "utility_model": (int,), "design": (int,)},
    "royalty_estimation": {"base_rate": _NUM, "base_rate_min": _NUM, "base_rate_max": _NUM},
    "disposal_procedure": {
        "max_contract_years": (int,),
        "preparation_extension_min_years": (int,),
        "near_expiry_years": (int,),
        "bid_notice_days": (int,),
        "bid_notice_place": (str,),
        "private_contract_documents": (list,),
        "contract_required_items": (list,),
        "identity_checks": (list,),
        "result_notice_items": (list,),
        "free_disposal_grounds": (list,),
    },
    "compensation_reduction": {
        "unauthorized_filing_after_report": (dict,),
        "unreported_own_filing": (dict,),
        "confidentiality_breach": (dict,),
    },
    "trustee_obligations": {
        "quarterly_report_day": (int,),
        "change_notice_days": (int,),
        "contribution_compensation_max_ratio": _NUM,
    },
}

INSTITUTION_SCHEMA: Dict[str, Dict[str, tuple]] = {
    "articles": {"invention_report": (str,), "succession_notice": (str,)},
    "invention_procedure": {"succession_notice_months": (int,)},
}
REQUIRED_SCALES = ("farmer", "sme", "middle", "large")


class PolicyError(RuntimeError):
    """정책 YAML이 없거나 필수 항목이 빠졌을 때"""


def _check(policy: dict, schema: Dict[str, Dict[str, tuple]], errors: List[str]) -> None:
    for section, keys in schema.items():
        body = policy.get(section)
        if not isinstance(body, dict):
            errors.append(f"'{section}' 섹션이 없습니다.")
            continue
        for key, types in keys.items():
            if key not in body:
                errors.append(f"'{section}.{key}' 항목이 없습니다.")
                continue
            value = body[key]
            # bool은 int의 하위 타입이므로 숫자 자리에 true/false가 들어오는 것을 막는다
            if not isinstance(value, types) or (bool not in types and isinstance(value, bool)):
                errors.append(f"'{section}.{key}' 값의 형식이 틀립니다 (현재: {value!r}).")


def validate_policy(policy: Any) -> List[str]:
    """누락·형식 오류 목록을 반환합니다 (빈 목록이면 정상)."""
    if not isinstance(policy, dict):
        return ["최상위가 매핑(dict)이 아닙니다."]
    errors: List[str] = []
    _check(policy, COMMON_SCHEMA, errors)
    metadata = policy.get("metadata")
    profile = metadata.get("profile_type") if isinstance(metadata, dict) else None
    if profile == "national":
        _check(policy, NATIONAL_SCHEMA, errors)
    elif profile in ("public_research", "private_company"):
        _check(policy, INSTITUTION_SCHEMA, errors)
    else:
        errors.append(f"metadata.profile_type은 national·public_research·private_company 중 하나여야 합니다 (현재: {profile!r}).")
    contract = policy.get("contract_practice")
    rates = contract.get("reference_rates_by_scale") if isinstance(contract, dict) else {}
    for scale in REQUIRED_SCALES:
        entry = rates.get(scale) if isinstance(rates, dict) else None
        if not isinstance(entry, dict) or not {"lump_sum", "running_rate", "description"} <= set(entry):
            errors.append(f"'contract_practice.reference_rates_by_scale.{scale}'에 lump_sum·running_rate·description이 필요합니다.")
    return errors


class PolicyManager:
    def __init__(self, file_path: Optional[Path] = None):
        self._explicit_path = Path(file_path) if file_path else None
        self._policy: Optional[Dict[str, Any]] = None
        self._loaded_key: Optional[tuple] = None

    @property
    def path(self) -> Path:
        if self._explicit_path:
            return self._explicit_path
        env_file = os.environ.get("PATENT_LAW_MCP_POLICY_FILE")
        if env_file:
            return Path(env_file)
        profile = os.environ.get("PATENT_LAW_MCP_PROFILE", "national")
        if profile not in PROFILE_FILES:
            raise PolicyError(f"PATENT_LAW_MCP_PROFILE은 {', '.join(PROFILE_FILES)} 중 하나여야 합니다 (현재: {profile!r}).")
        return PROFILE_FILES[profile]

    def load(self) -> Dict[str, Any]:
        path = self.path
        if not path.exists():
            raise PolicyError(f"정책 파일이 없습니다: {path}")
        with open(path, "r", encoding="utf-8") as f:
            policy = yaml.safe_load(f)
        errors = validate_policy(policy)
        if errors:
            raise PolicyError(f"정책 파일 오류 ({path}):\n- " + "\n- ".join(errors))
        self._policy = policy
        self._loaded_key = (str(path), path.stat().st_mtime_ns)
        return policy

    @property
    def policy(self) -> Dict[str, Any]:
        path = self.path
        key = (str(path), path.stat().st_mtime_ns) if path.exists() else None
        if self._policy is None or key != self._loaded_key:
            self.load()
        return self._policy  # type: ignore[return-value]

    def section(self, name: str) -> Dict[str, Any]:
        return self.policy[name]

    @property
    def profile(self) -> str:
        return self.metadata["profile_type"]

    @property
    def is_national(self) -> bool:
        return self.profile == "national"

    @property
    def metadata(self) -> Dict[str, Any]:
        return self.section("metadata")

    @property
    def articles(self) -> Dict[str, str]:
        return self.section("articles")

    @property
    def verification_notes(self) -> List[str]:
        return list(self.policy.get("verification_notes") or [])

    @property
    def audit_trail_basis(self) -> str:
        meta = self.metadata
        return f"{meta['notice_id']} ({meta['effective_date']} 시행 기준)"

    def audit_block(self, *topics: str) -> Dict[str, Any]:
        """도구 출력에 붙이는 근거·검증 상태 메타데이터.

        topics를 주면 그 단어가 들어간 미확인 쟁점만 담습니다 (관련 없는 쟁점이 답변에 섞이지 않도록).
        정책 파일은 전체 경로 대신 파일 이름만 표시합니다.
        """
        notes = self.verification_notes
        if topics:
            notes = [n for n in notes if any(t in n for t in topics)]
        verified = _baseline_verified_on()
        return {
            "profile": self.profile,
            "notice": self.audit_trail_basis,
            "parent_regulation": self.metadata["parent_regulation"],
            "policy_file": self.path.name,
            "source_text_verified_on": verified,
            "verification_status": "기준선 대조일 있음" if verified else "기준선 대조일 미확인",
            "latest_check": "이 계산에서는 개정 여부를 실시간 조회하지 않았습니다.",
            "unverified_items": notes,
        }

    def require_national(self, feature: str) -> None:
        if not self.is_national:
            raise ValueError(f"{feature}은(는) 국유특허(national) 프로파일 전용 기능입니다 (현재 프로파일: {self.profile}).")


def _baseline_verified_on() -> Optional[str]:
    """국가법령정보 원문 기준선 대조일 (scripts/check_law_sources.py --update가 기록)."""
    try:
        return json.loads(LEGAL_BASELINE_FILE.read_text(encoding="utf-8")).get("verified_on")
    except (OSError, ValueError):
        return None


policy_manager = PolicyManager()
_profile_managers: Dict[str, PolicyManager] = {}


def policy_for(profile: Optional[str] = None) -> PolicyManager:
    """profile이 없으면 기본 매니저(환경변수 기준), 있으면 해당 프로파일 파일의 매니저를 돌려줍니다."""
    if profile is None:
        return policy_manager
    if profile not in PROFILE_FILES:
        raise ValueError(f"profile은 {', '.join(PROFILE_FILES)} 중 하나여야 합니다 (입력: {profile!r}).")
    # 운영자가 PATENT_LAW_MCP_POLICY_FILE로 바꾼 기준표가 같은 프로파일이면 그 파일을 쓴다 (기본 파일로 되돌아가지 않음)
    if os.environ.get("PATENT_LAW_MCP_POLICY_FILE"):
        try:
            if policy_manager.profile == profile:
                return policy_manager
        except Exception:  # noqa: BLE001 — 덮어쓴 파일을 읽지 못하면 프로파일 기본 파일을 쓴다
            pass
    if profile not in _profile_managers:
        _profile_managers[profile] = PolicyManager(PROFILE_FILES[profile])
    return _profile_managers[profile]


def get_policy_table(profile: Optional[ProfileName] = None) -> Dict[str, Any]:
    """적용 중인 기준값 표(정책 YAML)와 근거 조항, 원문 확인이 필요한 항목을 보여 줍니다.

    Args:
        profile: "national"(국유특허), "public_research"(대학·출연연), "private_company"(민간 기업). 비우면 기본 프로파일
    """
    pm = policy_for(profile)
    return {
        "policy_file": pm.path.name,
        "available_profiles": list(PROFILE_FILES),
        "how_to_update": "이 파일의 값을 고치면 다음 도구 호출부터 반영됩니다 (서버 재시작 불필요).",
        "source_text_verified_on": _baseline_verified_on(),
        **pm.policy,
    }

