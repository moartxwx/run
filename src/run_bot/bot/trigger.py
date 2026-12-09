"""群聊触发词(参考 Diana「接入与触发」)。

- 触发词支持多个,用空格、顿号、逗号、分号分隔;含空格的短语用双引号包住;
- 匹配三档:smart(智能,排除「这名字」这类引述)/ strict(句首或句尾)/ loose(出现即回);
- 群里被 @ 或出现触发词才算「叫到」机器人;私聊不经过触发词。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

from run_bot.channel.base import IncomingMessage
from run_bot.config import Settings, settings

logger = logging.getLogger(__name__)

_SEPARATORS = set(" \t\r\n　、,，;；")
_QUOTE_PAIRS = {"“": "”", "「": "」", "『": "』", "‘": "’", '"': '"', "'": "'"}
_EDGE_CHARS = " \t\r\n　，,。.!！?？:：;；、~～-—_\"'“”「」『』()（）[]【】"
# 「哈基米这名字」「哈基米这个词」= 拿触发词当引子,不算叫它
_NARRATIVE_AFTER = re.compile(
    r"^[\"'”」』]?\s*(?:这|那)(?:个)?\s*(?:名字|称呼|词|外号|两个字|三个字)"
)
_NARRATIVE_BEFORE = re.compile(
    r"(?:叫|叫做|名字叫|外号叫|称作|昵称是|昵称叫)\s*[\"'“「『]?$"
)


@dataclass(frozen=True)
class TriggerHit:
    word: str
    start: int
    end: int


@dataclass(frozen=True)
class TriggerOptions:
    words: tuple[str, ...] = ()
    match: str = "smart"  # smart / strict / loose

    @classmethod
    def from_settings(cls, s: Settings = settings) -> "TriggerOptions":
        mode = (s.trigger_match or "smart").strip().lower()
        mode = {"智能": "smart", "严格": "strict", "宽松": "loose"}.get(mode, mode)
        if mode not in ("smart", "strict", "loose"):
            logger.warning("未知 TRIGGER_MATCH=%r,按 smart 处理", s.trigger_match)
            mode = "smart"
        return cls(words=parse_trigger_words(s.trigger_words), match=mode)

    @property
    def enabled(self) -> bool:
        return bool(self.words)


def parse_trigger_words(raw: str) -> tuple[str, ...]:
    """切分触发词:双引号内保留空格,其余按空格/顿号/逗号/分号切;去重保序。"""
    words: list[str] = []
    buf: list[str] = []
    in_quotes = False

    def flush() -> None:
        word = "".join(buf).strip()
        if word:
            words.append(word)
        buf.clear()

    for ch in raw or "":
        if ch == '"':
            if in_quotes:
                flush()
                in_quotes = False
            else:
                flush()
                in_quotes = True
            continue
        if not in_quotes and ch in _SEPARATORS:
            flush()
            continue
        buf.append(ch)
    flush()

    seen: set[str] = set()
    result: list[str] = []
    for word in words:
        if word not in seen:
            seen.add(word)
            result.append(word)
    return tuple(result)


def _quoted_spans(text: str) -> list[tuple[int, int]]:
    """找出引号包住的区间;未闭合的引号按「到结尾」处理。"""
    spans: list[tuple[int, int]] = []
    stack: list[tuple[str, int]] = []
    for i, ch in enumerate(text):
        if stack and _QUOTE_PAIRS.get(stack[-1][0]) == ch:
            start = stack.pop()[1]
            spans.append((start, i + 1))
        elif ch in _QUOTE_PAIRS:
            stack.append((ch, i))
    for _, start in stack:
        spans.append((start, len(text)))
    return spans


def _is_narrative(text: str, hit: TriggerHit, spans: list[tuple[int, int]]) -> bool:
    """触发词只是被引用/当引子时返回 True(智能档不算叫它)。"""
    if any(start <= hit.start and hit.end <= end for start, end in spans):
        return True
    if _NARRATIVE_AFTER.match(text[hit.end:hit.end + 8]):
        return True
    return bool(_NARRATIVE_BEFORE.search(text[max(0, hit.start - 6):hit.start]))


def _at_edge(text: str, hit: TriggerHit) -> bool:
    """严格档:触发词前面或后面只剩标点/空白(句首或句尾)。"""
    return (
        text[:hit.start].strip(_EDGE_CHARS) == ""
        or text[hit.end:].strip(_EDGE_CHARS) == ""
    )


class TriggerMatcher:
    """按配置找触发词;找不到返回 None。"""

    def __init__(self, options: Optional[TriggerOptions] = None) -> None:
        self.options = options or TriggerOptions()

    @property
    def enabled(self) -> bool:
        return self.options.enabled

    def find(self, text: str) -> Optional[TriggerHit]:
        text = text or ""
        if not text or not self.options.enabled:
            return None
        spans = _quoted_spans(text) if self.options.match == "smart" else []
        for word in self.options.words:
            for match in re.finditer(re.escape(word), text, re.IGNORECASE):
                hit = TriggerHit(word=word, start=match.start(), end=match.end())
                if self.options.match == "strict" and not _at_edge(text, hit):
                    continue
                if (
                    self.options.match == "smart"
                    and _is_narrative(text, hit, spans)
                ):
                    continue
                return hit
        return None


def strip_trigger(text: str, hit: TriggerHit) -> str:
    """去掉触发词及两端标点,得到真正要说的话。"""
    rest = f"{text[:hit.start]} {text[hit.end:]}"
    return rest.strip(_EDGE_CHARS).strip()


def decide_addressed(
    msg: IncomingMessage, matcher: TriggerMatcher
) -> tuple[bool, Optional[TriggerHit]]:
    """是否需要回应这条消息:私聊默认算,群里 @ 或出现触发词才算。"""
    if not msg.is_group:
        return True, None
    if msg.mentioned:
        return True, None
    hit = matcher.find(msg.text or "")
    return hit is not None, hit
