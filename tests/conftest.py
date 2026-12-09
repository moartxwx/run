"""测试夹具:SQLite 内存库 + 假 WeCom/LLM 依赖。"""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw


@pytest.fixture()
def db_env(monkeypatch):
    """每个测试用独立内存库,结束后重置引擎。"""
    from run_bot.config import settings
    from run_bot.core import db

    monkeypatch.setattr(settings, "database_url", "sqlite+pysqlite:///:memory:")
    db._engine = None
    db._session_factory = None
    db.init_db()
    yield db
    if db._engine is not None:
        db._engine.dispose()
    db._engine = None
    db._session_factory = None


class FakeChannel:
    """内存通道:实现 Channel 协议,记录发送内容。"""

    name = "fake"

    def __init__(self, media: bytes = b"", user_name: str = "测试跑者", chat_name: str = "测试群"):
        self.media = media
        self.user_name = user_name
        self.chat_name = chat_name
        self.sent: list[tuple[str, str, bool]] = []
        self.handler = None

    def start(self, on_message) -> None:
        self.handler = on_message

    def stop(self) -> None:
        pass

    def send_text(self, chat_id: str, text: str, is_group: bool) -> None:
        self.sent.append((chat_id, text, is_group))

    def download_image(self, image_ref: str) -> bytes:
        return self.media

    def get_member_name(self, user_id: str, chat_id=None):
        return self.user_name

    def get_group_name(self, chat_id: str):
        return self.chat_name


# 兼容旧测试命名
FakeWeCom = FakeChannel


class FakeLLM:
    configured = True

    def __init__(self, text_result: dict | None = None, image_result: dict | None = None):
        self.text_result = text_result or {"distance_km": 5.0, "duration_min": 30}
        self.image_result = image_result or {
            "app_name": "Keep",
            "distance_km": 5.02,
            "duration_min": 32,
            "confidence": 0.95,
        }
        self.chat_result = "在呢,直接发运动截图就能打卡,发「帮助」看说明。"
        self.last_profile = ""
        self.last_history = []
        # 接话评分:默认不插话;需要时在测试里改
        self.chime_result = {
            "reply_index": -1, "asked_score": 0.0,
            "proactive_score": 0.0, "reason": "测试默认",
        }
        self.last_chime_context = []
        self.last_chime_batch = []

    def parse_text(self, text: str, today) -> dict:
        return dict(self.text_result)

    def parse_image(self, image_bytes: bytes, today) -> dict:
        return dict(self.image_result)

    def chat(
        self, text: str, user_name: str = "", profile: str = "",
        history=None,
    ) -> str:
        self.last_profile = profile
        self.last_history = history or []
        return self.chat_result

    def score_chime(self, context, batch) -> dict:
        self.last_chime_context = context
        self.last_chime_batch = batch
        return dict(self.chime_result)


@pytest.fixture()
def fake_channel():
    return FakeChannel()


@pytest.fixture()
def fake_wecom():
    """旧名字保留为 fake_channel 的别名。"""
    return FakeChannel()


@pytest.fixture()
def fake_llm():
    return FakeLLM()


def make_image(seed: int = 0, size: tuple[int, int] = (300, 400)) -> bytes:
    """生成一张可用于 dHash 的测试图(不同 seed → 不同图案)。"""
    img = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for i in range(6):
        x0 = (seed * 37 + i * 53) % size[0]
        y0 = (seed * 91 + i * 71) % size[1]
        draw.rectangle([x0, y0, x0 + 90, y0 + 90], fill=(i * 40 % 255, seed * 50 % 255, 120))
    draw.text((10, 10), f"RUN {seed} 5.2KM 32MIN", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
