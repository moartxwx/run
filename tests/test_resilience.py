"""消息处理失败:整轮重试、兜底提示、释放幂等标记。"""

from sqlalchemy import select

from run_bot.bot import replies
from run_bot.bot.commands import Bot
from run_bot.channel.base import TEXT, IncomingMessage
from run_bot.config import settings
from run_bot.core.models import ProcessedMsg
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM


def _msg(msg_id: str = "m1") -> IncomingMessage:
    return IncomingMessage(
        channel="fake", msg_id=msg_id, chat_id="g1", sender_id="u1",
        is_group=True, msg_type=TEXT, text="帮助",
    )


def _bot(monkeypatch, attempts: int = 3) -> tuple[Bot, FakeChannel]:
    monkeypatch.setattr(settings, "message_max_attempts", attempts)
    monkeypatch.setattr(settings, "message_retry_backoff_ms", 0)
    channel = FakeChannel()
    llm = FakeLLM()
    return Bot(channel, CheckInService(channel=channel, llm=llm)), channel


def test_retry_then_success(db_env, monkeypatch):
    bot, channel = _bot(monkeypatch)
    calls = {"n": 0}

    def prepare(msg):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
        return msg, ["ok"]

    bot._prepare = prepare
    bot.handle(_msg())
    assert calls["n"] == 3
    assert channel.sent == [("g1", "ok", True)]


def test_final_failure_sends_error_and_releases_mark(db_env, monkeypatch):
    bot, channel = _bot(monkeypatch)

    def fail(msg):
        raise RuntimeError("boom")

    bot._prepare = fail
    bot.handle(_msg("fail1"))
    assert channel.sent == [("g1", replies.ERROR_TEXT, True)]
    with db_env.session_scope() as s:
        row = s.execute(
            select(ProcessedMsg).where(ProcessedMsg.msg_id == "fail1")
        ).scalar_one_or_none()
    assert row is None, "失败后应释放幂等标记"

    # 同一条消息可以重放
    bot._prepare = lambda msg: (msg, ["ok"])
    bot.handle(_msg("fail1"))
    assert channel.sent[-1] == ("g1", "ok", True)
