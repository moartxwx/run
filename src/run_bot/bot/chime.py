"""接话(参考 Diana「接话」):没人叫它时,要不要开口。

两条独立通道,任一达标就开口:
- 回应提问(CHIME_ANSWER_QUESTIONS):判断别人是不是在跟它说话;
- 主动闲聊(CHIME_PROACTIVE_LEVEL):按档位阈值判断主动插话的意愿。

无人叫它时,期间群消息先攒一会儿(默认 3 秒 / 最多 20 条),合并成一次评分,
省调用;@、私聊等被叫消息不进入这里,由 Bot 立即处理。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, Optional

from run_bot.channel.base import IncomingMessage
from run_bot.config import Settings, settings

logger = logging.getLogger(__name__)

# 主动闲聊档位 → 评分阈值(档位越积极,要求越低;阈值取自 Diana 默认值)
PROACTIVE_LEVELS: dict[str, Optional[float]] = {
    "off": None, "关": None, "关闭": None,
    "rare": 0.90, "很少插话": 0.90,
    "occasional": 0.70, "偶尔接话": 0.70,
    "normal": 0.50, "一般": 0.50,
    "active": 0.30, "积极": 0.30,
    "eager": 0.18, "极积极参与": 0.18,
}


def parse_proactive_threshold(raw: str) -> Optional[float]:
    """档位名 → 阈值;也接受直接填 0~1 的数字;未知值按 off。"""
    value = (raw or "").strip().lower()
    if value in PROACTIVE_LEVELS:
        return PROACTIVE_LEVELS[value]
    try:
        return min(1.0, max(0.0, float(value)))
    except ValueError:
        logger.warning("未知 CHIME_PROACTIVE_LEVEL=%r,按 off 处理", raw)
        return None


# 触发模式:smart 语义判断 / rule 只回应被叫消息 / normal 所有群文字直接回复
_TRIGGER_MODES = {
    "smart": "smart", "语义判断": "smart", "智能": "smart",
    "rule": "rule", "规则触发": "rule", "规则": "rule",
    "normal": "normal", "普通模式": "normal", "普通": "normal",
}


def parse_trigger_mode(raw: str) -> str:
    value = (raw or "").strip().lower()
    mode = _TRIGGER_MODES.get(value)
    if mode is None:
        logger.warning("未知 CHIME_TRIGGER_MODE=%r,按 smart 处理", raw)
        return "smart"
    return mode


@dataclass(frozen=True)
class ChimeOptions:
    answer_questions: bool = False
    proactive_threshold: Optional[float] = None
    question_threshold: float = 0.6
    cooldown_seconds: int = 0
    merge_wait_seconds: float = 3.0
    merge_max: int = 20
    trigger_mode: str = "smart"  # smart / rule / normal

    @property
    def active(self) -> bool:
        """是否需要接话评分(只有 smart 模式会评分)。"""
        return self.trigger_mode == "smart" and (
            self.answer_questions or self.proactive_threshold is not None
        )

    @classmethod
    def from_settings(cls, s: Settings = settings) -> "ChimeOptions":
        return cls(
            answer_questions=s.chime_answer_questions,
            proactive_threshold=parse_proactive_threshold(s.chime_proactive_level),
            question_threshold=min(1.0, max(0.0, s.chime_question_threshold)),
            cooldown_seconds=max(0, s.chime_cooldown_seconds),
            merge_wait_seconds=max(0.0, s.chime_merge_wait_seconds),
            merge_max=max(1, s.chime_merge_max),
            trigger_mode=parse_trigger_mode(s.chime_trigger_mode),
        )


@dataclass(frozen=True)
class ChimeDecision:
    reply: bool
    index: int = -1          # 回批量里的第几条,-1 不回
    via: str = ""            # question / proactive
    score: float = 0.0       # 命中的那条通道的分数
    asked_score: float = 0.0
    proactive_score: float = 0.0
    reason: str = ""


def _score(value) -> float:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def decide(
    scores: dict,
    batch_size: int,
    options: ChimeOptions,
    *,
    proactive_ready: bool = True,
) -> ChimeDecision:
    """把模型评分翻译成「回不回、回哪条」。

    reply_index 缺省时默认回最后一条;模型明确给 -1 或越界则不回。
    proactive_ready=False 表示主动闲聊还在冷却,只保留回应提问通道。
    """
    asked = _score(scores.get("asked_score"))
    proactive = _score(scores.get("proactive_score"))
    reason = str(scores.get("reason") or "")[:200]

    via = ""
    if options.answer_questions and asked >= options.question_threshold:
        via = "question"
    elif (
        options.proactive_threshold is not None
        and proactive_ready
        and proactive >= options.proactive_threshold
    ):
        via = "proactive"

    index = -1
    raw_index = scores.get("reply_index", None)
    if raw_index is None:
        index = batch_size - 1 if via and batch_size > 0 else -1
    else:
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            index = -1
        if not 0 <= index < batch_size:
            index = -1

    if not via:
        index = -1
    return ChimeDecision(
        reply=index >= 0,
        index=index,
        via=via if index >= 0 else "",
        score=asked if via == "question" else proactive,
        asked_score=asked,
        proactive_score=proactive,
        reason=reason,
    )


BatchHandler = Callable[[str, list[IncomingMessage], list[tuple[str, str]]], None]


class ChimeBuffer:
    """按会话合并未叫它的消息:从最早一条起等 wait_seconds,攒满 max_batch 立即评分。

    on_batch(chat_id, 本批消息, 本批之前的最近上下文)。
    """

    def __init__(
        self,
        on_batch: BatchHandler,
        *,
        wait_seconds: float = 3.0,
        max_batch: int = 20,
        clock: Callable[[], float] = time.monotonic,
        recent_limit: int = 12,
    ) -> None:
        self._on_batch = on_batch
        self._wait = max(0.0, wait_seconds)
        self._max = max(1, max_batch)
        self._clock = clock
        self._recent_limit = max(1, recent_limit)
        self._pending: dict[str, list[IncomingMessage]] = {}
        self._deadlines: dict[str, float] = {}
        self._recent: dict[str, Deque[tuple[str, str]]] = {}
        self._cond = threading.Condition()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    # ---------- 生命周期 ----------

    def start(self) -> None:
        with self._cond:
            if self._thread is not None:
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._worker, name="chime-buffer", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        with self._cond:
            self._running = False
            self._cond.notify_all()

    # ---------- 对外接口 ----------

    def add(self, msg: IncomingMessage, *, urgent: bool = False) -> None:
        """入队一条未叫它的消息;urgent=True(如引用消息)立即评分,不等合并。"""
        now = self._clock()
        with self._cond:
            chat_id = msg.chat_id
            pending = self._pending.setdefault(chat_id, [])
            pending.append(msg)
            self._recent.setdefault(
                chat_id, deque(maxlen=self._recent_limit)
            ).append((msg.sender_id, msg.text or ""))
            if urgent or len(pending) >= self._max:
                self._deadlines[chat_id] = now
            else:
                # 从这批最早一条算起,新消息不延长等待
                self._deadlines.setdefault(chat_id, now + self._wait)
            self._cond.notify_all()

    def flush_due(self, now: Optional[float] = None) -> int:
        """把已到期的批次同步交给 on_batch;返回批次数(测试/关停用)。"""
        due = self._pop_due(self._clock() if now is None else now)
        for chat_id, batch, context in due:
            self._deliver(chat_id, batch, context)
        return len(due)

    # ---------- 内部 ----------

    def _worker(self) -> None:
        while True:
            with self._cond:
                while self._running:
                    now = self._clock()
                    due = self._pop_due_locked(now)
                    if due:
                        break
                    timeout = None
                    if self._deadlines:
                        timeout = max(0.0, min(self._deadlines.values()) - now)
                    self._cond.wait(timeout)
                if not self._running:
                    return
            for chat_id, batch, context in due:
                self._deliver(chat_id, batch, context)

    def _deliver(
        self, chat_id: str, batch: list[IncomingMessage], context: list[tuple[str, str]]
    ) -> None:
        try:
            self._on_batch(chat_id, batch, context)
        except Exception:  # noqa: BLE001 - 单个批次失败不影响后续
            logger.exception("接话批次处理失败 chat=%s", chat_id)

    def _pop_due(self, now: float):
        with self._cond:
            return self._pop_due_locked(now)

    def _pop_due_locked(
        self, now: float
    ) -> list[tuple[str, list[IncomingMessage], list[tuple[str, str]]]]:
        ready = [chat for chat, deadline in self._deadlines.items() if deadline <= now]
        batches: list[tuple[str, list[IncomingMessage], list[tuple[str, str]]]] = []
        for chat_id in ready:
            batch = self._pending.pop(chat_id, [])
            self._deadlines.pop(chat_id, None)
            if not batch:
                continue
            recent = list(self._recent.get(chat_id, ()))
            context = recent[:-len(batch)] if len(recent) >= len(batch) else []
            batches.append((chat_id, batch, context))
        return batches
