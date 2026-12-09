"""接话(Diana §2):档位解析、判定、合并缓冲、Bot 集成。"""

from run_bot.bot.chime import (
    ChimeBuffer,
    ChimeOptions,
    decide,
    parse_proactive_threshold,
    parse_trigger_mode,
)
from run_bot.bot.commands import Bot
from run_bot.channel.base import TEXT, IncomingMessage
from run_bot.config import settings
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM


def _msg(
    text: str, user: str = "u1", msg_id: str = "m1",
    chat: str = "g1", quoted: bool = False,
):
    return IncomingMessage(
        channel="fake", msg_id=msg_id, chat_id=chat, sender_id=user,
        is_group=True, msg_type=TEXT, text=text, mentioned=False, quoted=quoted,
    )


# ---------- 档位与判定 ----------

def test_parse_proactive_levels():
    assert parse_proactive_threshold("off") is None
    assert parse_proactive_threshold("occasional") == 0.70
    assert parse_proactive_threshold("很少插话") == 0.90
    assert parse_proactive_threshold("0.42") == 0.42
    assert parse_proactive_threshold("unknown") is None


def test_parse_trigger_mode():
    assert parse_trigger_mode("smart") == "smart"
    assert parse_trigger_mode("规则触发") == "rule"
    assert parse_trigger_mode("normal") == "normal"
    assert parse_trigger_mode("bogus") == "smart"


def test_decide_question_channel():
    opts = ChimeOptions(answer_questions=True)
    d = decide(
        {"reply_index": 0, "asked_score": 0.8, "proactive_score": 0.1},
        batch_size=2, options=opts,
    )
    assert d.reply and d.index == 0 and d.via == "question"


def test_decide_proactive_channel_and_threshold():
    opts = ChimeOptions(proactive_threshold=0.70)
    d = decide(
        {"reply_index": 1, "asked_score": 0.0, "proactive_score": 0.8},
        batch_size=2, options=opts,
    )
    assert d.reply and d.index == 1 and d.via == "proactive"
    d2 = decide(
        {"reply_index": 1, "asked_score": 0.0, "proactive_score": 0.5},
        batch_size=2, options=opts,
    )
    assert not d2.reply


def test_decide_proactive_cooldown_blocks_only_proactive():
    opts = ChimeOptions(answer_questions=True, proactive_threshold=0.70)
    scores = {"reply_index": 0, "asked_score": 0.0, "proactive_score": 0.9}
    assert not decide(scores, 1, opts, proactive_ready=False).reply
    asked = {"reply_index": 0, "asked_score": 0.9, "proactive_score": 0.9}
    assert decide(asked, 1, opts, proactive_ready=False).reply


def test_decide_explicit_minus_one_means_no_reply():
    opts = ChimeOptions(answer_questions=True)
    d = decide(
        {"reply_index": -1, "asked_score": 0.9, "proactive_score": 0.0},
        batch_size=3, options=opts,
    )
    assert not d.reply


def test_decide_out_of_range_index_is_no_reply():
    opts = ChimeOptions(answer_questions=True)
    d = decide(
        {"reply_index": 5, "asked_score": 0.9, "proactive_score": 0.0},
        batch_size=3, options=opts,
    )
    assert not d.reply


def test_decide_missing_index_defaults_to_last():
    opts = ChimeOptions(answer_questions=True)
    d = decide(
        {"asked_score": 0.9, "proactive_score": 0.0},
        batch_size=3, options=opts,
    )
    assert d.reply and d.index == 2


# ---------- 合并缓冲 ----------

def test_buffer_merges_until_wait_deadline():
    clock = {"now": 100.0}
    batches: list = []
    buffer = ChimeBuffer(
        lambda chat, batch, context: batches.append((chat, batch, context)),
        wait_seconds=3.0, max_batch=20, clock=lambda: clock["now"],
    )
    buffer.add(_msg("第一条", msg_id="c1"))
    clock["now"] = 101.0
    buffer.add(_msg("第二条", user="u2", msg_id="c2"))

    assert buffer.flush_due(102.9) == 0     # 还没到 3 秒
    assert buffer.flush_due(103.0) == 1     # 从最早一条算起等满
    chat, batch, context = batches[0]
    assert chat == "g1"
    assert [m.msg_id for m in batch] == ["c1", "c2"]
    assert context == []


def test_buffer_flushes_immediately_when_full():
    batches: list = []
    buffer = ChimeBuffer(
        lambda chat, batch, context: batches.append((chat, batch, context)),
        wait_seconds=30.0, max_batch=2,
    )
    buffer.add(_msg("一", msg_id="c1"))
    buffer.add(_msg("二", user="u2", msg_id="c2"))
    assert buffer.flush_due() == 1
    assert len(batches[0][1]) == 2


def test_buffer_urgent_message_flushes_immediately():
    batches: list = []
    buffer = ChimeBuffer(
        lambda chat, batch, context: batches.append((chat, batch, context)),
        wait_seconds=30.0, max_batch=20,
    )
    buffer.add(_msg("引用了别人", msg_id="u1"), urgent=True)
    assert buffer.flush_due() == 1
    assert batches[0][1][0].msg_id == "u1"


def test_buffer_keeps_recent_context():
    clock = {"now": 0.0}
    batches: list = []
    buffer = ChimeBuffer(
        lambda chat, batch, context: batches.append((chat, batch, context)),
        wait_seconds=1.0, max_batch=20, clock=lambda: clock["now"],
    )
    buffer.add(_msg("上一条", msg_id="c1"))
    buffer.flush_due(1.0)
    clock["now"] = 2.0
    buffer.add(_msg("这一条", user="u2", msg_id="c2"))
    buffer.flush_due(3.0)
    assert batches[1][1][0].msg_id == "c2"
    assert batches[1][2] == [("u1", "上一条")]


# ---------- Bot 集成 ----------

def _bot_with_buffer(db_env, monkeypatch, **settings_patch):
    for key, value in settings_patch.items():
        monkeypatch.setattr(settings, key, value)
    channel = FakeChannel()
    llm = FakeLLM()
    bot = Bot(channel, CheckInService(channel=channel, llm=llm))
    # 测试用同步缓冲:不启后台线程,手动 flush
    gate = ChimeBuffer(bot._on_chime_batch, wait_seconds=0.0, max_batch=20)
    bot._chime_buffer = gate
    return bot, channel, llm, gate


def test_question_channel_replies(db_env, monkeypatch):
    bot, channel, llm, gate = _bot_with_buffer(
        db_env, monkeypatch,
        chime_answer_questions=True, chime_proactive_level="off",
    )
    llm.chime_result = {
        "reply_index": 0, "asked_score": 0.9,
        "proactive_score": 0.0, "reason": "在问助教",
    }
    bot.handle(_msg("助教在吗", msg_id="ch1"))
    assert gate.flush_due() == 1
    assert channel.sent and channel.sent[0][1] == llm.chat_result
    # 评分调用带上了最近的群消息
    assert llm.last_chime_batch[0][1] == "助教在吗"


def test_below_threshold_does_not_reply(db_env, monkeypatch):
    bot, channel, llm, gate = _bot_with_buffer(
        db_env, monkeypatch,
        chime_answer_questions=False, chime_proactive_level="occasional",
    )
    llm.chime_result = {
        "reply_index": 0, "asked_score": 0.0,
        "proactive_score": 0.5, "reason": "聊得正热",
    }
    bot.handle(_msg("今天跑了十公里", msg_id="ch2"))
    assert gate.flush_due() == 1
    assert channel.sent == []


def test_proactive_chime_respects_cooldown(db_env, monkeypatch):
    bot, channel, llm, gate = _bot_with_buffer(
        db_env, monkeypatch,
        chime_answer_questions=False, chime_proactive_level="occasional",
        chime_cooldown_seconds=3600,
    )
    llm.chime_result = {
        "reply_index": 0, "asked_score": 0.0,
        "proactive_score": 0.8, "reason": "可以补充训练建议",
    }
    bot.handle(_msg("最近怎么练", msg_id="ch3"))
    gate.flush_due()
    assert len(channel.sent) == 1

    bot.handle(_msg("最近怎么练", user="u2", msg_id="ch4"))
    gate.flush_due()
    assert len(channel.sent) == 1, "冷却期内不再主动闲聊"


def test_rule_mode_ignores_unaddressed(db_env):
    channel = FakeChannel()
    llm = FakeLLM()
    bot = Bot(
        channel, CheckInService(channel=channel, llm=llm),
        chime_options=ChimeOptions(trigger_mode="rule", answer_questions=True),
    )
    gate = ChimeBuffer(bot._on_chime_batch, wait_seconds=0.0)
    bot._chime_buffer = gate
    bot.handle(_msg("助教在吗", msg_id="rule1"))
    assert gate.flush_due() == 0
    assert channel.sent == []


def test_normal_mode_replies_to_all_group_text(db_env):
    channel = FakeChannel()
    llm = FakeLLM()
    bot = Bot(
        channel, CheckInService(channel=channel, llm=llm),
        chime_options=ChimeOptions(trigger_mode="normal"),
    )
    bot.handle(_msg("今天天气不错", msg_id="normal1"))
    assert channel.sent and channel.sent[0][1] == llm.chat_result


def test_other_bot_messages_ignored(db_env):
    channel = FakeChannel()
    llm = FakeLLM()
    bot = Bot(
        channel, CheckInService(channel=channel, llm=llm),
        chime_options=ChimeOptions(trigger_mode="normal"),
        other_bot_ids={"bot2"},
    )
    bot.handle(_msg("666", user="bot2", msg_id="bot1"))
    assert channel.sent == []
