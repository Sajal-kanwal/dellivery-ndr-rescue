"""Unit tests for IST date/slot parsing, Saturday/Sunday date trap, and slot cutoffs."""

from datetime import date, datetime

from app.dates import IST, parse_day_expression, parse_slot, validate_delivery_choice


def test_saturday_dec_26_kal_triggers_sunday_unavailable():
    # Saturday 26 Dec 2026 11:00 IST
    sat = datetime(2026, 12, 26, 11, 0, tzinfo=IST)
    parsed = parse_day_expression("kal shaam ko bhej do", ref_now=sat)
    assert parsed == date(2026, 12, 27)  # Sunday!
    res = validate_delivery_choice(parsed, "evening", ref_now=sat)
    assert not res.valid
    assert res.reason == "sunday_unavailable"
    assert res.suggested_date == date(2026, 12, 28)  # Monday 28 Dec!


def test_saturday_dec_26_parso_is_monday_28_valid():
    sat = datetime(2026, 12, 26, 11, 0, tzinfo=IST)
    for msg in ("parso subah", "day after tomorrow morning", "परसों दोपहर", "நாளை மறுநாள் மாலை"):
        parsed = parse_day_expression(msg, ref_now=sat)
        assert parsed == date(2026, 12, 28), f"Failed for {msg}: {parsed}"
        res = validate_delivery_choice(parsed, parse_slot(msg), ref_now=sat)
        assert res.valid


def test_negated_day_replacement_kal_nahi_parso():
    mon = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
    parsed = parse_day_expression("kal nahi, parso shaam ko", ref_now=mon)
    assert parsed == date(2026, 12, 23)
    assert parse_slot("kal nahi, parso shaam ko") == "evening"


def test_slot_already_past_today():
    # 2 PM IST on Monday Dec 21 -> morning is past, afternoon/evening available
    mon_2pm = datetime(2026, 12, 21, 14, 0, tzinfo=IST)
    today = mon_2pm.date()
    res_morn = validate_delivery_choice(today, "morning", ref_now=mon_2pm)
    assert not res_morn.valid
    assert res_morn.reason == "slot_past"
    assert "afternoon" in res_morn.available_slots
    assert "evening" in res_morn.available_slots

    res_eve = validate_delivery_choice(today, "evening", ref_now=mon_2pm)
    assert res_eve.valid


def test_out_of_three_day_window_rejected():
    mon = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
    # Friday Dec 25 is +4 days -> out of today..today+3 window
    parsed = parse_day_expression("Friday afternoon", ref_now=mon)
    assert parsed == date(2026, 12, 25)
    res = validate_delivery_choice(parsed, "afternoon", ref_now=mon)
    assert not res.valid
    assert res.reason == "out_of_window"
    assert res.suggested_date == date(2026, 12, 24)


def test_weekday_names_multilingual():
    sat = datetime(2026, 12, 26, 10, 0, tzinfo=IST)
    assert parse_day_expression("Somwar morning", ref_now=sat) == date(2026, 12, 28)
    assert parse_day_expression("सोमवार सुबह", ref_now=sat) == date(2026, 12, 28)
    assert parse_day_expression("திங்கள் காலை", ref_now=sat) == date(2026, 12, 28)
    assert parse_day_expression("Ravivar", ref_now=sat) == date(2026, 12, 27)
