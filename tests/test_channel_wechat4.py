"""微信 4.x 截图通道:OCR 行解析单测(不依赖微信/网络)。"""

from run_bot.channel.wechat4 import (
    ImageBubble,
    OcrLine,
    Wechat4Channel,
    _bubble_has_number_text,
    _looks_like_person_name,
    parse_commands,
    parse_header,
)

WIDTH = 577  # 聊天区裁剪宽度
HIST_A = (1.0,) + (0.0,) * 95
HIST_B = (0.0, 1.0) + (0.0,) * 94


def _line(x, y, text, w=80, h=16):
    return OcrLine(x=x, y=y, w=w, h=h, text=text, score=0.95)


def test_parse_at_command_with_sender():
    lines = [
        _line(16, 0, "江财田径队(94)", w=102),      # 标题,忽略
        _line(270, 46, "18:04", w=27),              # 时间,忽略
        _line(70, 103, "AAA一级证批发谢总", w=112),  # 发送人
        _line(84, 134, "@助教哈基米帮助", w=116),    # 命令
        _line(190, 230, "跑步打卡机器人使用说明", w=174),  # 自己的回复,忽略
    ]
    cmds = parse_commands(lines, "助教哈基米", WIDTH)
    assert len(cmds) == 1
    assert cmds[0].sender == "AAA一级证批发谢总"
    assert cmds[0].text == "帮助"


def test_parse_multiple_commands():
    lines = [
        _line(70, 50, "刘学聪"),
        _line(84, 80, "@助教哈基米 统计"),
        _line(70, 180, "张三"),
        _line(84, 210, "@助教哈基米 排行 本月"),
    ]
    cmds = parse_commands(lines, "助教哈基米", WIDTH)
    assert [(c.sender, c.text) for c in cmds] == [
        ("刘学聪", "统计"),
        ("张三", "排行 本月"),
    ]


def test_ignore_without_at_when_at_only():
    lines = [
        _line(70, 50, "张三"),
        _line(84, 80, "统计"),
    ]
    assert parse_commands(lines, "助教哈基米", WIDTH, at_only=True) == []


def test_casual_chat_at_is_forwarded():
    lines = [
        _line(70, 50, "张三"),
        _line(84, 80, "@助教哈基米 今天练什么", w=180),
    ]
    cmds = parse_commands(lines, "助教哈基米", WIDTH)
    assert len(cmds) == 1
    assert cmds[0].sender == "张三"
    assert cmds[0].text == "今天练什么"


def test_bare_at_is_forwarded_with_empty_text():
    lines = [_line(84, 80, "@助教哈基米", w=90)]
    cmds = parse_commands(lines, "助教哈基米", WIDTH)
    assert len(cmds) == 1
    assert cmds[0].text == ""


def test_command_without_at_when_not_at_only():
    lines = [
        _line(70, 50, "张三"),
        _line(84, 80, "统计"),
    ]
    cmds = parse_commands(lines, "助教哈基米", WIDTH, at_only=False)
    assert len(cmds) == 1
    assert cmds[0].text == "统计"


def test_all_text_forwards_unmentioned_message():
    """开了触发词/接话/复读后,未 @ 的群文字也交给 Bot(mentioned=False)。"""
    lines = [
        _line(70, 50, "张三"),
        _line(84, 80, "今天跑了10公里", w=160),
    ]
    cmds = parse_commands(
        lines, "助教哈基米", WIDTH, at_only=True, all_text=True
    )
    assert len(cmds) == 1
    assert cmds[0].text == "今天跑了10公里"
    assert cmds[0].mentioned is False


def test_all_text_keeps_at_messages_mentioned():
    lines = [
        _line(70, 50, "张三"),
        _line(84, 80, "@助教哈基米 在吗", w=160),
    ]
    cmds = parse_commands(
        lines, "助教哈基米", WIDTH, at_only=True, all_text=True
    )
    assert len(cmds) == 1
    assert cmds[0].text == "在吗"
    assert cmds[0].mentioned is True


def test_all_text_does_not_execute_unmentioned_commands():
    """at_only 下不带 @ 的「统计」只作为普通消息交给 Bot,不算被叫。"""
    lines = [
        _line(70, 50, "张三"),
        _line(84, 80, "统计"),
    ]
    cmds = parse_commands(
        lines, "助教哈基米", WIDTH, at_only=True, all_text=True
    )
    assert len(cmds) == 1
    assert cmds[0].mentioned is False


def test_sender_column_in_narrow_window():
    """窄窗口(492px)下名字列在 ~23%,仍应识别出发送人。"""
    lines = [
        _line(115, 447, "AAA一级证批发谢总", w=112),
        _line(128, 476, "@助教哈基米 早上好", w=117),
    ]
    cmds = parse_commands(lines, "助教哈基米", 492)
    assert len(cmds) == 1
    assert cmds[0].sender == "AAA一级证批发谢总"
    assert cmds[0].text == "早上好"


def test_indented_message_not_mistaken_for_sender():
    """消息正文也可能缩进,但不在名字列(>25%),不能被当成发送人。"""
    lines = [
        _line(115, 60, "张三"),
        _line(128, 90, "@助教哈基米 在吗", w=160),
        _line(141, 120, "@张三 早上好", w=160),
    ]
    cmds = parse_commands(lines, "助教哈基米", 492)
    assert len(cmds) == 1
    assert cmds[0].sender == "张三"


def test_sender_name_with_timestamp_between():
    """OCR 里时间分割线可能排在名字和消息之间,不能因此丢掉发送人。"""
    lines = [
        _line(115, 158, "谢总", w=112),
        _line(1, 181, "21:37", w=35),
        _line(128, 187, "@助教哈基米 早上好", w=131),
        _line(114, 235, "刘学聪", w=40),
        _line(1, 246, "21:40", w=35),
        _line(128, 264, "@助教哈基米 在吗", w=189),
    ]
    cmds = parse_commands(lines, "助教哈基米", 492)
    assert [c.sender for c in cmds] == ["谢总", "刘学聪"]


def test_stale_sender_not_reused_across_gap():
    """中间隔了很远且没识别到名字时,不能把消息算到旧名字头上。"""
    lines = [
        _line(115, 100, "谢总"),
        _line(128, 130, "@助教哈基米 第一条", w=200),
        _line(128, 400, "@助教哈基米 第二条", w=200),
    ]
    cmds = parse_commands(lines, "助教哈基米", 492)
    assert cmds[0].sender == "谢总"
    assert cmds[1].sender == "未知"


def test_image_dedup_tolerates_crop_jitter(monkeypatch):
    """同一图片气泡裁剪差 6 位时仍应算重复,避免第二张图再回一次。"""
    from run_bot.config import settings

    monkeypatch.setattr(settings, "wechat4_image_dedup_hamming", 8)
    ch = Wechat4Channel()
    ch._mark_image_hash("50c6dad9d8d2d2d9", 1000.0)
    assert ch._image_hash_seen("50c6caf9d8faf2d1", 1001.0) is True


def test_image_dedup_keeps_different_images(monkeypatch):
    from run_bot.config import settings

    monkeypatch.setattr(settings, "wechat4_image_dedup_hamming", 8)
    ch = Wechat4Channel()
    ch._mark_image_hash("50c6dad9d8d2d2d9", 1000.0)
    assert ch._image_hash_seen("8dc09490c8ac3480", 1001.0) is False


def test_stop_capture_clears_session():
    """关闭通道时应停掉常驻截图会话并清空引用。"""
    from run_bot.channel.wechat4 import Wechat4Channel

    class FakeControl:
        def __init__(self) -> None:
            self.stopped = False

        def stop(self) -> None:
            self.stopped = True

        def is_finished(self) -> bool:
            return True

    channel = Wechat4Channel()
    control = FakeControl()
    channel._capture_control = control
    channel._stop_capture()
    assert control.stopped is True
    assert channel._capture_control is None


def test_ignore_own_message():
    lines = [
        _line(190, 80, "@助教哈基米 帮助"),  # 右对齐 = 自己发的
    ]
    assert parse_commands(lines, "助教哈基米", WIDTH) == []


def test_ignore_timestamp_and_header():
    lines = [
        _line(16, 0, "江财田径队(94)"),
        _line(270, 46, "18:04"),
        _line(270, 120, "17:59"),
    ]
    assert parse_commands(lines, "助教哈基米", WIDTH) == []


def test_parse_header_strips_count():
    lines = [
        _line(16, 0, "江财田径队(94)", w=102),
        _line(270, 46, "18:04", w=27),
    ]
    assert parse_header(lines) == "江财田径队"


def test_person_name_filter_rejects_image_text():
    assert _looks_like_person_name("AAA一级证批发谢总")
    assert _looks_like_person_name("刘学聪")
    assert not _looks_like_person_name("10,050")
    assert not _looks_like_person_name("配速 3'56\"")
    assert not _looks_like_person_name("华为运动健康")
    assert not _looks_like_person_name("2026-12-07")


def test_image_sender_prefers_name_over_number():
    ch = Wechat4Channel(group="江财田径队", self_name="助教哈基米")
    lines = [
        _line(71, 180, "AAA一级证批发谢总", w=111),
        _line(74, 224, "10,050", w=41),
    ]
    bubble = ImageBubble(x=46, y=178, w=139, h=268)
    assert ch._find_image_sender(lines, bubble, WIDTH) == "AAA一级证批发谢总"


def test_image_sender_unknown_when_only_numbers():
    ch = Wechat4Channel(group="江财田径队", self_name="助教哈基米")
    lines = [_line(74, 224, "10,050", w=41)]
    bubble = ImageBubble(x=46, y=178, w=139, h=268)
    assert ch._find_image_sender(lines, bubble, WIDTH) == "未知"


def test_bubble_number_text_filter():
    bubble = ImageBubble(x=46, y=178, w=139, h=268)
    # 图片内部有数字文字 → 运动截图
    assert _bubble_has_number_text([_line(74, 355, "10,050")], bubble)
    # 只有表情/贴纸,没有文字 → 跳过
    assert not _bubble_has_number_text([], bubble)
    # 顶部发送人名字里的数字不算图片内容
    assert not _bubble_has_number_text([_line(70, 180, "爱生活6")], bubble)


def test_dedup_is_position_and_timestamp_independent():
    """机器人回复让聊天上滚后,y 和时间线都会变,同一条命令不能重复派发。"""
    from run_bot.channel.wechat4 import Command

    ch = Wechat4Channel()
    cmd1 = Command(
        sender="张三", text="@助教哈基米 你好",
        line=_line(84, 120, "@助教哈基米 你好"), timestamp="21:55",
    )
    cmd2 = Command(
        sender="张三", text="@助教哈基米  你好",
        line=_line(84, 480, "@助教哈基米  你好"), timestamp="",
    )
    now = 1000.0
    assert ch._is_duplicate(cmd1, now) is False
    ch._mark_seen(cmd1, now)
    assert ch._is_duplicate(cmd2, now + 10) is True


def test_quote_line_not_treated_as_sender():
    """引用块「许博涵: 原消息」不能被当成发送人,否则 @ 会认错人。"""
    lines = [
        _line(115, 100, "刘学聪", w=40),
        _line(115, 130, "许博涵: 太阳毒都来了", w=200),
        _line(115, 160, "刘学聪", w=40),
        _line(128, 190, "@助教哈基米 南昌今天14:00中长跑怎么训练", w=300),
    ]
    cmds = parse_commands(lines, "助教哈基米", 492)
    assert len(cmds) == 1
    assert cmds[0].sender == "刘学聪"
    assert "南昌今天14:00" in cmds[0].text


def test_canonical_sender_normalizes_dash_variants():
    from run_bot.channel.wechat4 import _canonical_sender

    assert _canonical_sender("AAA—级证批发谢总") == "AAA-级证批发谢总"
    assert _canonical_sender("AAA-级证批发谢总") == "AAA-级证批发谢总"


def test_dedup_dash_variant_same_message():
    """昵称的长横线/短横线变体不能把同一条消息变成两次回复。"""
    from run_bot.channel.wechat4 import Command

    ch = Wechat4Channel()
    cmd1 = Command(
        sender="AAA—级证批发谢总", text="@助教哈基米 傻子",
        line=_line(84, 120, "@助教哈基米 傻子"),
        avatar_hist=HIST_A,
    )
    cmd2 = Command(
        sender="AAA-级证批发谢总", text="@助教哈基米 傻子",
        line=_line(84, 480, "@助教哈基米 傻子"),
        avatar_hist=HIST_A,
    )
    now = 1000.0
    assert ch._is_duplicate(cmd1, now) is False
    ch._mark_seen(cmd1, now)
    assert ch._is_duplicate(cmd2, now + 5) is True


def test_dedup_same_avatar_different_name():
    """头像相同、文本相同:名字被 OCR 读错,仍算同一条消息。"""
    from run_bot.channel.wechat4 import Command

    ch = Wechat4Channel()
    cmd1 = Command(
        sender="671", text="@助教哈基米 在吗",
        line=_line(84, 120, "@助教哈基米 在吗"),
        avatar_hist=HIST_A,
    )
    cmd2 = Command(
        sender="6", text="@助教哈基米 在吗",
        line=_line(84, 480, "@助教哈基米 在吗"),
        avatar_hist=HIST_A,
    )
    now = 1000.0
    assert ch._is_duplicate(cmd1, now) is False
    ch._mark_seen(cmd1, now)
    assert ch._is_duplicate(cmd2, now + 5) is True


def test_distinct_avatars_same_text_not_deduped():
    """6 和 671 是不同的人:头像不同,同样文本也要各自处理。"""
    from run_bot.channel.wechat4 import Command

    ch = Wechat4Channel()
    cmd1 = Command(
        sender="6", text="@助教哈基米 在吗",
        line=_line(84, 120, "@助教哈基米 在吗"),
        avatar_hist=HIST_A,
    )
    cmd2 = Command(
        sender="671", text="@助教哈基米 在吗",
        line=_line(84, 480, "@助教哈基米 在吗"),
        avatar_hist=HIST_B,
    )
    now = 1000.0
    ch._mark_seen(cmd1, now)
    assert ch._is_duplicate(cmd2, now + 5) is False


def test_avatar_hist_from_frame():
    import numpy as np

    from run_bot.channel.wechat4 import _avatar_hist, _hist_similarity

    frame = np.zeros((120, 120, 3), dtype=np.uint8)
    frame[40:80, 40:80] = (0, 0, 200)
    hist = _avatar_hist(frame, 60, 60)
    assert hist is not None and len(hist) == 96
    assert _hist_similarity(hist, hist) > 0.999


def test_resolve_sender_by_avatar_vote():
    """头像相同、昵称投票占多数时,纠正 OCR 读错的名字;不同头像不合并。"""
    from run_bot.channel.wechat4 import Command

    ch = Wechat4Channel()
    ch._avatar_profiles.append((HIST_A, {"671": 2}))

    cmd = Command(sender="6", text="在吗", line=_line(84, 120, "在吗"), avatar_hist=HIST_A)
    ch._resolve_sender(cmd)
    assert cmd.sender == "671"

    other = Command(sender="6", text="在吗", line=_line(84, 160, "在吗"), avatar_hist=HIST_B)
    ch._resolve_sender(other)
    assert other.sender == "6"


def test_dedup_fuzzy_ocr_variation():
    """OCR 认错一个字时,10 秒内也按同一条命令处理。"""
    from run_bot.channel.wechat4 import Command

    ch = Wechat4Channel()
    cmd1 = Command(
        sender="张三", text="@助教哈基米 帮我生成一下训练计划",
        line=_line(84, 120, "@助教哈基米 帮我生成一下训练计划"),
    )
    cmd2 = Command(
        sender="张三", text="@助教哈基米 帮我生成一下训练汁划",
        line=_line(84, 480, "@助教哈基米 帮我生成一下训练汁划"),
    )
    now = 1000.0
    ch._mark_seen(cmd1, now)
    assert ch._is_duplicate(cmd2, now + 3) is True
