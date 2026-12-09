"""打卡业务:入库、多次打卡、消息幂等、截图去重、置信度。"""

import io

from PIL import Image
from sqlalchemy import func, select

from run_bot.core.models import CheckIn, MessageEvent
from run_bot.core.service import CheckInService
from tests.conftest import FakeLLM, FakeChannel, make_image


def _count(db) -> int:
    with db.session_scope() as s:
        return s.execute(select(func.count(CheckIn.id))).scalar_one()


def test_text_checkin_saved(db_env, fake_channel):
    db = db_env
    svc = CheckInService(channel=fake_channel, llm=FakeLLM())
    replies = svc.handle_text_checkin("wrGROUP", "user1", "msg1", "5公里 30分钟")
    assert "打卡成功" in replies[0]
    assert _count(db) == 1
    with db.session_scope() as s:
        row = s.execute(select(CheckIn)).scalar_one()
        assert float(row.distance_km) == 5.0
        assert row.source == "text"


def test_multiple_checkins_per_day_allowed(db_env, fake_channel):
    """BR-1:不同数据可以多次记录。"""
    db = db_env
    llm = FakeLLM(text_result={"distance_km": 5, "duration_min": 30})
    svc = CheckInService(channel=fake_channel, llm=llm)
    svc.handle_text_checkin("wrGROUP", "user1", "msg1", "5公里")
    llm.text_result = {"distance_km": 3, "duration_min": 20}
    svc.handle_text_checkin("wrGROUP", "user1", "msg2", "3公里")
    assert _count(db) == 2


def test_duplicate_msg_id_rejected(db_env, fake_channel):
    """BR-3:同 msg_id 不二次入库。"""
    db = db_env
    svc = CheckInService(channel=fake_channel, llm=FakeLLM())
    svc.handle_text_checkin("wrGROUP", "user1", "msg1", "5公里 30分钟")
    replies = svc.handle_text_checkin("wrGROUP", "user1", "msg1", "5公里 30分钟")
    assert "已经处理过" in replies[0]
    assert _count(db) == 1


def test_same_screenshot_rejected(db_env):
    """BR-2:同一张截图只算一次。"""
    db = db_env
    img = make_image(seed=1)
    channel = FakeChannel(media=img)
    svc = CheckInService(channel=channel, llm=FakeLLM())
    r1 = svc.handle_image_checkin("wrGROUP", "user1", "img1", "media1")
    assert "打卡成功" in r1[0]
    r2 = svc.handle_image_checkin("wrGROUP", "user1", "img2", "media2")
    assert "已经打过卡" in r2[0]
    assert _count(db) == 1


def test_compressed_screenshot_still_detected(db_env):
    """截图经 JPEG 压缩重传,仍能识别为重复。"""
    db = db_env
    png = make_image(seed=2)
    img = Image.open(io.BytesIO(png)).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=60)
    jpeg = buf.getvalue()

    channel = FakeChannel(media=png)
    svc = CheckInService(channel=channel, llm=FakeLLM())
    svc.handle_image_checkin("wrGROUP", "user1", "img1", "media1")

    channel.media = jpeg
    r2 = svc.handle_image_checkin("wrGROUP", "user1", "img2", "media2")
    assert "已经打过卡" in r2[0]
    assert _count(db) == 1


def test_different_screenshots_allowed(db_env):
    db = db_env
    channel = FakeChannel(media=make_image(seed=3))
    svc = CheckInService(channel=channel, llm=FakeLLM())
    svc.handle_image_checkin("wrGROUP", "user1", "img1", "media1")
    channel.media = make_image(seed=4)
    r2 = svc.handle_image_checkin("wrGROUP", "user1", "img2", "media2")
    assert "打卡成功" in r2[0]
    assert _count(db) == 2


def test_low_confidence_rejected(db_env):
    db = db_env
    llm = FakeLLM(image_result={"distance_km": 5, "duration_min": 30, "confidence": 0.2})
    svc = CheckInService(channel=FakeChannel(media=make_image(seed=5)), llm=llm)
    r = svc.handle_image_checkin("wrGROUP", "user1", "img1", "media1")
    assert "把握不高" in r[0]
    assert _count(db) == 0


def test_invalid_llm_data_rejected(db_env, fake_channel):
    db = db_env
    llm = FakeLLM(text_result={"distance_km": 999, "duration_min": 30})
    svc = CheckInService(channel=fake_channel, llm=llm)
    r = svc.handle_text_checkin("wrGROUP", "user1", "msg1", "999公里")
    assert "超出合理范围" in r[0]
    assert _count(db) == 0


def test_single_chat_uses_virtual_group(db_env):
    db = db_env
    svc = CheckInService(channel=FakeChannel(), llm=FakeLLM())
    svc.handle_text_checkin(None, "user1", "msg1", "5公里 30分钟")
    assert _count(db) == 1


def test_checkin_reply_only_has_distance(db_env, fake_channel):
    svc = CheckInService(channel=fake_channel, llm=FakeLLM())
    reply = svc.handle_text_checkin("wrGROUP", "user1", "msg1", "5公里")[0]
    assert "距离 5.00 km" in reply
    assert "时长" not in reply and "配速" not in reply
    assert "分析:" in reply


def test_non_running_image_is_ignored(db_env):
    llm = FakeLLM(image_result={"error": "这张图不是运动记录截图,请发送运动软件的记录截图"})
    svc = CheckInService(channel=FakeChannel(media=make_image(seed=20)), llm=llm)
    assert svc.handle_image_checkin("wrGROUP", "user1", "img1", "media1") == []
    assert _count(db_env) == 0
    with db_env.session_scope() as s:
        event = s.execute(
            select(MessageEvent).where(MessageEvent.event == "image_ignored")
        ).scalar_one()
    assert event.msg_id == "img1"
