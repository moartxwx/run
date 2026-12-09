"""LLM 结果解析与业务校验(防幻觉层)。

LLM 原始 JSON → 类型规整 → 缺项推导 → 业务范围校验 → ValidatedCheckIn。
任何不合法都抛 ParseError,消息对用户友好、直接可作为回复。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from pydantic import BaseModel

from run_bot.config import settings


class ParseError(Exception):
    """解析/校验失败,message 为可直接回复用户的文案。"""


class LLMRawResult(BaseModel):
    """LLM 返回的原始 JSON(宽松类型,后续规整)。"""

    app_name: Optional[str] = None
    distance_km: Optional[float] = None
    duration_min: Optional[float] = None
    pace_min_per_km: Optional[float] = None
    date: Optional[str] = None
    confidence: Optional[float] = None
    note: Optional[str] = None
    error: Optional[str] = None


@dataclass
class ValidatedCheckIn:
    """通过校验的打卡数据(准备入库)。"""

    distance_km: float
    duration_min: float
    pace_sec_per_km: int
    checkin_date: date
    app_name: Optional[str] = None
    note: Optional[str] = None
    confidence: Optional[float] = None
    warnings: list[str] = field(default_factory=list)


def validate(raw: dict, today: date) -> ValidatedCheckIn:
    """校验 LLM 原始结果,非法时抛 ParseError(文案面向用户)。"""
    data = _coerce(raw)
    if data.error:
        raise ParseError(data.error.strip())

    distance = data.distance_km

    # 只记录距离。距离缺失时,只有「时长 + 配速」都给了才反推。
    if distance is None and data.duration_min is not None and data.pace_min_per_km:
        distance = data.duration_min / data.pace_min_per_km

    if distance is None:
        raise ParseError("没识别出里程呀,发张运动 App 截图,或者直接说跑了多少公里喵")
    if distance < settings.min_distance_km:
        raise ParseError(f"里程 {distance:.2f} 公里太小了,确认一下是不是识别错了喵")
    if distance > settings.max_distance_km:
        raise ParseError(
            f"里程 {distance:.1f} 公里超出合理范围(≤{settings.max_distance_km:g}),是不是识别错了?"
        )

    # ---- 日期 ----
    checkin_date = _parse_date(data.date, today)
    if checkin_date > today:
        raise ParseError("打卡日期不能是未来呀,帮我确认一下日期喵")
    if checkin_date < today - timedelta(days=settings.backfill_max_days):
        raise ParseError(f"补打卡最多支持 {settings.backfill_max_days} 天内,更早的记录要找管理员喵")

    return ValidatedCheckIn(
        distance_km=round(distance, 2),
        duration_min=0.0,
        pace_sec_per_km=0,
        checkin_date=checkin_date,
        app_name=(data.app_name or "").strip() or None,
        note=(data.note or "").strip() or None,
        confidence=data.confidence,
        warnings=[],
    )


def _coerce(raw: dict) -> LLMRawResult:
    """规整 LLM 输出:数字可能带单位字符串,日期可能是中文格式。"""

    def num(v, allow_str: bool = True) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return float(v)
        if allow_str and isinstance(v, str):
            m = re.search(r"\d+(?:\.\d+)?", v.replace(",", ""))
            if m:
                return float(m.group(0))
        return None

    return LLMRawResult(
        app_name=raw.get("app_name"),
        distance_km=num(raw.get("distance_km")),
        duration_min=num(raw.get("duration_min")),
        pace_min_per_km=num(raw.get("pace_min_per_km")),
        date=raw.get("date") if isinstance(raw.get("date"), str) else None,
        confidence=num(raw.get("confidence")),
        note=raw.get("note"),
        error=raw.get("error"),
    )


def _parse_date(value: Optional[str], today: date) -> date:
    """解析日期字符串;空 → 今天;相对日期按今天推算。"""
    if not value or not value.strip():
        return today
    s = value.strip()

    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if match is None:
        match = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", s)
    if match is None:
        if "前天" in s:
            return today - timedelta(days=2)
        if "昨天" in s:
            return today - timedelta(days=1)
        # "今天" 或无法解析:按今天处理(提示词要求输出标准格式)
        return today

    y, mo, d = (int(g) for g in match.groups())
    try:
        return datetime(y, mo, d).date()
    except ValueError:
        return today
