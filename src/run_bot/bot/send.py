"""回复发送管线:过滤、分条、限长、发送间隔与失败重试。

对应参考文档「回复怎么发」(docs/reference-diana-behavior.md 第 4 节):
- 回复过滤正则:发送前删掉匹配内容,整条删光就不发;
- 分条正则 / 换行分条:把一条回复拆成多条消息,须先开「允许多条发送」;
- 单条回复上限:单条模式下超长截断,多条模式下按上限切块;
- 分段发送间隔 + 模拟打字延时:多条之间的停顿;
- 发送失败重试:最多 N 次(含第一次)。

默认行为与旧版一致:允许多条关闭、不拆分,所有回复合并成一条发出。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

from run_bot.config import Settings, settings

logger = logging.getLogger(__name__)

ListRule = tuple[str, ...]
Sleep = Callable[[float], None]

# Markdown 列表行:-, *, +, 1. / 1、/ 1)
_LIST_RE = re.compile(r"^\s*(?:[-*+•]|\d{1,2}[.、)．])\s+")
# 代码围栏 ``` 或 ~~~
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")


@dataclass(frozen=True)
class SendOptions:
    """发送管线开关。字段含义见 .env.example 的 REPLY_* / SEND_* 注释。"""

    allow_multi: bool = False          # 允许多条发送
    split_by_newline: bool = False     # 换行分条(需多条)
    keep_paragraph_breaks: bool = True # 保留普通段落换行
    single_max_chars: int = 3500       # 单条回复上限,<=0 不限
    filter_regexes: ListRule = ()      # 回复过滤正则,每行一条
    split_regexes: ListRule = ()       # 分条正则,每行一条
    segment_interval_ms: int = 1200    # 多条之间最小间隔(毫秒)
    typing_ms_per_char: int = 100      # 模拟打字速度(毫秒/字)
    simulate_typing: bool = False      # 模拟打字延时
    max_attempts: int = 3              # 发送失败重试上限(含第一次)
    retry_backoff_ms: int = 500        # 重试间隔(毫秒)

    @classmethod
    def from_settings(cls, s: Settings = settings) -> "SendOptions":
        return cls(
            allow_multi=s.reply_allow_multi,
            split_by_newline=s.reply_split_by_newline,
            keep_paragraph_breaks=s.reply_keep_paragraph_breaks,
            single_max_chars=s.reply_single_max_chars,
            filter_regexes=parse_rules(s.reply_filter_regexes),
            split_regexes=parse_rules(s.reply_split_regexes),
            segment_interval_ms=max(0, s.reply_segment_interval_ms),
            typing_ms_per_char=max(0, s.reply_typing_ms_per_char),
            simulate_typing=s.reply_simulate_typing,
            max_attempts=max(1, s.send_max_attempts),
            retry_backoff_ms=max(0, s.send_retry_backoff_ms),
        )


# ---------- 规则解析 ----------

def parse_rules(raw: str) -> ListRule:
    """把多行配置切成规则列表:每行一条,空行和 # 开头的注释行忽略。"""
    rules = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            rules.append(line)
    return tuple(rules)


def _compile_all(rules: Iterable[str]) -> list[re.Pattern[str]]:
    compiled = []
    for rule in rules:
        try:
            compiled.append(re.compile(rule, re.MULTILINE))
        except re.error as e:
            logger.warning("忽略无效正则 %r: %s", rule, e)
    return compiled


def apply_filters(text: str, rules: Sequence[str]) -> str:
    """删掉每条规则匹配到的内容;规则按行依次执行。"""
    for pattern in _compile_all(rules):
        text = pattern.sub("", text)
    return text.strip()


def _split_by_rules(text: str, rules: Sequence[str]) -> list[str]:
    """在每条规则匹配到的位置切开,匹配到的分隔内容丢弃。"""
    parts = [text]
    for pattern in _compile_all(rules):
        next_parts: list[str] = []
        for part in parts:
            last = 0
            for match in pattern.finditer(part):
                next_parts.append(part[last:match.start()])
                last = match.end()
            next_parts.append(part[last:])
        parts = next_parts
    return [p.strip() for p in parts if p and p.strip()]


# ---------- 文本切块(换行分条 / 段落合并) ----------

def _is_table_line(stripped: str) -> bool:
    return stripped.startswith("|") or stripped.count("|") >= 2


def parse_blocks(text: str) -> list[tuple[str, str]]:
    """把文本切成 (kind, 内容) 块。

    kind: para(单行普通文本)/ list(连续列表行)/ table(连续表格行)/ code(围栏代码块)。
    列表、表格、代码块内部不拆;普通文本每行一块。
    """
    blocks: list[tuple[str, str]] = []
    pending_kind: str | None = None
    pending: list[str] = []

    def flush() -> None:
        nonlocal pending_kind, pending
        if pending:
            blocks.append((pending_kind or "para", "\n".join(pending)))
        pending_kind, pending = None, []

    in_code = False
    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if in_code:
            pending.append(line)
            if _FENCE_RE.match(stripped):
                flush()
                in_code = False
            continue
        if not stripped:
            flush()
            continue
        if _FENCE_RE.match(stripped):
            flush()
            pending_kind, pending, in_code = "code", [line], True
            continue
        if _LIST_RE.match(line):
            if pending_kind != "list":
                flush()
                pending_kind = "list"
            pending.append(line)
            continue
        if _is_table_line(stripped):
            if pending_kind != "table":
                flush()
                pending_kind = "table"
            pending.append(line)
            continue
        flush()
        blocks.append(("para", line))
    flush()
    return blocks


def _coalesce_paragraphs(blocks: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """关闭「保留普通段落换行」:连续的普通段落合并成一段,其他块不受影响。"""
    merged: list[tuple[str, str]] = []
    for kind, content in blocks:
        if kind == "para" and merged and merged[-1][0] == "para":
            merged[-1] = ("para", merged[-1][1] + content)
        else:
            merged.append((kind, content))
    return merged


def _coalesce_text(text: str) -> str:
    return "\n".join(
        content for _, content in _coalesce_paragraphs(parse_blocks(text))
    )


# ---------- 限长 ----------

def _truncate(text: str, limit: int) -> str:
    if limit > 0 and len(text) > limit:
        logger.info("单条回复超过上限 %d 字(原 %d 字),已截断", limit, len(text))
        return text[:limit].rstrip()
    return text


def _chunk(text: str, limit: int) -> list[str]:
    """把超长文本按上限切块,优先在换行处断,单行超长则硬切。"""
    if limit <= 0 or len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines():
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        while len(line) > limit:
            chunks.append(line[:limit])
            line = line[limit:]
        current = line
    if current:
        chunks.append(current)
    return [c.strip() for c in chunks if c.strip()] or [text[:limit]]


# ---------- 规划与发送 ----------

def plan_messages(texts: Sequence[str], opts: SendOptions) -> list[str]:
    """把待发送的多段回复规划成实际要发的一条或多条消息。"""
    doc = "\n\n".join(t.strip() for t in texts if t and t.strip())
    if not doc:
        return []
    doc = apply_filters(doc, opts.filter_regexes)
    if not doc:
        logger.info("回复被过滤规则删光,不发送")
        return []

    # 未开启多条:始终一条(过滤后超长则截断)
    if not opts.allow_multi:
        if not opts.keep_paragraph_breaks:
            doc = _coalesce_text(doc)
        return [_truncate(doc, opts.single_max_chars)]

    segments = _split_by_rules(doc, opts.split_regexes)
    if not segments:
        logger.info("回复被分条规则切空,不发送")
        return []

    messages: list[str] = []
    for segment in segments:
        if not opts.keep_paragraph_breaks:
            segment = _coalesce_text(segment)
        blocks = parse_blocks(segment)
        if opts.split_by_newline and 1 < len(blocks) <= 3:
            messages.extend(content for _, content in blocks)
        else:
            messages.append(segment)

    messages = [m.strip() for m in messages if m and m.strip()]
    if opts.single_max_chars > 0:
        messages = [chunk for m in messages for chunk in _chunk(m, opts.single_max_chars)]
    return messages


def pause_before(text: str, opts: SendOptions) -> float:
    """发送下一条前的停顿秒数:分段间隔兜底,开启模拟打字时按字数延长。"""
    seconds = opts.segment_interval_ms / 1000.0
    if opts.simulate_typing:
        seconds = max(seconds, len(text) * opts.typing_ms_per_char / 1000.0)
    return seconds


def deliver(
    channel,
    chat_id: str,
    is_group: bool,
    messages: Sequence[str],
    opts: SendOptions,
    *,
    sleep: Sleep = time.sleep,
) -> int:
    """逐条发送;多条之间按配置停顿;每条失败自动重试。返回发送条数。"""
    for index, text in enumerate(messages):
        if index > 0:
            sleep(pause_before(text, opts))
        _send_with_retry(channel, chat_id, text, is_group, opts, sleep)
    return len(messages)


def _send_with_retry(
    channel, chat_id: str, text: str, is_group: bool, opts: SendOptions, sleep: Sleep
) -> None:
    attempts = max(1, opts.max_attempts)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            channel.send_text(chat_id, text, is_group)
            if attempt > 1:
                logger.info("回复第 %d 次尝试发送成功(chat=%s)", attempt, chat_id)
            return
        except Exception as e:  # noqa: BLE001 - 重试后仍失败才向上抛
            last_error = e
            logger.warning(
                "发送失败(第 %d/%d 次,chat=%s): %s", attempt, attempts, chat_id, e
            )
            if attempt < attempts:
                sleep(opts.retry_backoff_ms / 1000.0)
    if last_error is not None:
        raise last_error
