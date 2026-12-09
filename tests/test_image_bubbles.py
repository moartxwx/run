"""图片气泡检测:大图能识别,头像/表情/文字不误判。"""

import cv2
import numpy as np

from run_bot.channel.wechat4 import detect_image_bubbles


def _blank(w=577, h=462):
    return np.full((h, w, 3), 245, dtype=np.uint8)


def test_detect_large_image_bubble():
    crop = _blank()
    # 别人发的图片气泡:左侧、大块深色
    cv2.rectangle(crop, (84, 150), (334, 430), (30, 40, 60), -1)
    for i in range(5):
        cv2.rectangle(crop, (100 + i * 40, 180), (130 + i * 40, 280), (200, 80, 40), -1)

    bubbles = detect_image_bubbles(crop)
    assert bubbles, "应检测到图片气泡"
    b = bubbles[0]
    assert 70 <= b.x <= 100
    assert 130 <= b.y <= 170
    assert b.w >= 240
    assert b.h >= 270


def test_ignore_right_side_green_reply_bubble():
    crop = _blank()
    # 自己发出的绿色文字气泡(右侧、宽而矮),不能被当成图片
    cv2.rectangle(crop, (200, 200), (520, 330), (120, 200, 120), -1)
    assert detect_image_bubbles(crop) == []


def test_ignore_small_images_and_text():
    crop = _blank()
    # 表情/头像大小
    cv2.rectangle(crop, (84, 100), (134, 150), (30, 40, 60), -1)
    # 文字气泡:细长深色线条
    for y in range(220, 280, 18):
        cv2.line(crop, (90, y), (300, y), (40, 40, 40), 4)

    assert detect_image_bubbles(crop) == []


def test_ignore_left_aligned_long_green_reply():
    """自己的长回复会折行到左侧,不能因为左边界在头像列就当成图片。"""
    crop = _blank()
    cv2.rectangle(crop, (84, 150), (540, 430), (120, 200, 120), -1)
    assert detect_image_bubbles(crop) == []


def test_ignore_long_text_bubble_with_numbers():
    """别人的长文字气泡即使含数字,覆盖率低,也不能当运动截图。"""
    crop = _blank()
    cv2.rectangle(crop, (84, 150), (480, 430), (250, 250, 250), -1)
    for y in range(170, 420, 22):
        cv2.line(crop, (100, y), (450, y), (30, 30, 30), 3)
    assert detect_image_bubbles(crop) == []
