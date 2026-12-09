"""随机复读(参考 Diana「随机复读」)。

不同群友连续发送相同纯文字时,机器人随机原样跟一句。规则:
- 不调用模型;不参与 @、指令、媒体或机器人消息;复读内容不超过 REPEAT_MAX_CHARS;
- 参与人数达到 REPEAT_MIN_PARTICIPANTS 后才进入随机判定,之后每条新消息仍按概率判断;
- 冷却 -1:同一轮只跟一次(换内容后重新计数);0:不冷却;正数:两次复读最短间隔(秒)。
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from run_bot.config import Settings, settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RepeatOptions:
    enabled: bool = False
    min_participants: int = 3
    probability_percent: int = 30
    cooldown_seconds: int = -1
    max_chars: int = 500

    @classmethod
    def from_settings(cls, s: Settings = settings) -> "RepeatOptions":
        return cls(
            enabled=s.repeat_enabled,
            min_participants=max(2, s.repeat_min_participants),
            probability_percent=min(100, max(0, s.repeat_probability_percent)),
            cooldown_seconds=s.repeat_cooldown_seconds,
            max_chars=max(1, s.repeat_max_chars),
        )


@dataclass
class _Round:
    text: str
    senders: set[str] = field(default_factory=set)
    repeated: bool = False


class RepeatTracker:
    """按群维护「当前一轮相同文字」的状态;observe 返回本轮是否该复读。"""

    def __init__(
        self,
        options: Optional[RepeatOptions] = None,
        *,
        rng: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.options = options or RepeatOptions()
        self._rng = rng
        self._clock = clock
        self._rounds: dict[str, _Round] = {}
        self._last_repeat_at: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        return self.options.enabled

    def eligible(self, text: str) -> bool:
        text = (text or "").strip()
        return self.enabled and 0 < len(text) <= self.options.max_chars

    def observe(
        self, chat_id: str, sender_id: str, text: str, now: Optional[float] = None
    ) -> bool:
        """记录一条纯文字消息;返回 True 表示应立即原样复读。"""
        text = (text or "").strip()
        if not self.eligible(text):
            return False
        now = self._clock() if now is None else now

        state = self._rounds.get(chat_id)
        if state is None or state.text != text:
            state = _Round(text=text)
            self._rounds[chat_id] = state
        state.senders.add(sender_id)

        if len(state.senders) < self.options.min_participants:
            return False

        cooldown = self.options.cooldown_seconds
        if cooldown == -1 and state.repeated:
            return False
        last = self._last_repeat_at.get(chat_id)
        if cooldown > 0 and last is not None and now - last < cooldown:
            return False
        if self._rng() * 100 >= self.options.probability_percent:
            return False

        state.repeated = True
        self._last_repeat_at[chat_id] = now
        logger.info("随机复读触发 chat=%s 内容=%r", chat_id, text[:30])
        return True
