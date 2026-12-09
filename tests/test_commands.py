"""命令路由:帮助、未知消息、打卡前缀、统计/排行/连续、幂等。"""

from run_bot.bot import replies
from run_bot.bot.commands import Bot
from run_bot.channel.base import IMAGE, OTHER, TEXT, IncomingMessage
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM


def _msg(
    text: str,
    user: str = "user1",
    chat: str = "wrG",
    msg_id: str = "m1",
    is_group: bool = True,
) -> IncomingMessage:
    return IncomingMessage(
        channel="fake",
        msg_id=msg_id,
        chat_id=chat if is_group else user,
        sender_id=user,
        is_group=is_group,
        msg_type=TEXT,
        text=text,
    )


def _bot(db_env) -> tuple[Bot, FakeChannel, FakeLLM]:
    channel = FakeChannel()
    llm = FakeLLM()
    service = CheckInService(channel=channel, llm=llm)
    return Bot(channel, service), channel, llm


def test_help(db_env):
    bot, channel, _ = _bot(db_env)
    bot.handle(_msg("帮助"))
    assert channel.sent and channel.sent[0][1] == replies.HELP_TEXT


def test_chat_message_gets_llm_reply(db_env):
    bot, _, llm = _bot(db_env)
    out = bot.route(_msg("今天天气不错"))[0]
    assert out == llm.chat_result


def test_text_checkin_disabled(db_env):
    bot, _, _ = _bot(db_env)
    out = bot.route(_msg("打卡"))[0]
    assert "运动 App 截图" in out
    out2 = bot.route(_msg("打卡 5公里 30分钟"))[0]
    assert "运动 App 截图" in out2


def _image_msg(msg_id: str = "img1", user: str = "user1", chat: str = "wrG") -> IncomingMessage:
    return IncomingMessage(
        channel="fake", msg_id=msg_id, chat_id=chat, sender_id=user,
        is_group=True, msg_type=IMAGE, image_ref="media1",
    )


def test_stats_and_streak_commands(db_env):
    from tests.conftest import make_image

    bot, channel, _ = _bot(db_env)
    channel.media = make_image(seed=3)
    assert "打卡成功" in bot.route(_image_msg())[0]
    stats_reply = bot.route(_msg("统计", msg_id="m2"))[0]
    assert "跑步统计" in stats_reply
    assert "当前连续 1 天" in stats_reply
    streak_reply = bot.route(_msg("连续", msg_id="m3"))[0]
    assert "连续" in streak_reply


def test_leaderboard_command_variants(db_env):
    from tests.conftest import make_image

    bot, channel, _ = _bot(db_env)
    channel.media = make_image(seed=4)
    assert "打卡成功" in bot.route(_image_msg())[0]
    out = bot.route(_msg("排行", msg_id="m2"))[0]
    assert "本周排行榜" in out
    assert "5.02 km" in out
    out_month = bot.route(_msg("排行 本月", msg_id="m3"))[0]
    assert "本月排行榜" in out_month


def test_update_and_delete_checkin(db_env):
    from tests.conftest import make_image

    bot, channel, llm = _bot(db_env)
    channel.media = make_image(seed=5)
    assert "打卡成功" in bot.route(_image_msg())[0]

    llm.text_result = {"distance_km": 6.0, "date": None}
    out = bot.route(_msg("修改 6公里", msg_id="m2"))[0]
    assert "已修改" in out
    assert "6.00 km" in out
    assert "时长" not in out and "配速" not in out

    stats = bot.route(_msg("统计", msg_id="m3"))[0]
    assert "6.00 km" in stats

    out = bot.route(_msg("删除", msg_id="m4"))[0]
    assert "已删除" in out
    stats = bot.route(_msg("统计", msg_id="m5"))[0]
    assert "还没有打卡记录" in stats


def test_image_message_routed_to_service(db_env):
    from tests.conftest import make_image

    bot, channel, _ = _bot(db_env)
    channel.media = make_image(seed=7)
    msg = IncomingMessage(
        channel="fake", msg_id="img1", chat_id="wrG", sender_id="user1",
        is_group=True, msg_type=IMAGE, image_ref="media1",
    )
    out = bot.route(msg)[0]
    assert "打卡成功" in out


def test_other_message_ignored(db_env):
    bot, _, _ = _bot(db_env)
    msg = IncomingMessage(
        channel="fake", msg_id="e1", chat_id="u", sender_id="u",
        is_group=False, msg_type=OTHER,
    )
    assert bot.route(msg) == []


def test_duplicate_message_not_processed_twice(db_env):
    """平台重投同一 msg_id:只回复一次。"""
    bot, channel, _ = _bot(db_env)
    bot.handle(_msg("帮助", msg_id="same"))
    bot.handle(_msg("帮助", msg_id="same"))
    assert len(channel.sent) == 1


def test_reply_sent_to_single_chat(db_env):
    bot, channel, _ = _bot(db_env)
    bot.handle(_msg("帮助", msg_id="p1", is_group=False))
    assert channel.sent[0][0] == "user1"
    assert channel.sent[0][2] is False


def test_wechat4_reply_mentions_sender(db_env):
    bot, channel, _ = _bot(db_env)
    msg = IncomingMessage(
        channel="wechat4", msg_id="w1", chat_id="江财田径队", sender_id="张三",
        is_group=True, msg_type=TEXT, text="帮助",
    )
    bot.handle(msg)
    assert channel.sent[0][1].startswith("@张三")


def test_runner_profile_and_chat_context(db_env):
    from tests.conftest import make_image

    bot, channel, llm = _bot(db_env)
    channel.media = make_image(seed=9)
    assert "打卡成功" in bot.route(_image_msg())[0]
    profile = bot.route(_msg("档案", msg_id="p1"))[0]
    assert "跑者档案" in profile
    assert "5.02 km" in profile
    chat = bot.route(_msg("帮我生成训练计划", msg_id="c1"))[0]
    assert chat == llm.chat_result
    assert "累计 1 次" in llm.last_profile


def test_chat_remembers_previous_turn(db_env):
    bot, _, llm = _bot(db_env)
    bot.route(_msg("第一句", msg_id="h1"))
    bot.route(_msg("第二句", msg_id="h2"))
    assert len(llm.last_history) >= 2
    assert "第一句" in llm.last_history[0][1]
