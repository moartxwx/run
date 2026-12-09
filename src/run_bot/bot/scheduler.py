"""定时任务:每日打卡汇总(21:00)、每周周报(周一 09:00)。"""

from __future__ import annotations

import logging
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from run_bot.bot import replies
from run_bot.channel.base import Channel
from run_bot.config import settings
from run_bot.core import stats
from run_bot.core.db import session_scope
from run_bot.core.models import Group
from run_bot.core.utils import today_tz

logger = logging.getLogger(__name__)


class ReportScheduler:
    def __init__(self, channel: Channel) -> None:
        self.channel = channel
        self._scheduler = BackgroundScheduler(timezone=settings.timezone)

    def start(self) -> None:
        if not settings.scheduler_enabled:
            logger.info("定时任务已禁用")
            return
        h, m = _parse_hhmm(settings.daily_report_time)
        self._scheduler.add_job(
            self.daily_report, CronTrigger(hour=h, minute=m), id="daily_report",
        )
        h, m = _parse_hhmm(settings.weekly_report_time)
        self._scheduler.add_job(
            self.weekly_report, CronTrigger(day_of_week="mon", hour=h, minute=m), id="weekly_report",
        )
        self._scheduler.start()
        logger.info(
            "定时任务已启动:每日 %s,每周一 %s",
            settings.daily_report_time, settings.weekly_report_time,
        )

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    # ---------- 任务 ----------

    def daily_report(self) -> None:
        today = today_tz()
        try:
            with session_scope() as s:
                for group_id, chat_id in self._targets(s):
                    summary = stats.group_today_summary(s, group_id, today)
                    breaking = stats.members_breaking_streak(s, group_id, today)
                    self._send(
                        chat_id,
                        replies.render_daily_summary(today.isoformat(), summary, breaking),
                    )
        except Exception:  # noqa: BLE001
            logger.exception("每日汇总任务失败")

    def weekly_report(self) -> None:
        today = today_tz()
        last_monday = today - timedelta(days=today.weekday() + 7)
        last_sunday = last_monday + timedelta(days=6)
        label = f"{last_monday.isoformat()} ~ {last_sunday.isoformat()}"
        try:
            with session_scope() as s:
                for group_id, chat_id in self._targets(s):
                    report = stats.weekly_report(s, group_id, last_monday)
                    self._send(chat_id, replies.render_weekly_report(label, report))
        except Exception:  # noqa: BLE001
            logger.exception("每周周报任务失败")

    # ---------- 工具 ----------

    def _targets(self, s) -> list[tuple[int, str]]:
        """推送目标 (group_id, chat_id):配置指定群,否则所有已知群。"""
        if settings.report_group_chat_id:
            g = s.execute(
                select(Group).where(Group.chat_id == settings.report_group_chat_id)
            ).scalar_one_or_none()
            if g is None:
                g = Group(chat_id=settings.report_group_chat_id)
                s.add(g)
                s.flush()
            return [(g.id, g.chat_id)]
        # 私聊虚拟群(is_virtual=True)不推送群汇总
        return [
            (g.id, g.chat_id)
            for g in s.execute(
                select(Group).where(Group.is_virtual.is_(False))
            ).scalars()
        ]

    def _send(self, chat_id: str, text: str) -> None:
        try:
            self.channel.send_text(chat_id, text, is_group=True)
        except Exception as e:  # noqa: BLE001
            logger.warning("定时推送失败 group=%s: %s", chat_id, e)


def _parse_hhmm(value: str) -> tuple[int, int]:
    h, m = value.strip().split(":")
    return int(h), int(m)
