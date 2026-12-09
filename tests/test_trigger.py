"""触发词(Diana §1):分词、三档匹配、Bot 闸门集成。"""

from run_bot.bot.commands import Bot
from run_bot.bot.trigger import (
    TriggerMatcher,
    TriggerOptions,
    parse_trigger_words,
    strip_trigger,
)
from run_bot.channel.base import TEXT, IncomingMessage
from run_bot.config import settings
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM


def _matcher(words: str, mode: str = "smart") -> TriggerMatcher:
    return TriggerMatcher(
        TriggerOptions(words=parse_trigger_words(words), match=mode)
    )


def _msg(text: str, mentioned: bool = False, user: str = "u1", msg_id: str = "m1"):
    return IncomingMessage(
        channel="fake", msg_id=msg_id, chat_id="g1", sender_id=user,
        is_group=True, msg_type=TEXT, text=text, mentioned=mentioned,
    )


# ---------- 分词 ----------

def test_parse_words_separators_and_quotes():
    assert parse_trigger_words("哈基米、助教,hey；小助手") == (
        "哈基米", "助教", "hey", "小助手",
    )
    assert parse_trigger_words('"Hey 哈基米" 助教') == ("Hey 哈基米", "助教")
    assert parse_trigger_words("哈基米 哈基米") == ("哈基米",)
    assert parse_trigger_words("") == ()


# ---------- 三档匹配 ----------

def test_loose_matches_anywhere_even_quoted():
    matcher = _matcher("哈基米", "loose")
    assert matcher.find("「哈基米」这名字挺好听") is not None
    assert matcher.find("今天哈基米陪你跑") is not None


def test_strict_requires_edge_position():
    matcher = _matcher("哈基米", "strict")
    assert matcher.find("哈基米今天跑吗") is not None    # 句首
    assert matcher.find("今天跑吗 哈基米!") is not None  # 句尾
    assert matcher.find("今天哈基米跑吗") is None        # 句中


def test_smart_excludes_narrative_mentions():
    matcher = _matcher("哈基米", "smart")
    assert matcher.find("「哈基米」这名字挺好听") is None
    assert matcher.find("哈基米这名字挺好听") is None
    assert matcher.find("有人叫哈基米吗") is None
    assert matcher.find("哈基米 今天跑什么") is not None
    assert matcher.find("今天让哈基米看看课表") is not None


def test_strip_trigger_leaves_payload():
    matcher = _matcher("哈基米", "smart")
    hit = matcher.find("哈基米,统计")
    assert hit is not None
    assert strip_trigger("哈基米,统计", hit) == "统计"


def test_disabled_when_no_words():
    assert _matcher("").find("哈基米") is None


# ---------- Bot 闸门 ----------

def _bot(db_env, monkeypatch, **settings_patch) -> tuple[Bot, FakeChannel, FakeLLM]:
    for key, value in settings_patch.items():
        monkeypatch.setattr(settings, key, value)
    channel = FakeChannel()
    llm = FakeLLM()
    return Bot(channel, CheckInService(channel=channel, llm=llm)), channel, llm


def test_trigger_word_routes_command(db_env, monkeypatch):
    bot, channel, _ = _bot(
        db_env, monkeypatch, trigger_words="哈基米", trigger_match="smart"
    )
    bot.handle(_msg("哈基米 统计", msg_id="t1"))
    assert channel.sent and "跑步统计" in channel.sent[0][1]


def test_untriggered_group_message_is_ignored(db_env, monkeypatch):
    bot, channel, _ = _bot(
        db_env, monkeypatch, trigger_words="哈基米", trigger_match="smart"
    )
    bot.handle(_msg("今天天气不错", msg_id="t2"))
    assert channel.sent == []


def test_narrative_mention_does_not_trigger(db_env, monkeypatch):
    bot, channel, _ = _bot(
        db_env, monkeypatch, trigger_words="哈基米", trigger_match="smart"
    )
    bot.handle(_msg("「哈基米」这名字挺好听", msg_id="t3"))
    assert channel.sent == []
