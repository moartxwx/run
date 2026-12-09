"""命令路由:统一处理各通道的 IncomingMessage,并负责幂等与回复发送。"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from dataclasses import replace
from datetime import timedelta
from typing import Optional

from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from run_bot.bot import replies
from run_bot.bot.chime import ChimeBuffer, ChimeOptions, decide
from run_bot.bot.repeat import RepeatOptions, RepeatTracker
from run_bot.bot.send import SendOptions, deliver, plan_messages
from run_bot.bot.trigger import (
    TriggerMatcher,
    TriggerOptions,
    decide_addressed,
    strip_trigger,
)
from run_bot.channel.base import IMAGE, TEXT, Channel, IncomingMessage
from run_bot.config import settings
from run_bot.core import stats
from run_bot.core.db import session_scope
from run_bot.core.events import record_event
from run_bot.core.models import ProcessedMsg
from run_bot.core.service import CheckInService
from run_bot.core.utils import strip_mentions, today_tz
from run_bot.llm.client import LLMError
from run_bot.llm.parser import ParseError

logger = logging.getLogger(__name__)

CHECKIN_KEYWORDS = ("打卡", "补打卡", "跑步打卡", "晨跑打卡", "夜跑打卡")

# 与 route 的命令判断保持一致:没叫机器人时,这些消息不参与复读/接话
_COMMAND_RES = (
    re.compile(r"^(修改|改|更新)"),
    re.compile(r"^(删除|撤销)"),
    re.compile(r"^(统计|我的统计|个人统计|我的数据|数据)$"),
    re.compile(r"^(排行|排名|排行榜|榜单)"),
    re.compile(r"^(连续|连续打卡|streak)$", re.I),
    re.compile(r"^(月报|月度|月度小结)"),
    re.compile(r"^(档案|我的档案|跑者档案)$"),
)


def is_command_text(text: str) -> bool:
    """是否像一条机器人指令(含打卡关键词)。"""
    text = (text or "").strip()
    if not text:
        return False
    if text in ("帮助", "help", "?", "？"):
        return True
    if any(text == kw or text.startswith(kw) for kw in CHECKIN_KEYWORDS):
        return True
    return any(pattern.match(text) for pattern in _COMMAND_RES)


def parse_id_set(raw: str) -> set[str]:
    """逗号/空白/分号分隔的 ID 列表(手动标记的其他机器人账号)。"""
    return {part.strip() for part in re.split(r"[,，;；\s]+", raw or "") if part.strip()}


class Bot:
    """把入站消息路由到对应业务,并把回复发回会话。"""

    def __init__(
        self,
        channel: Channel,
        service: CheckInService,
        send_options: Optional[SendOptions] = None,
        *,
        trigger: Optional[TriggerMatcher] = None,
        repeat: Optional[RepeatTracker] = None,
        chime_options: Optional[ChimeOptions] = None,
        chime_buffer: Optional[ChimeBuffer] = None,
        other_bot_ids: Optional[set[str]] = None,
    ) -> None:
        self.channel = channel
        self.service = service
        self.send_options = send_options or SendOptions.from_settings()
        self.message_max_attempts = max(1, settings.message_max_attempts)
        self.message_retry_backoff = max(0, settings.message_retry_backoff_ms) / 1000.0
        # 群聊行为:触发词 / 随机复读 / 接话(默认全关,配置后生效)
        self.trigger = trigger or TriggerMatcher(TriggerOptions.from_settings())
        self.repeat = repeat or RepeatTracker(RepeatOptions.from_settings())
        self.chime_options = chime_options or ChimeOptions.from_settings()
        # 手动标记的其他机器人:它们的群消息不触发命令/复读/接话
        self.other_bot_ids = (
            other_bot_ids if other_bot_ids is not None
            else parse_id_set(settings.other_bot_ids)
        )
        if chime_buffer is not None:
            self._chime_buffer = chime_buffer
        elif self.chime_options.active:
            self._chime_buffer = ChimeBuffer(
                self._on_chime_batch,
                wait_seconds=self.chime_options.merge_wait_seconds,
                max_batch=self.chime_options.merge_max,
            )
            self._chime_buffer.start()
        else:
            self._chime_buffer = None
        self._last_proactive: dict[str, float] = {}
        self._cooldown_lock = threading.Lock()
        # 每个会话最近 4 轮对话,让模型知道刚才聊了什么(只在内存,重启清空)
        self._history: dict[str, deque[tuple[str, str]]] = {}

    # ---------- 入口(通道路由线程调用) ----------

    def handle(self, msg: IncomingMessage) -> None:
        # 幂等闸口:平台重投/重复通知不二次处理(设计文档 BR-3)
        if not self._mark_processed(msg.msg_id):
            logger.debug("重复消息,忽略 msg_id=%s", msg.msg_id)
            record_event(
                "duplicate_msg", msg_id=msg.msg_id, channel=msg.channel,
                chat_id=msg.chat_id, sender_id=msg.sender_id, reason="Bot 幂等闸口",
            )
            return
        routed = None
        last_error: Exception | None = None
        for attempt in range(1, self.message_max_attempts + 1):
            try:
                routed = self._prepare(msg)
                last_error = None
                break
            except Exception as e:  # noqa: BLE001 - 兜底,避免线程崩溃无日志
                last_error = e
                logger.exception(
                    "处理消息异常(第 %d/%d 次) channel=%s msg_id=%s type=%s",
                    attempt, self.message_max_attempts,
                    msg.channel, msg.msg_id, msg.msg_type,
                )
                record_event(
                    "error", msg_id=msg.msg_id, channel=msg.channel,
                    chat_id=msg.chat_id, sender_id=msg.sender_id,
                    reason=f"第 {attempt} 次: {e!r}"[:300],
                    detail={
                        "attempt": attempt,
                        "max_attempts": self.message_max_attempts,
                    },
                )
                if attempt < self.message_max_attempts:
                    time.sleep(self.message_retry_backoff)

        if last_error is not None:
            # 重试用尽:释放幂等标记,允许同一条消息被重放;并给人设化提示
            self._release_processed(msg.msg_id)
            self._send_texts(msg, [replies.ERROR_TEXT])
            return
        if routed is None:
            return  # 未叫它且没有接话/复读:已静默处理
        routed_msg, reply_texts = routed
        self._send_texts(routed_msg, reply_texts)

    @staticmethod
    def _release_processed(msg_id: str) -> None:
        """处理失败时撤销幂等标记,避免消息被永久吞掉。"""
        if not msg_id:
            return
        try:
            with session_scope() as s:
                s.execute(delete(ProcessedMsg).where(ProcessedMsg.msg_id == msg_id))
        except Exception:  # noqa: BLE001
            logger.warning("释放幂等标记失败 msg_id=%s", msg_id, exc_info=True)

    def _prepare(
        self, msg: IncomingMessage
    ) -> Optional[tuple[IncomingMessage, list[str]]]:
        """触发/复读/接话闸门。

        返回 (可能改写过的消息, 回复文本);None 表示消息已被处理或忽略。
        只有被 @ 或出现触发词的群消息才进入命令/聊天路由;
        未叫它时按接话触发模式处理(普通模式直接回复 / 规则触发只看被叫 / 语义判断评分)。
        """
        if msg.is_group and msg.sender_id in self.other_bot_ids:
            logger.debug("其他机器人的消息,忽略 sender=%s", msg.sender_id)
            return None
        if msg.msg_type != TEXT or not msg.text:
            return msg, self.route(msg)
        text = strip_mentions(msg.text)
        if not text:
            return msg, []

        if msg.is_group and not msg.mentioned:
            addressed, hit = decide_addressed(msg, self.trigger)
            if not addressed:
                return self._unaddressed(msg, text)
            # 触发词点名:去掉触发词后再走命令/聊天
            assert hit is not None
            stripped = strip_trigger(text, hit)
            record_event(
                "trigger_hit", msg_id=msg.msg_id, channel=msg.channel,
                chat_id=msg.chat_id, sender_id=msg.sender_id, reason=hit.word,
            )
            msg = replace(msg, text=stripped or text)
        return msg, self.route(msg)

    def _unaddressed(
        self, msg: IncomingMessage, text: str
    ) -> Optional[tuple[IncomingMessage, list[str]]]:
        """未叫它时的处理。

        普通模式(normal):所有群文字都按被叫处理,指令同样执行;
        规则触发(rule):只回应 @/触发词,这里静默忽略;
        语义判断(smart):先看随机复读(引用不参与),再把消息交给接话评分。
        """
        mode = self.chime_options.trigger_mode
        if mode == "normal":
            return msg, self.route(msg)
        if is_command_text(text):
            # 没叫机器人时的指令不执行,也不参与复读/接话
            logger.debug("未叫机器人的指令,忽略 text=%r", text[:30])
            return None
        if not msg.quoted and self.repeat.observe(msg.chat_id, msg.sender_id, text):
            record_event(
                "repeat_sent", msg_id=msg.msg_id, channel=msg.channel,
                chat_id=msg.chat_id, sender_id=msg.sender_id,
                reason="随机复读", detail={"text": text[:200]},
            )
            self._send_texts(msg, [text], prefix_at=False)
            return None
        if mode == "smart" and self._chime_buffer is not None:
            # 引用消息属于「不等」的消息:立即评分,不参与合并等待
            self._chime_buffer.add(replace(msg, text=text), urgent=msg.quoted)
        elif mode == "rule":
            logger.debug("规则触发模式:未叫机器人,忽略 text=%r", text[:30])
        return None

    def _send_texts(
        self, msg: IncomingMessage, reply_texts: list[str], *, prefix_at: bool = True
    ) -> bool:
        """发送管线:过滤正则 → 分条/限长 → 间隔发送 → 失败重试。"""
        texts = [t for t in reply_texts if t]
        if not texts:
            record_event(
                "ignored", msg_id=msg.msg_id, channel=msg.channel,
                chat_id=msg.chat_id, sender_id=msg.sender_id, reason="没有产生回复",
            )
            return False
        messages = plan_messages(texts, self.send_options)
        if not messages:
            record_event(
                "reply_filtered_out", msg_id=msg.msg_id, channel=msg.channel,
                chat_id=msg.chat_id, sender_id=msg.sender_id,
                reason="回复被过滤规则删光,未发送",
            )
            return False
        # 微信 4.x 截图通道:群回复的首条带上 @发送人(随机复读原样发送,不加 @)
        if (
            prefix_at
            and msg.is_group
            and msg.channel == "wechat4"
            and msg.sender_id
            and msg.sender_id != "未知"
            and not messages[0].lstrip().startswith("@")
        ):
            messages[0] = f"@{msg.sender_id} {messages[0]}"
        try:
            deliver(self.channel, msg.chat_id, msg.is_group, messages, self.send_options)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("发送回复失败: %s", e)
            record_event(
                "send_failed", msg_id=msg.msg_id, channel=msg.channel,
                chat_id=msg.chat_id, sender_id=msg.sender_id, reason=str(e),
            )
            return False

    # ---------- 接话(合并评分后异步回复) ----------

    def _on_chime_batch(
        self,
        chat_id: str,
        batch: list[IncomingMessage],
        context: list[tuple[str, str]],
    ) -> None:
        if not batch or not self.chime_options.active:
            return
        now = time.monotonic()
        proactive_ready = self._proactive_ready(chat_id, now)
        named_batch = [
            (self._member_name(m.sender_id, chat_id), m.text or "") for m in batch
        ]
        named_context = [
            (self._member_name(who, chat_id), text) for who, text in context
        ]
        try:
            scores = self.service.score_chime(named_context, named_batch)
        except (LLMError, ParseError) as e:
            logger.info("接话评分失败: %s", e)
            record_event(
                "chime_error", channel=batch[0].channel, chat_id=chat_id,
                reason=str(e)[:200],
            )
            return

        decision = decide(
            scores, len(batch), self.chime_options, proactive_ready=proactive_ready
        )
        record_event(
            "chime_replied" if decision.reply else "chime_skipped",
            channel=batch[0].channel,
            chat_id=chat_id,
            sender_id=batch[decision.index].sender_id if decision.reply else "",
            reason=decision.reason,
            detail={
                "asked": decision.asked_score,
                "proactive": decision.proactive_score,
                "via": decision.via,
                "index": decision.index,
            },
        )
        if not decision.reply:
            return

        target = batch[decision.index]
        text = strip_mentions(target.text or "")
        if not text:
            return
        name, profile = self._chat_context(target)
        key = target.chat_id or target.sender_id
        reply = self.service.handle_chat(text, name, profile, self._history_for(key))
        if not reply:
            return
        self._remember(key, f"{name}:{text}", reply[0])
        self._send_texts(target, reply)
        if decision.via == "proactive":
            with self._cooldown_lock:
                self._last_proactive[chat_id] = now

    def _proactive_ready(self, chat_id: str, now: float) -> bool:
        cooldown = self.chime_options.cooldown_seconds
        if cooldown <= 0:
            return True
        with self._cooldown_lock:
            last = self._last_proactive.get(chat_id)
        return last is None or now - last >= cooldown

    def _member_name(self, sender_id: str, chat_id: str) -> str:
        try:
            return self.channel.get_member_name(sender_id, chat_id) or sender_id
        except Exception:  # noqa: BLE001 - 名字只用于提示词,失败回退 id
            return sender_id

    def _chat_context(self, msg: IncomingMessage) -> tuple[str, str]:
        """取聊天所需的名字与跑者档案摘要。"""
        with session_scope() as s:
            member = self.service.ensure_member(
                s, msg.sender_id, msg.chat_id if msg.is_group else None
            )
            p = stats.runner_profile(s, member.id, today_tz())
            profile = stats.profile_summary(p) if p["total_count"] else ""
            name = member.name or member.user_id
        return name, profile

    def _history_for(self, key: str) -> list[tuple[str, str]]:
        return list(self._history.setdefault(key, deque(maxlen=8)))

    def _remember(self, key: str, user_text: str, reply: str) -> None:
        history = self._history.setdefault(key, deque(maxlen=8))
        history.append(("user", user_text))
        history.append(("assistant", reply))

    @staticmethod
    def _mark_processed(msg_id: str) -> bool:
        if not msg_id:
            return True  # 无 id 的消息无法去重,照常处理
        try:
            with session_scope() as s:
                s.add(ProcessedMsg(msg_id=msg_id))
            return True
        except IntegrityError:
            return False

    # ---------- 路由 ----------

    def route(self, msg: IncomingMessage) -> list[str]:
        if msg.msg_type == IMAGE:
            return self.service.handle_image_checkin(
                msg.chat_id if msg.is_group else None,
                msg.sender_id,
                msg.msg_id,
                msg.image_ref or "",
            )
        if msg.msg_type != TEXT or not msg.text:
            return []  # event 等类型静默忽略

        text = strip_mentions(msg.text)
        if not text:
            return []

        group_chat_id = msg.chat_id if msg.is_group else None

        # 修改 / 删除打卡记录
        if re.match(r"^(修改|改|更新)", text):
            payload = re.sub(r"^(修改|改|更新)\s*", "", text).strip()
            if not payload:
                return ["想改哪条?在「修改」后面写清新数据,比如:修改 6公里"]
            return self.service.handle_update_checkin(
                group_chat_id, msg.sender_id, msg.msg_id, payload
            )
        if re.match(r"^(删除|撤销)", text):
            payload = re.sub(r"^(删除|撤销)\s*", "", text).strip()
            return self.service.handle_delete_checkin(
                group_chat_id, msg.sender_id, msg.msg_id, payload
            )

        # 文字打卡已关闭:只支持直接发送运动截图
        for kw in CHECKIN_KEYWORDS:
            if text == kw or text.startswith(kw):
                return [
                    "现在打卡只认运动 App 截图啦,直接发截图就行,不用 @我喵\n"
                    "识别错了可以改:修改 6公里\n"
                    "想删记录:删除 / 删除 昨天"
                ]

        # 统计
        if re.match(r"^(统计|我的统计|个人统计|我的数据|数据)$", text):
            return self._personal_stats(msg)

        # 排行榜
        if re.match(r"^(排行|排名|排行榜|榜单)", text):
            return self._leaderboard(msg, text)

        # 连续天数
        if re.match(r"^(连续|连续打卡|streak)$", text, re.I):
            return self._streak(msg)

        # 帮助
        if text in ("帮助", "help", "?", "？"):
            return [replies.HELP_TEXT]

        # 月度小结
        if re.match(r"^(月报|月度|月度小结)", text):
            return self._monthly(msg, text)

        # 跑者档案
        if re.match(r"^(档案|我的档案|跑者档案)$", text):
            return self._runner_profile(msg)

        # 被 @ 的闲聊:带上跑者档案,让训练计划贴合他的距离
        name, profile = self._chat_context(msg)
        key = msg.chat_id or msg.sender_id
        history = self._history_for(key)
        chat_reply = self.service.handle_chat(text, name, profile, history)
        if chat_reply:
            self._remember(key, f"{name}:{text}", chat_reply[0])
        return chat_reply or [replies.UNKNOWN_TEXT]

    # ---------- 具体命令 ----------

    def _personal_stats(self, msg: IncomingMessage) -> list[str]:
        group_chat_id = msg.chat_id if msg.is_group else None
        with session_scope() as s:
            member = self.service.ensure_member(s, msg.sender_id, group_chat_id)
            data = stats.personal_stats(s, member.id, today_tz())
            current, longest = stats.streak(s, member.id, today_tz())
        name = member.name or member.user_id
        return [replies.render_personal_stats(name, data, current, longest)]

    def _leaderboard(self, msg: IncomingMessage, text: str) -> list[str]:
        today = today_tz()
        label, since, until = "本周", today - timedelta(days=today.weekday()), None
        if "上周" in text:
            label = "上周"
            since = today - timedelta(days=today.weekday() + 7)
            until = since + timedelta(days=7)
        elif "上月" in text:
            label = "上月"
            since = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
            until = today.replace(day=1)
        elif "本月" in text:
            label, since = "本月", today.replace(day=1)
        elif "总" in text or "全部" in text:
            label, since = "总", None
        with session_scope() as s:
            group_id = self._group_id(s, msg)
            rows = stats.leaderboard(s, group_id, since, until)
            member = self.service.ensure_member(
                s, msg.sender_id, msg.chat_id if msg.is_group else None
            )
            my_name = member.name or member.user_id
        return [replies.render_leaderboard(label, rows, my_name)]

    def _streak(self, msg: IncomingMessage) -> list[str]:
        with session_scope() as s:
            member = self.service.ensure_member(
                s, msg.sender_id, msg.chat_id if msg.is_group else None
            )
            current, longest = stats.streak(s, member.id, today_tz())
        return [replies.render_streak(member.name or member.user_id, current, longest)]

    def _monthly(self, msg: IncomingMessage, text: str) -> list[str]:
        today = today_tz()
        month_start = today.replace(day=1)
        until = today + timedelta(days=1)
        if "上月" in text or "上个月" in text:
            month_start = (month_start - timedelta(days=1)).replace(day=1)
            until = today.replace(day=1)
        label = f"{month_start.year}年{month_start.month}月"
        with session_scope() as s:
            group_id = self._group_id(s, msg)
            report = stats.monthly_summary(s, group_id, month_start, until)
        return [replies.render_monthly_summary(label, report)]

    def _runner_profile(self, msg: IncomingMessage) -> list[str]:
        with session_scope() as s:
            member = self.service.ensure_member(
                s, msg.sender_id, msg.chat_id if msg.is_group else None
            )
            profile = stats.runner_profile(s, member.id, today_tz())
            name = member.name or member.user_id
        return [replies.render_runner_profile(name, profile)]

    def _group_id(self, s, msg: IncomingMessage) -> Optional[int]:
        if msg.is_group and msg.chat_id:
            return self.service.ensure_group(s, msg.chat_id)
        return None
