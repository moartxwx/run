"""LLM 结果校验:缺项推导、范围校验、日期处理。"""

from datetime import date, timedelta

import pytest

from run_bot.llm.parser import ParseError, validate

TODAY = date(2026, 11, 26)


def test_valid_text_with_all_fields():
    v = validate(
        {"distance_km": 5.2, "duration_min": 32, "pace_min_per_km": 6.15, "date": "2026-11-25"},
        TODAY,
    )
    assert v.distance_km == 5.2
    # 只记录距离;时长/配速即使给了也忽略
    assert v.duration_min == 0.0
    assert v.pace_sec_per_km == 0
    assert v.checkin_date == date(2026, 11, 25)


def test_distance_only_valid():
    v = validate({"distance_km": 5}, TODAY)
    assert v.distance_km == 5.0
    assert v.duration_min == 0.0
    assert v.pace_sec_per_km == 0


def test_duration_and_pace_ignored():
    v = validate({"distance_km": 5, "duration_min": 30, "pace_min_per_km": 6}, TODAY)
    assert v.distance_km == 5.0
    assert v.duration_min == 0.0
    assert v.pace_sec_per_km == 0


def test_derive_missing_distance():
    v = validate({"duration_min": 30, "pace_min_per_km": 6}, TODAY)
    assert v.distance_km == 5.0


def test_string_numbers_coerced():
    v = validate({"distance_km": "5.2公里", "duration_min": "32分钟"}, TODAY)
    assert v.distance_km == 5.2
    assert v.duration_min == 0.0


def test_unparseable_duration_ignored():
    v = validate({"distance_km": "5.2公里", "duration_min": "半小时"}, TODAY)
    assert v.distance_km == 5.2


def test_no_data_raises():
    with pytest.raises(ParseError):
        validate({}, TODAY)


def test_llm_error_passthrough():
    with pytest.raises(ParseError, match="不是运动"):
        validate({"error": "这张图不是运动记录截图"}, TODAY)


def test_distance_out_of_range():
    with pytest.raises(ParseError, match="里程"):
        validate({"distance_km": 999, "duration_min": 30}, TODAY)


def test_future_date_rejected():
    with pytest.raises(ParseError, match="未来"):
        validate({"distance_km": 5, "duration_min": 30, "date": "2026-12-01"}, TODAY)


def test_yesterday_backfill():
    v = validate({"distance_km": 5, "duration_min": 30, "date": "2026-11-25"}, TODAY)
    assert v.checkin_date == TODAY - timedelta(days=1)


def test_chinese_date_format():
    v = validate({"distance_km": 5, "duration_min": 30, "date": "2026年11月20日"}, TODAY)
    assert v.checkin_date == date(2026, 11, 20)


def test_distance_only_has_no_warnings():
    v = validate({"distance_km": 3}, TODAY)
    assert v.warnings == []


def test_confidence_passthrough():
    v = validate({"distance_km": 5, "duration_min": 30, "confidence": 0.9}, TODAY)
    assert v.confidence == 0.9
