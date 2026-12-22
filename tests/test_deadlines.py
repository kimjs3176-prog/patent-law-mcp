from datetime import date

import pytest

from patent_law_mcp.tools.deadlines import (
    adjust_for_holidays,
    calculate_annuity_schedule,
    calculate_patent_deadline,
    calculate_patent_term,
    check_patent_rights_status,
    check_portfolio_annuities,
    period_end,
)
from conftest import fixture_text


@pytest.mark.parametrize(
    "base,months,expected",
    [
        (date(2024, 3, 15), 12, date(2025, 3, 15)),   # 기산일 3/16 → 다음 해 3/16의 전날
        (date(2024, 1, 30), 1, date(2024, 2, 29)),    # 기산일 1/31, 2월에 31일 없음 → 말일
        (date(2024, 12, 31), 2, date(2025, 2, 28)),   # 기산일 1/1(월 초) → 마지막 달 말일
        (date(2010, 6, 30), 240, date(2030, 6, 30)),  # 출원일 후 20년
    ],
)
def test_period_end_months(base, months, expected):
    assert period_end(base, months=months) == expected


def test_period_end_days():
    assert period_end(date(2025, 1, 1), days=30) == date(2025, 1, 31)
    with pytest.raises(ValueError):
        period_end(date(2025, 1, 1), months=1, days=1)


def test_holiday_shift_includes_saturday_lunar_and_labor_day():
    r = adjust_for_holidays(date(2025, 1, 25))  # 토 → 일 → 1/27 임시공휴일 → 설 연휴 1/28~30
    assert r["date"] == date(2025, 1, 31)
    assert [s["reason"] for s in r["skipped"]][:2] == ["토요일", "일요일"]
    assert adjust_for_holidays(date(2025, 5, 1))["date"] == date(2025, 5, 2)  # 노동절(특허법 제14조 제4호)


def test_priority_preset():
    r = calculate_patent_deadline(date(2024, 10, 3), preset="convention_priority")
    assert r["nominal_end"] == "2025-10-03"   # 개천절
    assert r["deadline"] == "2025-10-10"      # 10/3 개천절, 10/4~5 주말, 10/6~8 추석, 10/9 한글날
    assert r["article"] == "특허법 제54조"


def test_pct_and_custom_days():
    assert calculate_patent_deadline(date(2023, 1, 16), preset="pct_national_phase")["nominal_end"] == "2025-08-16"
    assert calculate_patent_deadline(date(2025, 3, 3), days=30)["nominal_end"] == "2025-04-02"
    with pytest.raises(ValueError):
        calculate_patent_deadline(date(2025, 3, 3))


def test_patent_term():
    r = calculate_patent_term(date(2010, 6, 30), as_of=date(2026, 11, 8))
    assert r["expiry_date"] == "2030-06-30" and not r["is_expired_by_term"]
    assert calculate_patent_term(date(2010, 6, 30), "utility_model", as_of=date(2026, 11, 8))["is_expired_by_term"]
    assert calculate_patent_term(date(2010, 6, 30), extension_days=100)["expiry_date"] == "2030-10-08"


def test_annuity_schedule_and_status():
    reg, app = date(2011, 9, 28), date(2010, 6, 30)
    r = calculate_annuity_schedule(reg, app, paid_through_year=3, as_of=date(2014, 9, 1))
    first = r["schedule"][0]
    assert [first[key] for key in (
        "year", "due_date", "due_date_if_holiday_shifted", "late_payment_until", "restoration_until",
    )] == [4, "2014-09-28", "2014-09-29", "2015-03-30", "2015-06-30"]
    assert first["restoration_regime"] == "legacy"
    assert first["late_payment_expiry_source"] == "projection"
    assert r["status"].startswith("정상")
    assert calculate_annuity_schedule(reg, app, 3, as_of=date(2014, 12, 1))["status"].startswith("추가납부기간")
    restoring = calculate_annuity_schedule(reg, app, 3, as_of=date(2015, 5, 1))
    assert restoring["status"].startswith("추가납부기간 경과") and "특허료의 2배" in restoring["status"]
    assert "원문 확인" not in restoring["status"]
    assert calculate_annuity_schedule(reg, app, 3, as_of=date(2016, 4, 1))["status"].startswith("연차료 미납")


def test_annuity_stops_at_term_expiry():
    r = calculate_annuity_schedule(date(2011, 9, 28), date(2010, 6, 30), paid_through_year=18, upcoming=10)
    assert [s["year"] for s in r["schedule"]] == [19]  # 20년차 기한(2030-09-28)은 만료일(2030-06-30) 뒤
    done = calculate_annuity_schedule(date(2011, 9, 28), date(2010, 6, 30), paid_through_year=19)
    assert done["schedule"] == [] and done["status"].startswith("더 낼 연차료 없음")


def test_rights_status_uses_verified_fetch(fake_http):
    fake_http.routes["KR101070281B1"] = (200, fixture_text("google_registration.html"))
    r = check_patent_rights_status("10-1070281", as_of=date(2026, 11, 8))
    assert r["term"]["expiry_date"] == "2028-11-28"
    assert "registration_date" in r["annuity"]["note"]
    r = check_patent_rights_status("10-1070281", registration_date=date(2011, 10, 6), paid_through_year=15, as_of=date(2026, 11, 8))
    assert r["annuity"]["schedule"][0]["year"] == 16


def test_conflicting_registration_dates_stop_calculation(monkeypatch):
    monkeypatch.setattr("patent_law_mcp.tools.kipris_connector.fetch_patent_smart", lambda *_, **__: {
        "found": True, "register_date": "20230101", "application_date": "20220101",
    })
    r = check_patent_rights_status("10-1070281", registration_date=date(2023, 1, 2), paid_through_year=3)
    assert r["decision"] == "판단보류" and "schedule" not in r["annuity"]
    assert all(day in r["warnings"][0] for day in ("2023-01-01", "2023-01-02"))


def test_expiry_takes_priority_over_historical_arrears():
    r = calculate_annuity_schedule(date(2023, 1, 10), date(2006, 7, 1), 3, as_of=date(2026, 12, 14))
    assert r["status"].startswith("존속기간 만료") and not r["schedule"]



@pytest.mark.parametrize(("period_end", "regime", "nominal_end", "expected_end"), [
    (date(2027, 3, 15), "legacy", "2027-06-15", "2027-06-15"),
    (date(2027, 3, 16), "amended", "2028-03-16", "2028-03-16"),
    (date(2026, 8, 14), "legacy", "2026-11-14", "2026-11-16"),
    (date(2027, 3, 19), "amended", "2028-03-19", "2028-03-20"),
])
def test_restoration_transition_and_weekends(period_end, regime, nominal_end, expected_end):
    result = calculate_annuity_schedule(
        date(2020, 8, 1), date(2019, 1, 1), paid_through_year=6,
        as_of=date.fromisoformat(expected_end), additional_payment_expiry=period_end,
        upcoming=1,
    )
    row = result["schedule"][0]
    assert row["late_payment_expiry_source"] == "confirmed_input"
    assert row["restoration_base_date"] == period_end.isoformat()
    assert row["restoration_regime"] == regime
    assert row["restoration_nominal_end"] == nominal_end
    assert row["restoration_until"] == expected_end
    assert bool(row["restoration_holiday_shifts"]) == (nominal_end != expected_end)
    if regime == "amended":
        assert "특허료의 2배" not in result["status"]
        assert "총리령" in result["status"] and "고의" in result["status"]
        assert "2배" not in str(result["restoration_rules"])
    else:
        assert "특허료의 2배" in result["status"]


def test_restoration_uses_later_supplementation_period_and_not_the_query_date():
    options = dict(additional_payment_expiry=date(2027, 3, 15), supplementation_expiry=date(2027, 3, 16))
    forecast = calculate_annuity_schedule(date(2023, 9, 15), date(2021, 1, 1), as_of=date(2027, 3, 15), **options)
    actual = calculate_annuity_schedule(date(2023, 9, 15), date(2021, 1, 1), as_of=date(2027, 3, 16), **options)
    assert forecast["schedule"][0] == actual["schedule"][0]
    assert actual["status"].startswith("보전기간 —")
    assert actual["schedule"][0]["restoration_regime"] == "amended"
    assert actual["schedule"][0]["restoration_until"] == "2028-03-16"
    assert actual["schedule"][1]["supplementation_until"] is None


def test_unknown_supplementation_pauses_annuity_and_portfolio_after_late_period():
    args = dict(registration_date=date(2023, 9, 15), application_date=date(2021, 1, 1),
                additional_payment_expiry=date(2027, 3, 15), supplementation_required=True)
    actual = calculate_annuity_schedule(**args, as_of=date(2027, 5, 16))
    assert actual["schedule"][0]["restoration_regime"] == "undetermined"
    assert actual["schedule"][0]["restoration_until"] is None
    assert actual["status"].startswith("회복 기한 판단 보류")
    portfolio = check_portfolio_annuities([dict(args, patent_id="synthetic")], as_of=date(2027, 5, 16))
    assert portfolio["patents"][0]["category"] == "회복 기한 검토"
    assert portfolio["patents"][0]["restoration_until"] is None


def test_future_rows_use_projected_expiry_and_extra_holiday():
    actual = calculate_annuity_schedule(
        date(2023, 9, 15), date(2021, 1, 1), paid_through_year=3, as_of=date(2026, 12, 14),
        extra_holidays=[date(2027, 3, 15)], upcoming=1,
    )
    row = actual["schedule"][0]
    assert row["late_payment_expiry_source"] == "projection"
    assert row["late_payment_until"] == "2027-03-16"
    assert row["restoration_until"] == "2028-03-16"
    assert row["restoration_regime"] == "amended"
    assert "가정" in actual["note"]


def test_legacy_possible_justified_reason_not_unconditionally_estimated_expired():
    result = calculate_annuity_schedule(
        date(2023, 9, 15), date(2021, 1, 1), paid_through_year=3, as_of=date(2027, 10, 15),
        additional_payment_expiry=date(2027, 3, 15), upcoming=1,
    )
    assert result["status"].startswith("구법상 정당한 사유 회복 검토")
