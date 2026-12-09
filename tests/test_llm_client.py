"""聊天回复纯文本化与消息拼装。"""

from run_bot.llm.client import _chat_messages, _plain_text


def test_plain_text_strips_markdown():
    text = _plain_text("**通用周计划**\n* 周二:轻松跑\n## 目标")
    assert "*" not in text
    assert "#" not in text
    assert "通用周计划" in text


def test_chat_current_message_has_sender_prefix():
    """群历史共享时,当前消息必须带发送人名字,避免把上一个人当成当前用户。"""
    history = [("user", "谢总:@助教哈基米 hi"), ("assistant", "谢总好呀")]
    messages = _chat_messages("sys", history, "我是谁", "许博涵")
    assert messages[-1] == {"role": "user", "content": "许博涵:我是谁"}


def test_chat_current_message_without_name():
    messages = _chat_messages("sys", [], "你好")
    assert messages[-1] == {"role": "user", "content": "你好"}
