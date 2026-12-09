"""记录员业务:事件日志、异常提醒、代打卡检测、修改留痕、月度小结。"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from run_bot.bot.commands import Bot
from run_bot.channel.base import TEXT, IncomingMessage
from run_bot.core import stats
from run_bot.core.models import CheckIn, CheckInAudit, Group, Member, MessageEvent
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM, make_image


def _count(db, model) -> int:
    with db.session_scope() as s:
        return s.execute(select(func.count()).select_from(model)).scalar_one()


def test_checkin_saved_writes_event(db_env, fake_channel):
    svc = CheckInService(channel=fake_channel, llm=FakeLLM())
    svc.handle_text_checkin("G", "u1", "msg1", "5公里 30分钟")
    with db_env.session_scope() as s:
        event = s.execute(
            select(MessageEvent).where(MessageEvent.event == "checkin_saved")
        ).scalar_one()
    assert event.msg_id == "msg1"
    assert event.detail["distance_km"] == 5.0


def test_low_confidence_writes_event(db_env):
    llm = FakeLLM(image_result={"distance_km": 5, "duration_min": 30, "confidence": 0.2})
    svc = CheckInService(channel=FakeChannel(media=make_image(seed=11)), llm=llm)
    reply = svc.handle_image_checkin("G", "u1", "img1", "m1")
    assert "把握不高" in reply[0]
    with db_env.session_scope() as s:
        event = s.execute(
            select(MessageEvent).where(MessageEvent.event == "low_confidence")
        ).scalar_one()
    assert event.detail["confidence"] == 0.2


def test_same_image_from_other_member_is_blocked(db_env):
    """代打卡检测:同一张图换个发送人再发,明确拦下。"""
    channel = FakeChannel(media=make_image(seed=12), user_name="甲")
    svc = CheckInService(channel=channel, llm=FakeLLM())
    assert "打卡成功" in svc.handle_image_checkin("G", "u1", "img1", "m1")[0]

    channel.user_name = "乙"
    reply = svc.handle_image_checkin("G", "u2", "img2", "m2")
    assert "已经被" in reply[0] and "甲" in reply[0]
    assert _count(db_env, CheckIn) == 1
    with db_env.session_scope() as s:
        event = s.execute(
            select(MessageEvent).where(MessageEvent.event == "image_duplicate_other")
        ).scalar_one()
    assert event.reason == "甲"


def test_update_writes_audit(db_env, fake_channel):
    llm = FakeLLM(text_result={"distance_km": 5, "duration_min": 30})
    svc = CheckInService(channel=fake_channel, llm=llm)
    svc.handle_text_checkin("G", "u1", "msg1", "5公里 30分钟")

    llm.text_result = {"distance_km": 6, "duration_min": 40}
    reply = svc.handle_update_checkin("G", "u1", "msg2", "修改 6公里 40分钟")
    assert "已修改" in reply[0]
    with db_env.session_scope() as s:
        audit = s.execute(select(CheckInAudit)).scalar_one()
    assert audit.action == "update"
    assert float(audit.old_distance_km) == 5.0
    assert float(audit.new_distance_km) == 6.0


def test_delete_writes_audit(db_env, fake_channel):
    svc = CheckInService(channel=fake_channel, llm=FakeLLM())
    svc.handle_text_checkin("G", "u1", "msg1", "5公里 30分钟")
    reply = svc.handle_delete_checkin("G", "u1", "msg2", "删除")
    assert "已删除" in reply[0]
    assert _count(db_env, CheckIn) == 0
    with db_env.session_scope() as s:
        audit = s.execute(select(CheckInAudit)).scalar_one()
    assert audit.action == "delete"
    assert float(audit.old_distance_km) == 5.0


def _seed(s, member: Member, group: Group, day: date, distance: float, msg_id: str):
    s.add(CheckIn(
        member_id=member.id, group_id=group.id, source="text", msg_id=msg_id,
        distance_km=distance, duration_min=distance * 6,
        pace_sec_per_km=360, checkin_date=day,
    ))


def test_monthly_summary_stats(db_env):
    with db_env.session_scope() as s:
        g = Group(chat_id="G")
        s.add(g)
        s.flush()
        m1 = Member(user_id="u1", name="甲")
        m2 = Member(user_id="u2", name="乙")
        s.add_all([m1, m2])
        s.flush()
        _seed(s, m1, g, date(2026, 11, 5), 10, "n1")
        _seed(s, m2, g, date(2026, 11, 6), 5, "n2")
        _seed(s, m1, g, date(2026, 12, 5), 20, "d1")
        _seed(s, m2, g, date(2026, 12, 6), 8, "d2")
        report = stats.monthly_summary(s, g.id, date(2026, 12, 1), date(2027, 1, 1))
    assert report["count"] == 2
    assert report["distance_km"] == 28.0
    assert report["active_members"] == 2
    assert report["attendance_rate"] == 100.0
    assert report["top"][0]["name"] == "甲"
    assert report["improved"][0]["name"] == "甲"
    assert report["improved"][0]["delta_km"] == 10.0


def test_monthly_command_renders(db_env, fake_channel, fake_llm):
    svc = CheckInService(channel=fake_channel, llm=fake_llm)
    bot = Bot(fake_channel, svc)
    msg = IncomingMessage(
        channel="fake", msg_id="cmd1", chat_id="G", sender_id="u1",
        is_group=True, msg_type=TEXT, text="月报",
    )
    reply = bot.route(msg)[0]
    assert "月度小结" in reply
