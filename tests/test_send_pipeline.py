"""发送管线:过滤正则、分条、限长、间隔、重试(Bot 集成)。"""

from __future__ import annotations

import pytest

from run_bot.bot.commands import Bot
from run_bot.bot.send import (
    SendOptions,
    deliver,
    parse_rules,
    plan_messages,
)
from run_bot.channel.base import TEXT, IncomingMessage
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM


class FlakyChannel(FakeChannel):
    """前 fail_times 次发送抛异常,之后成功。"""

    def __init__(self, fail_times: int = 0):
        super().__init__()
        self.fail_times = fail_times
        self.attempts = 0

    def send_text(self, chat_id: str, text: str, is_group: bool) -> None:
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise RuntimeError("模拟发送失败")
        super().send_text(chat_id, text, is_group)


class Recorder:
    """记录 sleep 调用的秒数。"""

    def __init__(self):
        self.sleeps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)


# ---------- 默认行为 ----------

def test_default_merges_into_single_message():
    out = plan_messages(["第一段\n第二行", "第二段"], SendOptions())
    assert out == ["第一段\n第二行\n\n第二段"]


def test_parse_rules_skips_blank_and_comments():
    raw = "^【调试】.*$\n\n# 注释行\n^\\[\\[.*\\]\\]$"
    assert parse_rules(raw) == ("^【调试】.*$", "^\\[\\[.*\\]\\]$")


# ---------- 过滤正则 ----------

def test_filter_removes_matched_content():
    opts = SendOptions(filter_regexes=("^【调试】.*$",))
    assert plan_messages(["【调试】内部信息\n正文"], opts) == ["正文"]


def test_filter_all_removed_means_no_send():
    opts = SendOptions(filter_regexes=("^.*$",))
    assert plan_messages(["会被删光"], opts) == []


def test_invalid_filter_regex_is_ignored():
    opts = SendOptions(filter_regexes=("([",))
    assert plan_messages(["正常回复"], opts) == ["正常回复"]


# ---------- 换行分条 ----------

def test_split_by_newline_when_multi_enabled():
    opts = SendOptions(allow_multi=True, split_by_newline=True)
    out = plan_messages(["第一行\n第二行\n第三行"], opts)
    assert out == ["第一行", "第二行", "第三行"]


def test_newline_split_over_three_pieces_falls_back():
    opts = SendOptions(allow_multi=True, split_by_newline=True)
    text = "一\n二\n三\n四"
    assert plan_messages([text], opts) == [text]


def test_newline_split_requires_multi():
    opts = SendOptions(split_by_newline=True)  # allow_multi 默认关
    assert plan_messages(["一\n二"], opts) == ["一\n二"]


def test_list_block_is_not_split():
    opts = SendOptions(allow_multi=True, split_by_newline=True)
    text = "今日汇总\n- a 5km\n- b 6km\n- c 7km"
    assert plan_messages([text], opts) == ["今日汇总", "- a 5km\n- b 6km\n- c 7km"]


def test_code_block_is_not_split():
    opts = SendOptions(allow_multi=True, split_by_newline=True)
    text = "看代码\n```\na=1\nb=2\n```\n完"
    assert plan_messages([text], opts) == ["看代码", "```\na=1\nb=2\n```", "完"]


# ---------- 分条正则 ----------

def test_split_regex_splits_at_match():
    opts = SendOptions(allow_multi=True, split_regexes=(r"^---$",))
    out = plan_messages(["第一部分\n---\n第二部分"], opts)
    assert out == ["第一部分", "第二部分"]


def test_split_regex_capture_group_not_leaked():
    opts = SendOptions(allow_multi=True, split_regexes=(r"(^---$)",))
    out = plan_messages(["第一部分\n---\n第二部分"], opts)
    assert out == ["第一部分", "第二部分"]


# ---------- 段落换行 ----------

def test_paragraph_breaks_coalesced_when_disabled():
    opts = SendOptions(keep_paragraph_breaks=False)
    assert plan_messages(["第一行\n第二行"], opts) == ["第一行第二行"]


def test_coalesce_keeps_list_block_lines():
    opts = SendOptions(allow_multi=True, split_by_newline=True, keep_paragraph_breaks=False)
    out = plan_messages(["标题\n- a\n- b"], opts)
    assert out == ["标题", "- a\n- b"]


# ---------- 限长 ----------

def test_truncate_in_single_mode():
    opts = SendOptions(single_max_chars=10)
    out = plan_messages(["一二三四五六七八九十超过十个字"], opts)
    assert len(out) == 1 and len(out[0]) == 10


def test_chunk_in_multi_mode():
    opts = SendOptions(allow_multi=True, single_max_chars=10)
    out = plan_messages(["一二三四五六七八九十" * 2 + "五"], opts)
    assert all(len(m) <= 10 for m in out)
    assert "".join(out) == "一二三四五六七八九十" * 2 + "五"


# ---------- 发送间隔与打字延时 ----------

def test_deliver_interval_between_messages():
    channel = FakeChannel()
    rec = Recorder()
    opts = SendOptions(allow_multi=True, segment_interval_ms=1200)
    sent = deliver(channel, "c", True, ["一", "二", "三"], opts, sleep=rec)
    assert sent == 3
    assert rec.sleeps == [1.2, 1.2]
    assert [t for _, t, _ in channel.sent] == ["一", "二", "三"]


def test_deliver_typing_delay_uses_next_message_length():
    channel = FakeChannel()
    rec = Recorder()
    opts = SendOptions(
        allow_multi=True, segment_interval_ms=500,
        simulate_typing=True, typing_ms_per_char=100,
    )
    deliver(channel, "c", True, ["短", "长" * 30], opts, sleep=rec)
    assert rec.sleeps == [3.0]  # max(0.5s, 30 字 × 100ms)


# ---------- 失败重试 ----------

def test_send_retries_then_succeeds():
    channel = FlakyChannel(fail_times=2)
    rec = Recorder()
    opts = SendOptions(max_attempts=3, retry_backoff_ms=500)
    deliver(channel, "c", True, ["你好"], opts, sleep=rec)
    assert channel.attempts == 3
    assert channel.sent == [("c", "你好", True)]
    assert rec.sleeps == [0.5, 0.5]


def test_send_raises_after_retries_exhausted():
    channel = FlakyChannel(fail_times=99)
    opts = SendOptions(max_attempts=3, retry_backoff_ms=10)
    with pytest.raises(RuntimeError):
        deliver(channel, "c", True, ["你好"], opts, sleep=Recorder())
    assert channel.attempts == 3
    assert channel.sent == []


# ---------- Bot 集成 ----------

def _bot(db_env, options: SendOptions | None = None) -> tuple[Bot, FakeChannel]:
    channel = FakeChannel()
    bot = Bot(channel, CheckInService(channel=channel, llm=FakeLLM()), send_options=options)
    return bot, channel


def _msg(chat: str = "群", sender: str = "张三", channel: str = "wechat4") -> IncomingMessage:
    return IncomingMessage(
        channel=channel, msg_id="m1", chat_id=chat, sender_id=sender,
        is_group=True, msg_type=TEXT, text="hi",
    )


def test_bot_sends_multiple_messages_and_mentions_first(db_env):
    bot, channel = _bot(
        db_env, SendOptions(allow_multi=True, split_by_newline=True, segment_interval_ms=0)
    )
    bot.route = lambda msg: ["第一行\n第二行"]
    bot.handle(_msg())
    assert len(channel.sent) == 2
    assert channel.sent[0][1] == "@张三 第一行"
    assert channel.sent[1][1] == "第二行"


def test_bot_filtered_out_reply_is_not_sent(db_env):
    bot, channel = _bot(db_env, SendOptions(filter_regexes=("^.*$",)))
    bot.route = lambda msg: ["测试回复"]
    bot.handle(_msg())
    assert channel.sent == []


def test_bot_default_still_single_message(db_env):
    bot, channel = _bot(db_env)
    bot.route = lambda msg: ["a\nb", "c"]
    bot.handle(_msg(channel="fake", sender="user1"))
    assert len(channel.sent) == 1
    assert channel.sent[0][1] == "a\nb\n\nc"
