"""聊天回复纯文本化。"""

from run_bot.llm.client import _plain_text


def test_plain_text_strips_markdown():
    text = _plain_text("**通用周计划**\n* 周二:轻松跑\n## 目标")
    assert "*" not in text
    assert "#" not in text
    assert "通用周计划" in text
