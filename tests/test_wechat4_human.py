"""人类化操作层的纯逻辑:头像定位、菜单项选择、@ 拆分。"""

from __future__ import annotations

from run_bot.channel.wechat4_human import (
    ChatView,
    OcrLine,
    pick_menu_item,
    pick_sender_anchor,
    split_mention,
)


def _line(x: int, y: int, text: str, w: int = 100, h: int = 18) -> OcrLine:
    return OcrLine(x=x, y=y, w=w, h=h, text=text)


def test_pick_sender_anchor_uses_name_line_and_avatar_offset():
    lines = [
        _line(67, 60, "张三"),
        _line(79, 90, "@助教哈基米 统计"),
        _line(67, 160, "李四"),
        _line(79, 190, "打卡"),
    ]
    anchor = pick_sender_anchor(lines, (0, 0, 582, 543), "张三", near_y=90)
    assert anchor is not None
    assert anchor.message_y == 90
    assert anchor.avatar == (34, 73)  # 67-33, 60+13


def test_pick_sender_anchor_returns_none_for_unknown_sender():
    lines = [_line(67, 60, "张三"), _line(79, 90, "@助教哈基米 统计")]
    assert pick_sender_anchor(lines, (0, 0, 582, 543), "王五") is None


def test_pick_sender_anchor_narrow_window():
    """窄窗口下名字列在 ~23%,人类化 @ 仍应找到头像。"""
    lines = [
        _line(115, 447, "AAA一级证批发谢总", w=112),
        _line(128, 476, "@助教哈基米 早上好", w=117),
    ]
    anchor = pick_sender_anchor(
        lines, (0, 0, 492, 563), "AAA一级证批发谢总", near_y=476
    )
    assert anchor is not None
    assert anchor.message_y == 476
    assert anchor.avatar == (82, 460)  # 115-33, 447+13


def test_pick_sender_anchor_with_timestamp_between():
    lines = [
        _line(115, 158, "谢总"),
        _line(1, 181, "21:37"),
        _line(128, 187, "@助教哈基米 早上好"),
    ]
    anchor = pick_sender_anchor(lines, (0, 0, 492, 563), "谢总", near_y=187)
    assert anchor is not None
    assert anchor.message_y == 187


def test_short_name_does_not_match_longer_name():
    """请求 6 时不能匹配到 671 的头像;6 和 671 是不同的人。"""
    lines = [
        _line(67, 60, "671"),
        _line(79, 90, "消息一"),
        _line(67, 160, "6"),
        _line(79, 190, "消息二"),
    ]
    anchor = pick_sender_anchor(lines, (0, 0, 582, 543), "6", near_y=190)
    assert anchor is not None
    assert anchor.name == "6"
    assert anchor.message_y == 190

    only_671 = [_line(67, 60, "671"), _line(79, 90, "消息")]
    assert pick_sender_anchor(only_671, (0, 0, 582, 543), "6") is None


def test_longer_name_partial_fallback():
    lines = [
        _line(67, 60, "AAA一级证批发谢总"),
        _line(79, 90, "消息"),
    ]
    anchor = pick_sender_anchor(lines, (0, 0, 582, 543), "谢总")
    assert anchor is not None
    assert anchor.name == "AAA一级证批发谢总"


def test_find_anchor_by_avatar_ignores_name_variant():
    """昵称被 OCR 读成长横线/短横线变体时,按头像仍能找到正确的人。"""
    import cv2
    import numpy as np

    screen = np.zeros((250, 500, 3), dtype=np.uint8)
    screen[50:90, 50:90] = (0, 0, 200)
    hsv = cv2.cvtColor(screen[50:90, 50:90], cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [12, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    expected = tuple(float(v) for v in hist.flatten())

    view = ChatView.__new__(ChatView)
    view.screen = screen
    view.chat_rect = (0, 0, 500, 250)
    view.window_rect = (0, 0, 500, 250)
    view.lines = [
        OcrLine(x=103, y=57, w=80, h=16, text="AAA—级证批发谢总"),
        OcrLine(x=115, y=87, w=160, h=18, text="消息"),
    ]
    anchor = view.find_anchor_by_avatar(expected)
    assert anchor is not None
    assert anchor.avatar == (70, 70)       # 103-33, 57+13
    assert anchor.message_y == 87


def test_avatar_similarity_same_and_different():
    import cv2
    import numpy as np

    from run_bot.channel.wechat4_human import _avatar_similarity

    screen = np.zeros((120, 120, 3), dtype=np.uint8)
    screen[40:80, 40:80] = (0, 0, 200)
    hsv = cv2.cvtColor(screen[40:80, 40:80], cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [12, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    expected = tuple(float(v) for v in hist.flatten())
    assert _avatar_similarity(screen, 60, 60, expected) > 0.99

    other = np.zeros((120, 120, 3), dtype=np.uint8)
    other[40:80, 40:80] = (200, 0, 0)
    assert _avatar_similarity(other, 60, 60, expected) < 0.8


def test_pick_menu_item_chooses_nearest_match():
    near = _line(846, 644, "@张三", w=152, h=16)
    far = _line(1200, 1200, "@远处的人", w=100, h=16)
    item = pick_menu_item(
        [far, near], (815, 625), lambda t: t.strip().startswith("@")
    )
    assert item is near


def test_pick_menu_item_ignores_non_matching():
    item = pick_menu_item(
        [_line(846, 644, "拍一拍", w=46)], (815, 625),
        lambda t: t.strip().startswith("@"),
    )
    assert item is None


def test_split_mention_prefers_current_sender():
    assert split_mention("@张三 你好\n第二行", "张三") == ("张三", "你好\n第二行")


def test_split_mention_falls_back_to_prefix():
    assert split_mention("@张三 你好", "") == ("张三", "你好")


def test_split_mention_plain_text():
    assert split_mention("普通回复", "张三") == ("", "普通回复")
