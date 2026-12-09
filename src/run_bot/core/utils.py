"""通用工具:时区、格式化、消息文本清洗。"""

from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from run_bot.config import settings


def today_tz() -> date:
    return datetime.now(ZoneInfo(settings.timezone)).date()


def fmt_pace(pace_sec_per_km: int) -> str:
    """配速展示:390 → 6'30"。"""
    return f"{pace_sec_per_km // 60}'{pace_sec_per_km % 60:02d}\""


def fmt_distance(km: float) -> str:
    return f"{km:.2f} km"


def fmt_duration(minutes: float) -> str:
    if minutes < 60:
        return f"{minutes:.0f} 分钟"
    h, m = divmod(round(minutes), 60)
    return f"{h} 小时 {m:02d} 分" if m else f"{h} 小时"


def strip_mentions(content: str) -> str:
    """去掉企业微信 @ 提及(如 "@跑步机器人 打卡 5km" → "打卡 5km")。"""
    return re.sub(r"@[\w一-龥\-]+", "", content or "").strip()
