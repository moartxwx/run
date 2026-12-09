"""定时任务:只推真实群,跳过私聊虚拟群。"""

from sqlalchemy import select

from run_bot.bot.scheduler import ReportScheduler
from run_bot.core.models import Group
from run_bot.core.service import CheckInService
from tests.conftest import FakeChannel, FakeLLM


def test_targets_skip_virtual_groups(db_env):
    channel = FakeChannel()
    svc = CheckInService(channel=channel, llm=FakeLLM())
    svc.handle_text_checkin("G1", "u1", "m1", "5公里")       # 真实群
    svc.handle_text_checkin(None, "u2", "m2", "3公里")       # 私聊虚拟群

    scheduler = ReportScheduler(channel)
    with db_env.session_scope() as s:
        targets = scheduler._targets(s)
    assert [chat_id for _, chat_id in targets] == ["G1"]


def test_ensure_group_flags_virtual_and_self_heals(db_env):
    svc = CheckInService(channel=FakeChannel(), llm=FakeLLM())
    with db_env.session_scope() as s:
        svc.ensure_group(s, "u1", is_group=False)
    with db_env.session_scope() as s:
        group = s.execute(select(Group).where(Group.chat_id == "u1")).scalar_one()
        assert group.is_virtual is True

    # 同一个 chat_id 以真实群身份再次出现时,标记自动改回
    with db_env.session_scope() as s:
        svc.ensure_group(s, "u1", is_group=True)
    with db_env.session_scope() as s:
        group = s.execute(select(Group).where(Group.chat_id == "u1")).scalar_one()
        assert group.is_virtual is False
