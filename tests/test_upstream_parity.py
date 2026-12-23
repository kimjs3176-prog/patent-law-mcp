"""업스트림 테스트 케이스를 그대로 옮긴 패리티 테스트.

- patent-summary-wizard/src/test/summaryGrounding.test.ts
- patent-summary-wizard/src/test/trlConsistency.test.ts, trlStage.test.ts, trlReasonStage.test.ts
- patent-video-skill/toolkit/scripts/kipris.py api_check·holders_from_text·find (toolkit/tests/test_robust.py)
업스트림 테스트가 바뀌면 이 파일도 같이 고쳐 Python 포팅이 같은 결과를 내는지 확인합니다.
"""

import re
import xml.etree.ElementTree as ET

import pytest

from patent_law_mcp.tools.kipris_connector import KiprisKeyError, kipris_api_check, parse_kipris_xml
from patent_law_mcp.upstream.gazette_holders import holders_from_text
from patent_law_mcp.upstream.summary_grounding import GroundingSource as S
from patent_law_mcp.upstream.summary_grounding import source_figures, strip_unsupported_effect_figures as strip
from patent_law_mcp.upstream.trl_consistency import TrlBand, describe_trl_from_stage, detect_summary_maturity, reconcile_trl


def summary_of(body, section="발명요약 및 특징"):
    return f"## {section}\n{body}\n\n## 관련시장 동향\n국내 시장은 2023년 6,200억 원에서 연평균 6.8% 성장한다(AI 추정치).\n"


SOURCE = S(abstract="이 장치는 에너지를 절감하는 장치이다.", claims=["1. 에너지 절감용 장치로서 제어부를 포함하는 장치."])


# ---------------------------------------------------------------- summaryGrounding.test.ts
@pytest.mark.parametrize("text,expected", [
    ("비용을 30% 절감 효과를 기대할 수 있다.", "비용을 절감하는지 확인이 필요한 효과를 기대할 수 있다."),
    ("30% 높은 수율을 보인다.", "높은지 확인이 필요한 수율을 보인다."),
    ("수율이 2배 높아 후속 처리가 쉽다.", "수율이 높은지는 확인이 필요해 후속 처리가 쉽다."),
    ("비용을 3시간 절감 효과를 기대할 수 있다.", "비용을 절감하는지 확인이 필요한 효과를 기대할 수 있다."),
    ("손실률이 30% 낮은 제품을 선별한다.", "손실률이 낮은지 확인이 필요한 제품을 선별한다."),
])
def test_rejected_figure_modifiers_stay_grammatical(text, expected):
    r = strip(summary_of(text), SOURCE)
    assert r == summary_of(expected)
    assert strip(r, SOURCE) == r


def test_supported_modifiers_lose_only_the_magnitude():
    assert strip(summary_of("에너지를 30% 절감 효과를 기대할 수 있다."), SOURCE) == summary_of("에너지를 절감 효과를 기대할 수 있다.")
    assert strip(summary_of("30% 높은 수율을 보인다."), S(abstract="높은 수율을 보인다.")) == summary_of("높은 수율을 보인다.")


def test_removes_invented_savings_but_keeps_supported_qualitative_effect():
    r = strip(summary_of("에너지를 30% 절감한다."), SOURCE)
    assert "30%" not in r and "유의미" not in r and "에너지를 절감한다." in r


def test_keeps_non_numeric_clauses():
    r = strip(summary_of("식품 공장에서 발효기를 사용해 에너지를 30% 절감하며, 온도 제어부로 발효 조건을 관리한다.", "농산업활용 가능성"), SOURCE)
    assert "식품 공장에서 발효기를 사용해 에너지를 절감하며, 온도 제어부로 발효 조건을 관리한다." in r
    r = strip(summary_of("비용을 30% 절감하며, 온도 제어부로 발효 조건을 관리한다."), SOURCE)
    assert "비용을 절감하는지는 확인이 필요하며, 온도 제어부로 발효 조건을 관리한다." in r


def test_worsening_source_metric_is_not_evidence():
    r = strip(summary_of("에너지를 30% 절감한다."), S(abstract="에너지 소비가 증가한다."))
    assert "절감하는지는 확인이 필요하다" in r


def test_keeps_bold_paragraphs_and_labels_and_is_idempotent():
    text = summary_of("**청구항 명시 용도: 발효**. **에너지를 30% 절감하며**, 온도 제어부로 발효 조건을 관리한다.\n\n"
                      "수율이 2배 향상되며, 발효물을 분리한다.", "농산업활용 가능성")
    r = strip(text, SOURCE)
    assert "**청구항 명시 용도: 발효**." in r and "**에너지를 절감하며**" in r
    assert "\n\n수율이 향상하는지는 확인이 필요하며, 발효물을 분리한다." in r
    assert strip(r, SOURCE) == r


def test_ingredient_concentration_is_not_evidence():
    assert "30%" not in strip(summary_of("비용을 30% 절감한다."), S(claims=["설탕 30%를 포함하는 조성물."]))


def test_preserves_original_metric_and_decimal():
    text = summary_of("에너지 소비량이 2.5% 감소한다.")
    assert strip(text, S(abstract="에너지 소비량이 2.5% 감소한다.")) == text


def test_preserves_original_composition_and_range():
    text = summary_of("팥 99%와 설탕 1%로 구성한다. 회복률 73~100% 향상 개체를 선발한다.")
    assert strip(text, S(claims=["팥 99%와 설탕 1% 조성. 회복률 73 내지 100% 향상 개체."])) == text


def test_checks_technology_field_but_preserves_market():
    r = strip(summary_of("비용을 30% 절감한다.", "기술분야"), SOURCE)
    assert "30%" not in r and "6,200억 원" in r and "6.8%" in r


def test_removes_unsupported_duration_and_multiplier():
    r = strip(summary_of("처리 시간이 3시간 단축된다. 수율이 2배 향상된다."), SOURCE)
    assert "3시간" not in r and "2배" not in r


def test_does_not_invent_high_reliability():
    r = strip(summary_of("99% 이상의 신뢰도로 판정한다."), SOURCE)
    assert "99%" not in r and "높은 신뢰도" not in r


def test_claim_numbers_are_not_evidence():
    assert len(source_figures(S(claims=["30. 에너지 절감용 장치."])).percent) == 0


def test_removes_figures_after_verb():
    assert "30%" not in strip(summary_of("에너지 절감률은 30%이다."), SOURCE)


# ---------------------------------------------------------------- application evidence
CLAIMS = "식품 발효용 조성물로서 유산균을 포함하는 조성물이다."
DESCRIPTION = "상기 조성물은 가축 사료 제조에 사용할 수 있다."


# ---------------------------------------------------------------- trlConsistency / trlStage / trlReasonStage
def sec(body):
    return f"## 기술분야\n농업용 미생물 제제 기술이다.\n\n## 상용화전망\n{body}\n"


MARKER = "## 상용화전망\n본 발명은 유효 마커 발굴 및 실험실 검증을 완료하고 표준화 프로토콜을 정립하였다. 단기적으로는 기술이전을 추진한다.\n"


# ---------------------------------------------------------------- trlConsistency / trlStage / trlReasonStage
def sec(body):
    return f"## 기술분야\n농업용 미생물 제제 기술이다.\n\n## 상용화전망\n{body}\n"


def test_lab_statement_lowers_trl():
    r = reconcile_trl(8, "## 상용화전망 본 기술은 현재 실험실 수준의 검증 단계로, 양산 공정은 미확보다.")
    assert r["trl"] == 4 and r["changed"] is True


def test_lab_with_inserted_word():
    s = ("## 상용화 전망\n본 발명의 기술완성도는 특정 침지 온도 및 시간 조건에서 성분 증가를 확인한 실험실 개발 단계이며 "
         "대용량 가공 시 열전달 불균일 문제를 해결하는 스케일업 실증이 요구된다. 단기적으로는 기술이전이 유력하다.")
    r = reconcile_trl(8, s)
    assert r["trl"] == 4 and r["band"].label == "실험실"


def test_mass_production_raises_trl():
    assert reconcile_trl(4, "## 상용화전망 기존 설비로 즉시 구현 가능한 양산 준비 단계다.")["trl"] == 7


def test_beyond_lab_is_pilot():
    assert reconcile_trl(8, "## 상용화전망 실험실 수준을 넘어 파일럿 단계에서 검증되었다.")["trl"] == 6


def test_in_range_unchanged():
    assert reconcile_trl(5, "## 상용화전망 시작품 단계로 현장 검증이 필요하다.")["changed"] is False


def test_order_independent():
    a = sec("본 기술은 실험실 검증과 파일럿 실증을 거쳐 양산 준비 단계에 있다.")
    b = sec("본 기술은 현재 양산 준비 단계에 있으며, 실험실 검증과 파일럿 실증을 거쳤다.")
    assert detect_summary_maturity(a).label == detect_summary_maturity(b).label == "양산준비"
    assert reconcile_trl(4, a)["trl"] == reconcile_trl(4, b)["trl"] == 7


def test_future_stages_not_counted():
    s = sec("현재 실험실 수준의 검증을 완료했으며, 2027년 파일럿 실증을 목표로 하고 양산 준비는 2029년 예정이다.")
    assert detect_summary_maturity(s).label == "실험실"
    assert reconcile_trl(7, s)["trl"] == 4


def test_transition_vs_current():
    assert detect_summary_maturity(sec("파일럿 실증 이후 양산 준비 단계로 전환할 계획이다.")).label == "파일럿·실증"
    assert detect_summary_maturity(sec("시작품 단계로 현장 검증이 필요하다.")).label == "파일럿·실증"


def test_future_path_and_competitors_excluded():
    assert detect_summary_maturity(sec("단기(1~2년) 내 파일럿 실증을 거쳐 중기(3~5년)에는 양산 체계를 구축할 계획이다.")) is None
    assert detect_summary_maturity(sec("현재 실험실 단계이며, 경쟁 기술은 이미 상용 단계에 있다.")).label == "실험실"


def test_no_section_no_judgement():
    no_section = "## 기술분야\n본 기술은 양산 준비 단계에 있다.\n\n## 발명요약 및 특징\n실험실 수준의 결과다.\n"
    assert detect_summary_maturity(no_section) is None
    assert reconcile_trl(3, no_section) == {"trl": 3, "changed": False, "band": None}


MARKER = "## 상용화전망\n본 발명은 유효 마커 발굴 및 실험실 검증을 완료하고 표준화 프로토콜을 정립하였다. 단기적으로는 기술이전을 추진한다.\n"


def test_reason_states_summary_stage():
    r = reconcile_trl(6, MARKER)
    assert r["trl"] == 4 and r["changed"] is True
    reason = describe_trl_from_stage(r["trl"], r["band"])
    assert reason == ("요약서 상용화전망이 기술완성도를 '실험실' 단계로 서술하고 있어 TRL 4로 판단되며, "
                      "모사 환경의 통합 실시예가 보강되면 5단계로 진입 가능하다.")
    assert "수치 데이터" not in reason


def test_reason_josa_and_single_trl_number():
    band = TrlBand(5, 6, "파일럿·실증")
    assert "TRL 6으로 판단되며, 실환경 운영 데이터가" in describe_trl_from_stage(6, band)
    assert "TRL 5로 판단되며, 파일럿·시작품 단계의" in describe_trl_from_stage(5, band)
    assert "TRL 3으로 판단되며" in describe_trl_from_stage(3, TrlBand(3, 4, "실험실"))
    for t in range(1, 10):
        assert [int(n) for n in re.findall(r"TRL\s*(\d)", describe_trl_from_stage(t, band))] == [t]


# ---------------------------------------------------------------- patent-video-skill
def test_gazette_holders_drop_address_lines():
    text = "(73) 특허권자\n대한민국(관리부서:농촌진흥청장)\n전라북도 전주시 덕진구 농생명로 300\n(72) 발명자\n홍길동"
    assert holders_from_text(text) == (["대한민국(관리부서:농촌진흥청장)"], "73")
    assert holders_from_text("(71) 출원인\n주식회사 가나다 서울특별시 강남구 테헤란로 1\n(72) 발명자") == (["주식회사 가나다"], "71")




def test_gazette_holders_keep_corp_prefix_and_one_word_names():
    txt = "(73) 특허권자\n(주)한국바이오\n서울특별시 강남구 테헤란로 1\n경기도\n대구광역시\n(72) 발명자\n홍길동"
    assert holders_from_text(txt) == (["(주)한국바이오", "경기도", "대구광역시"], "73")
    assert holders_from_text("(73) 특허권자\n(주)한국바이오 서울특별시 강남구 테헤란로 1\n(72) 발명자")[0] == ["(주)한국바이오"]


@pytest.mark.parametrize("text,names", [
    # 업스트림 test_robust.py test_holders_without_address_parts
    ("(71) 출원인\n대한민국(관리부서:농촌진흥청)\n경기 수원시 권선구 서둔동 250번지\n주식회사 지원하이텍\n서울특별시 구로구 구로동 170-5 우림이비지센터\n3층 310\n(72)",
     ["대한민국(관리부서:농촌진흥청)", "주식회사 지원하이텍"]),
    ("(73) 특허권자\n대한민국(관리부서:농촌진흥청)\n경기 수원시 권선구 서둔동 250번지\n홍길동\n경기 수원시 권선구 구운동 엘지아파\n트 111동 803호\n(72)",
     ["대한민국(관리부서:농촌진흥청)", "홍길동"]),
    ("(73) 특허권자\n홍길동\n대전시 유성구 계룡로 55 102동 1804호(봉명동,유\n성자이)\n대한민국(농촌진흥청장)\n전라북도 전주시 덕진구 농생명로 300 (중동)\n(72)",
     ["홍길동", "대한민국(농촌진흥청장)"]),
    ("(73) 특허권자\n가나다 주식회사\n경기도 안양시 동안구 엘에스로116번길 118, 401\n호 402호 403호 407호(호계동,\n안양2차센터)\n홍길동\n"
     "부산광역시 사하구 낙조2길 100, 101동 1406\n호 (다대동, 아파트)\n제주대학교 산학협력단\n제주특별자치도 제주시 제주대학로 102 (\n아라일동, 제주대학교)\n(72)",
     ["가나다 주식회사", "홍길동", "제주대학교 산학협력단"]),
    ("(73) 특허권자\n대한민국 김연구\n(72)", ["대한민국", "김연구"]),
    ("(73) 특허권자\n대한민국 박발명\n(72)", ["대한민국", "박발명"]),
    ("(73) 특허권자\n홍길동\n대한민국 경기도 수원시 권선구 1\n(72)", ["홍길동", "대한민국"]),
    ("(73) 특허권자\n대한민국 농촌진흥청장\n(72)", ["대한민국 농촌진흥청장"]),
])
def test_gazette_holders_wrapped_addresses(text, names):
    assert holders_from_text(text)[0] == names


def test_gazette_with_many_holders_is_read_to_the_end():
    body = "".join(f"가나다{c} 주식회사\n경기도 안양시 동안구 엘에스로116번길 118, 401호 (호계동, 안양센터)\n" for c in "라마바사아자차카타파")
    assert len(holders_from_text(f"(73) 특허권자\n{body}(72) 발명자\n홍길동")[0]) == 10


def test_gazette_holders_foreign_address_institute_and_digit_names():
    txt = ("(73) 특허권자\n3M 이노베이티브 프로퍼티즈 컴파니\n미국 캘리포니아 94043 마운틴뷰\n충청남도 농업기술원\n"
           "충청남도 예산군 신암면 추사로 167\n12345\n(72) 발명자\n홍길동")
    assert holders_from_text(txt) == (["3M 이노베이티브 프로퍼티즈 컴파니", "충청남도 농업기술원"], "73")


# ---------------------------------------------------------------- patent-video-skill toolkit/scripts/kipris.py api_check
def _hdr(ok, code="", msg=""):
    return ET.fromstring(f"<response><header><successYN>{ok}</successYN><resultCode>{code}</resultCode>"
                         f"<resultMsg>{msg}</resultMsg></header><body><items/></body></response>")


def test_kipris_api_check_passes_success_without_item():
    kipris_api_check(_hdr("Y", "00", "NORMAL SERVICE"))  # item이 없는 정상 응답은 오류가 아님
    with pytest.raises(LookupError) as e:
        parse_kipris_xml(ET.tostring(_hdr("Y", "00", "NORMAL SERVICE")))
    assert not isinstance(e.value, KiprisKeyError)


@pytest.mark.parametrize("code,msg", [("30", "등록되지 않은 서비스키"), ("22", "LIMITED NUMBER OF SERVICE REQUESTS EXCEEDS"),
                                      ("10", "SERVICE KEY IS NOT REGISTERED ERROR."), ("99", "일일 트래픽 한도 초과")])
def test_kipris_api_check_key_and_quota_errors(code, msg):
    with pytest.raises(KiprisKeyError, match=code):
        kipris_api_check(_hdr("n", code, msg))


def test_kipris_api_check_other_error_is_not_key_error():
    with pytest.raises(LookupError) as e:
        kipris_api_check(_hdr("N", "11", "NO DATA"))
    assert not isinstance(e.value, KiprisKeyError) and str(e.value) == "11 NO DATA"


def test_kipris_api_check_data_go_kr_gateway_format():
    root = ET.fromstring("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
                         "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
                         "<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    with pytest.raises(KiprisKeyError, match="^30 SERVICE_KEY_IS_NOT_REGISTERED_ERROR$"):
        kipris_api_check(root)
