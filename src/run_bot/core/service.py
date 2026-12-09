"""打卡业务服务:成员/群维护、文本与截图打卡、去重、入库。"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from run_bot.channel.base import Channel
from run_bot.config import settings
from run_bot.core import imagehash, stats
from run_bot.core.db import session_scope
from run_bot.core.events import record_event
from run_bot.core.models import CheckIn, CheckInAudit, Group, Member
from run_bot.core.utils import fmt_distance, today_tz
from run_bot.llm.client import LLMClient, LLMError
from run_bot.llm.parser import ParseError, ValidatedCheckIn, validate

logger = logging.getLogger(__name__)


class CheckInService:
    """打卡业务层。所有消息回复以 list[str] 返回,由调用方发送。"""

    def __init__(
        self,
        channel: Optional[Channel] = None,
        llm: Optional[LLMClient] = None,
        name_refresh_days: int = 7,
    ) -> None:
        self.channel = channel
        self.llm = llm
        self.name_refresh_days = name_refresh_days

    # ---------- 打卡入口 ----------

    def handle_text_checkin(
        self, group_chat_id: Optional[str], sender_id: str, msg_id: str, text: str
    ) -> list[str]:
        """文本打卡:@机器人 打卡 xxx"""
        try:
            raw = self._require_llm().parse_text(text, today_tz())
            parsed = validate(raw, today_tz())
        except (LLMError, ParseError) as e:
            logger.info("文本打卡解析失败 msg=%s: %s", msg_id, e)
            record_event(
                "parse_error", msg_id=msg_id, chat_id=group_chat_id or "",
                sender_id=sender_id, channel=self._channel_name,
                reason=str(e), detail={"text": text},
            )
            return [str(e)]
        return self._save(sender_id, group_chat_id, msg_id, source="text", parsed=parsed, raw_text=text, raw_json=raw)

    def handle_image_checkin(
        self, group_chat_id: Optional[str], sender_id: str, msg_id: str, image_ref: str
    ) -> list[str]:
        """截图打卡:@机器人 + 运动 App 截图。"""
        ctx = dict(
            msg_id=msg_id, chat_id=group_chat_id or "",
            sender_id=sender_id, channel=self._channel_name,
        )
        if not image_ref:
            record_event("image_missing", reason="消息里没有图片引用", **ctx)
            return ["没收到图片呀,再发一次截图给我喵"]
        # 1. 下载/读取
        try:
            image_bytes = self._require_channel().download_image(image_ref)
        except Exception as e:  # noqa: BLE001
            logger.warning("下载图片失败 msg=%s: %s", msg_id, e)
            record_event("image_download_failed", reason=str(e), **ctx)
            return ["图片下载失败了,再发一次试试;还不行就换张图喵"]
        # 2. dHash 去重(同一张截图只算一次,BR-2)
        try:
            img_hash = imagehash.dhash(image_bytes)
        except Exception:  # noqa: BLE001
            record_event("image_unreadable", reason="图片打不开", **ctx)
            return ["这张图打不开,发 JPG/PNG 的截图给我就行"]
        with session_scope() as s:
            member = self.ensure_member(s, sender_id, group_chat_id)
            owner = self._find_image_owner(s, img_hash)
            owner_name = (owner.name or owner.user_id) if owner else ""
            same_member = bool(owner and owner.id == member.id)
        if owner is not None:
            event = "image_duplicate_self" if same_member else "image_duplicate_other"
            record_event(
                event, reason=owner_name,
                detail={"image_hash": img_hash, "owner": owner_name}, **ctx,
            )
            if same_member:
                return ["这张截图已经打过卡啦,同一张图只算一次喵"]
            return [
                f"这张图已经被「{owner_name}」记录过啦,"
                "同一张图不能重复打卡,发自己的运动截图哈"
            ]
        # 3. 视觉 LLM 识别
        try:
            raw = self._require_llm().parse_image(image_bytes, today_tz())
        except LLMError as e:
            logger.info("截图识别 LLM 失败 msg=%s: %s", msg_id, e)
            record_event("llm_error", reason=str(e), **ctx)
            return ["截图识别失败了,稍后再试,或者换张更清晰的运动截图"]
        # 不是运动截图的图片直接忽略,不回复;是运动截图但读不出距离才提示
        error = str(raw.get("error") or "").strip()
        if error:
            lower = error.lower()
            non_running = (
                ("不是" in error and ("运动" in error or "跑步" in error))
                or "not a running" in lower
                or "not a workout" in lower
            )
            if non_running:
                record_event("image_ignored", reason=error, **ctx)
                return []
            record_event("image_unreadable", reason=error, **ctx)
            return [error]
        # 4. 置信度检查
        confidence = raw.get("confidence")
        if isinstance(confidence, (int, float)) and confidence < settings.llm_min_confidence:
            record_event(
                "low_confidence", reason=f"confidence={confidence:.2f}",
                detail={"confidence": confidence, "raw": raw}, **ctx,
            )
            return [
                f"截图识别把握不高({confidence:.0%}),"
                "换一张更清楚的,或者只截带里程的那一屏喵"
            ]
        try:
            parsed = validate(raw, today_tz())
        except ParseError as e:
            logger.info("截图内容校验失败 msg=%s: %s", msg_id, e)
            record_event("parse_error", reason=str(e), detail={"raw": raw}, **ctx)
            return [str(e)]
        return self._save(
            sender_id, group_chat_id, msg_id, source="image",
            parsed=parsed, raw_text=None, raw_json=raw, image_hash=img_hash,
        )

    # ---------- 聊天回复 ----------

    def handle_chat(
        self,
        text: str,
        user_name: str = "",
        profile: str = "",
        history: Optional[list[tuple[str, str]]] = None,
    ) -> list[str]:
        """被 @ 但不像命令时的简短回复;失败返回空列表,由调用方兜底。"""
        try:
            return [
                self._require_llm().chat(
                    text, user_name=user_name, profile=profile, history=history
                )
            ]
        except (LLMError, ParseError) as e:
            logger.info("聊天回复失败: %s", e)
            return []

    def score_chime(
        self, context: list[tuple[str, str]], batch: list[tuple[str, str]]
    ) -> dict:
        """接话评分:要不要开口、回哪条。

        LLM 未配置抛 ParseError,调用失败抛 LLMError;由调用方决定不插话。
        """
        return self._require_llm().score_chime(context, batch)

    # ---------- 修改 / 删除 ----------

    def handle_update_checkin(
        self, group_chat_id: Optional[str], sender_id: str, msg_id: str, text: str
    ) -> list[str]:
        """修改该成员指定日期最后一条打卡记录。

        支持只改距离或只改时长;未提供的字段沿用原记录,配速按新距离/时长重算。
        """
        target = _parse_target_date(text)
        try:
            raw = self._require_llm().parse_text(text, today_tz())
        except (LLMError, ParseError) as e:
            logger.info("修改打卡解析失败 msg=%s: %s", msg_id, e)
            return [str(e)]

        new_distance = raw.get("distance_km")
        if new_distance is None:
            return ["想改成多少公里?比如:修改 6公里"]

        chat_id = group_chat_id or sender_id
        with session_scope() as s:
            group_id = self.ensure_group(s, chat_id, is_group=bool(group_chat_id))
            member = self.ensure_member(s, sender_id, group_chat_id)
            record = self._latest_checkin(s, member.id, group_id, target)
            if record is None:
                return [f"{target.isoformat()} 还没有你的打卡记录,没法修改喵"]

            from run_bot.llm.parser import validate  # 局部导入避免循环依赖

            try:
                parsed = validate(
                    {
                        "distance_km": new_distance,
                        "date": target.isoformat(),
                        "app_name": raw.get("app_name") or record.app_name,
                        "note": raw.get("note") or (
                            record.raw_json.get("note") if record.raw_json else raw.get("note")
                        ),
                    },
                    today_tz(),
                )
            except ParseError as e:
                return [str(e)]

            old = (float(record.distance_km), float(record.duration_min))
            old_pace = record.pace_sec_per_km
            old_date = record.checkin_date
            record.distance_km = parsed.distance_km
            record.duration_min = parsed.duration_min
            record.pace_sec_per_km = parsed.pace_sec_per_km
            record.raw_json = {
                **(record.raw_json or {}),
                "modified": {
                    "old_distance_km": old[0],
                    "old_duration_min": old[1],
                    "raw": raw,
                },
            }
            s.add(
                CheckInAudit(
                    checkin_id=record.id,
                    member_id=member.id,
                    group_id=group_id,
                    action="update",
                    old_distance_km=old[0],
                    old_duration_min=old[1],
                    old_pace_sec_per_km=old_pace,
                    old_checkin_date=old_date,
                    new_distance_km=parsed.distance_km,
                    new_duration_min=parsed.duration_min,
                    new_pace_sec_per_km=parsed.pace_sec_per_km,
                    raw_text=text,
                )
            )
            reply = "\n".join([
                "已修改当天最后一条打卡",
                f"距离 {fmt_distance(parsed.distance_km)}",
                f"日期 {target.isoformat()}",
                "改好啦,下次早点跟我说喵",
            ])
        record_event(
            "checkin_updated", msg_id=msg_id, chat_id=group_chat_id or "",
            sender_id=sender_id, channel=self._channel_name,
            detail={
                "old_distance_km": old[0],
                "old_duration_min": old[1],
                "new_distance_km": parsed.distance_km,
                "new_duration_min": parsed.duration_min,
                "date": target.isoformat(),
            },
        )
        return [reply]

    def handle_delete_checkin(
        self, group_chat_id: Optional[str], sender_id: str, msg_id: str, text: str
    ) -> list[str]:
        """删除该成员指定日期最后一条打卡记录。"""
        target = _parse_target_date(text)
        chat_id = group_chat_id or sender_id
        with session_scope() as s:
            group_id = self.ensure_group(s, chat_id, is_group=bool(group_chat_id))
            member = self.ensure_member(s, sender_id, group_chat_id)
            record = self._latest_checkin(s, member.id, group_id, target)
            if record is None:
                return [f"{target.isoformat()} 还没有你的打卡记录,没有可删除的喵"]
            info = (
                float(record.distance_km),
                float(record.duration_min),
                record.pace_sec_per_km,
            )
            old_date = record.checkin_date
            s.add(
                CheckInAudit(
                    checkin_id=record.id,
                    member_id=member.id,
                    group_id=group_id,
                    action="delete",
                    old_distance_km=info[0],
                    old_duration_min=info[1],
                    old_pace_sec_per_km=info[2],
                    old_checkin_date=old_date,
                    raw_text=text,
                )
            )
            s.delete(record)
        record_event(
            "checkin_deleted", msg_id=msg_id, chat_id=group_chat_id or "",
            sender_id=sender_id, channel=self._channel_name,
            detail={
                "distance_km": info[0],
                "duration_min": info[1],
                "pace_sec_per_km": info[2],
                "date": old_date.isoformat(),
            },
        )
        return [
            "\n".join([
                "已删除当天最后一条打卡",
                f"距离 {fmt_distance(info[0])}",
                f"日期 {target.isoformat()}",
                "删掉啦,下次的记录我照样给你记着喵",
            ])
        ]

    @staticmethod
    def _latest_checkin(s, member_id: int, group_id: int, target: date) -> Optional[CheckIn]:
        return s.execute(
            select(CheckIn)
            .where(
                CheckIn.member_id == member_id,
                CheckIn.group_id == group_id,
                CheckIn.checkin_date == target,
            )
            .order_by(CheckIn.id.desc())
        ).scalars().first()

    # ---------- 入库与回复 ----------

    def _save(
        self,
        sender_id: str,
        group_chat_id: Optional[str],
        msg_id: str,
        source: str,
        parsed: ValidatedCheckIn,
        raw_text: Optional[str],
        raw_json: dict,
        image_hash: Optional[str] = None,
    ) -> list[str]:
        # 单聊没有群 chat_id,以发送者 userid 作为虚拟群,保证外键有效且统计隔离
        chat_id = group_chat_id or sender_id
        duplicate = False
        month_total = (0, 0.0)
        analysis = ""
        with session_scope() as s:
            group_id = self.ensure_group(s, chat_id, is_group=bool(group_chat_id))
            member = self.ensure_member(s, sender_id, group_chat_id)
            record = CheckIn(
                member_id=member.id,
                group_id=group_id,
                source=source,
                msg_id=msg_id,
                image_hash=image_hash,
                app_name=parsed.app_name,
                distance_km=parsed.distance_km,
                duration_min=parsed.duration_min,
                pace_sec_per_km=parsed.pace_sec_per_km,
                checkin_date=parsed.checkin_date,
                raw_text=raw_text,
                raw_json=raw_json,
            )
            try:
                s.add(record)
                s.flush()
            except IntegrityError:
                # processed_msgs 闸口之外的兜底:同 msg_id 重复入库
                s.rollback()
                duplicate = True
            else:
                month_total = self._month_totals(s, member.id)
                analysis = self._distance_analysis(s, member.id, parsed.distance_km)

        if duplicate:
            record_event(
                "duplicate_msg", msg_id=msg_id, chat_id=group_chat_id or "",
                sender_id=sender_id, channel=self._channel_name,
                reason="同一 msg_id 重复入库",
            )
            return ["这条消息已经处理过啦喵"]
        record_event(
            "checkin_saved", msg_id=msg_id, chat_id=group_chat_id or "",
            sender_id=sender_id, channel=self._channel_name,
            detail={
                "source": source,
                "distance_km": parsed.distance_km,
                "duration_min": parsed.duration_min,
                "pace_sec_per_km": parsed.pace_sec_per_km,
                "date": parsed.checkin_date.isoformat(),
                "app_name": parsed.app_name,
                "image_hash": image_hash,
            },
        )

        lines = [
            "打卡成功,给你记上啦",
            f"距离 {fmt_distance(parsed.distance_km)}",
            f"日期 {parsed.checkin_date.isoformat()}"
            + (f" | {parsed.app_name}" if parsed.app_name else "")
            + (" | 补打卡" if parsed.checkin_date < today_tz() else ""),
        ]
        if parsed.note:
            lines.append(f"备注 {parsed.note}")
        if month_total[0] > 0:
            lines.append(f"本月累计:{month_total[0]} 次 / {fmt_distance(month_total[1])}")
        if analysis:
            lines.append(f"分析:{analysis}")
        return ["\n".join(lines)]

    # ---------- 去重 ----------

    def _find_image_owner(self, s, img_hash: str) -> Optional[Member]:
        """返回近 N 天用过这张截图的成员;没有返回 None。

        跨成员比较,既能防同一人重复发,也能识别「拿别人的截图代打卡」。
        """
        since = today_tz() - timedelta(days=settings.image_dedup_lookback_days)
        rows = s.execute(
            select(CheckIn.member_id, CheckIn.image_hash)
            .where(
                CheckIn.source == "image",
                CheckIn.image_hash.isnot(None),
                CheckIn.checkin_date >= since,
            )
        ).all()
        for member_id, other in rows:
            if imagehash.hamming(img_hash, other) <= settings.image_dedup_hamming:
                return s.get(Member, member_id)
        return None

    # ---------- 成员 / 群 ----------

    def ensure_group(self, s, chat_id: str, is_group: bool = True) -> int:
        """返回 group_id;is_group=False 表示私聊虚拟群(定时汇总不推送)。"""
        virtual = not is_group
        group = s.execute(select(Group).where(Group.chat_id == chat_id)).scalar_one_or_none()
        if group is None:
            name = self.channel.get_group_name(chat_id) if self.channel else None
            group = Group(chat_id=chat_id, name=name or "", is_virtual=virtual)
            s.add(group)
            s.flush()
        elif bool(group.is_virtual) != virtual:
            # 老数据自愈:私聊用过的虚拟群补标记,真实群改回非虚拟
            group.is_virtual = virtual
        return group.id

    def ensure_member(self, s, user_id: str, chat_id: Optional[str] = None) -> Member:
        member = s.execute(select(Member).where(Member.user_id == user_id)).scalar_one_or_none()
        if member is None:
            name = (
                self.channel.get_member_name(user_id, chat_id) if self.channel else None
            )
            member = Member(user_id=user_id, name=name or "")
            s.add(member)
            s.flush()
        elif not member.name and self.channel:
            name = self.channel.get_member_name(user_id, chat_id)
            if name:
                member.name = name
        return member

    # ---------- 统计片段 ----------

    @staticmethod
    def _month_totals(s, member_id: int) -> tuple[int, float]:
        today = today_tz()
        month_start = today.replace(day=1)
        rows = s.execute(
            select(CheckIn.distance_km).where(
                CheckIn.member_id == member_id, CheckIn.checkin_date >= month_start
            )
        ).scalars()
        distances = list(rows)
        return len(distances), round(sum(distances), 2)

    def _distance_analysis(self, s, member_id: int, distance: float) -> str:
        """基于距离给一句专业、可执行的反馈(不涉及时长/配速)。"""
        today = today_tz()
        week_count, week_dist = stats.week_distance(s, member_id, today)
        prev_week = stats.previous_week_same_period(s, member_id, today)
        current, _ = stats.streak(s, member_id, today)
        if week_count <= 1:
            return "这是你本周第 1 次打卡,先把频率稳住,每周 3~4 次就很好喵。"

        parts: list[str] = []
        if prev_week > 0:
            ratio = (week_dist - prev_week) / prev_week
            if ratio > 0.10:
                parts.append(
                    f"本周已 {week_dist:.1f} km,比上周同期多 {ratio:.0%},"
                    "增幅别超过 10%,稳一点喵"
                )
            elif ratio < -0.10:
                parts.append(
                    f"本周 {week_dist:.1f} km,比上周同期少 {abs(ratio):.0%},"
                    "先稳住,别急着补量"
                )
            else:
                parts.append(f"本周累计 {week_dist:.1f} km,和上周同期差不多,保持这个节奏")
        else:
            parts.append(f"本周累计 {week_dist:.1f} km,先稳住这个节奏")

        if week_count > 1 and distance >= max(10.0, week_dist * 0.5):
            parts.append(
                f"单次 {distance:.1f} km 有点长,长距离占周跑量 20~30% 更稳"
            )
        if current >= 3:
            parts.append(f"已连续 {current} 天,记得留一天休息,恢复也是训练")
        return "；".join(parts[:2]) + "。"

    # ---------- 依赖 ----------

    @property
    def _channel_name(self) -> str:
        return self.channel.name if self.channel else ""

    def _require_llm(self) -> LLMClient:
        if self.llm is None or not self.llm.configured:
            raise ParseError("我的模型还没接上,让管理员在 .env 填好 LLM_API_KEY 再重启一下喵")
        return self.llm

    def _require_channel(self) -> Channel:
        if self.channel is None:
            raise RuntimeError("消息通道未初始化")
        return self.channel


def _parse_target_date(text: str) -> date:
    """从「修改/删除 昨天 ...」里解析目标日期,默认今天。"""
    today = today_tz()
    if "前天" in text:
        return today - timedelta(days=2)
    if "昨天" in text or "昨日" in text:
        return today - timedelta(days=1)
    if "今天" in text or "今日" in text:
        return today
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?", text)
    candidates = [m] if m else []
    if not m:
        m2 = re.search(r"(\d{1,2})月(\d{1,2})日?", text)
        if m2:
            candidates = [m2]
    for match in candidates:
        try:
            if match.re.pattern.startswith("(\\d{4})"):
                return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            return date(today.year, int(match.group(1)), int(match.group(2)))
        except ValueError:
            pass
    return today
