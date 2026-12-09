"""随机复读(Diana §3):参与人数、概率、冷却、Bot 集成。"""

from run_bot.bot.commands import Bot
from run_bot.bot.repeat import RepeatOptions, RepeatTracker
from run_bot.channel.base import TEXT, IncomingMessage
from run_bot.config import settings
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM


def _tracker(
    probability: int = 30,
    cooldown: int = -1,
    rng_value: float = 0.0,
    min_participants: int = 3,
    max_chars: int = 500,
) -> tuple[RepeatTracker, dict]:
    clock = {"now": 0.0}
    tracker = RepeatTracker(
        RepeatOptions(
            enabled=True,
            min_participants=min_participants,
            probability_percent=probability,
            cooldown_seconds=cooldown,
            max_chars=max_chars,
        ),
        rng=lambda: rng_value,
        clock=lambda: clock["now"],
    )
    return tracker, clock


def test_repeat_after_min_participants():
    tracker, _ = _tracker()
    assert tracker.observe("g", "u1", "666") is False
    assert tracker.observe("g", "u2", "666") is False
    assert tracker.observe("g", "u3", "666") is True   # 第 3 人 + 概率命中


def test_same_sender_does_not_count_as_new_participant():
    tracker, _ = _tracker()
    for _ in range(5):
        assert tracker.observe("g", "u1", "666") is False


def test_cooldown_minus_one_only_once_per_round():
    tracker, _ = _tracker()
    tracker.observe("g", "u1", "666")
    tracker.observe("g", "u2", "666")
    assert tracker.observe("g", "u3", "666") is True
    assert tracker.observe("g", "u4", "666") is False  # 同一轮只跟一次
    # 换内容后重新计数
    tracker.observe("g", "u1", "777")
    tracker.observe("g", "u2", "777")
    assert tracker.observe("g", "u3", "777") is True


def test_cooldown_zero_allows_repeat_again():
    tracker, _ = _tracker(cooldown=0)
    for sender in ("u1", "u2", "u3"):
        tracker.observe("g", sender, "666")
    assert tracker.observe("g", "u4", "666") is True


def test_positive_cooldown_respects_interval():
    tracker, clock = _tracker(cooldown=10, probability=100)
    for sender in ("u1", "u2", "u3"):
        tracker.observe("g", sender, "666", now=0.0)
    assert tracker.observe("g", "u4", "666", now=5.0) is False
    assert tracker.observe("g", "u4", "666", now=10.0) is True


def test_probability_zero_never_repeats():
    tracker, _ = _tracker(probability=0)
    for sender in ("u1", "u2", "u3", "u4"):
        assert tracker.observe("g", sender, "666") is False


def test_probability_100_always_repeats():
    tracker, _ = _tracker(probability=100, cooldown=0)
    for sender in ("u1", "u2", "u3"):
        tracker.observe("g", sender, "666")
    assert tracker.observe("g", "u4", "666") is True


def test_too_long_text_not_eligible():
    tracker, _ = _tracker(max_chars=10)
    text = "x" * 11
    for sender in ("u1", "u2", "u3", "u4"):
        assert tracker.observe("g", sender, text) is False


def _msg(
    text: str, user: str, msg_id: str,
    mentioned: bool = False, quoted: bool = False,
):
    return IncomingMessage(
        channel="fake", msg_id=msg_id, chat_id="g1", sender_id=user,
        is_group=True, msg_type=TEXT, text=text,
        mentioned=mentioned, quoted=quoted,
    )


def _bot(db_env, monkeypatch) -> tuple[Bot, FakeChannel, FakeLLM]:
    monkeypatch.setattr(settings, "repeat_enabled", True)
    monkeypatch.setattr(settings, "repeat_probability_percent", 100)
    channel = FakeChannel()
    llm = FakeLLM()
    return Bot(channel, CheckInService(channel=channel, llm=llm)), channel, llm


def test_bot_repeats_exact_text_without_at(db_env, monkeypatch):
    bot, channel, _ = _bot(db_env, monkeypatch)
    bot.handle(_msg("666", "u1", "r1"))
    bot.handle(_msg("666", "u2", "r2"))
    assert channel.sent == []
    bot.handle(_msg("666", "u3", "r3"))
    assert channel.sent == [("g1", "666", True)]


def test_commands_do_not_participate_in_repeat(db_env, monkeypatch):
    bot, channel, _ = _bot(db_env, monkeypatch)
    for i, user in enumerate(("u1", "u2", "u3")):
        bot.handle(_msg("统计", user, f"c{i}"))
    assert channel.sent == []


def test_mentioned_messages_bypass_repeat(db_env, monkeypatch):
    bot, channel, llm = _bot(db_env, monkeypatch)
    for i, user in enumerate(("u1", "u2", "u3")):
        bot.handle(_msg("666", user, f"a{i}", mentioned=True))
    assert len(channel.sent) == 3
    assert all(text == llm.chat_result for _, text, _ in channel.sent)


def test_quoted_messages_do_not_participate_in_repeat(db_env, monkeypatch):
    bot, channel, _ = _bot(db_env, monkeypatch)
    bot.handle(_msg("666", "u1", "q1"))
    bot.handle(_msg("666", "u2", "q2"))
    bot.handle(_msg("666", "u3", "q3", quoted=True))
    assert channel.sent == []          # 引用消息不参与复读
    bot.handle(_msg("666", "u4", "q4"))
    assert channel.sent == [("g1", "666", True)]
