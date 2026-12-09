"""人设文件加载与聊天提示词拼装。"""

from __future__ import annotations

from run_bot.llm import persona, prompts


def test_load_persona_reads_file(tmp_path):
    p = tmp_path / "哈基米.md"
    p.write_text("你是哈基米,一只猫系跑步助教。", encoding="utf-8")
    assert persona.load_persona(str(p)) == "你是哈基米,一只猫系跑步助教。"


def test_load_persona_missing_returns_empty(tmp_path):
    assert persona.load_persona(str(tmp_path / "不存在.md")) == ""
    assert persona.load_persona("") == ""


def test_build_chat_system_with_persona():
    system = prompts.build_chat_system("张三", "你是哈基米。")
    assert system.startswith("你是哈基米。")
    assert "张三" in system
    assert "不要编造任何打卡记录" in system
    assert "80% 轻松跑" in system
    assert "不要混用" in system


def test_chat_system_disambiguates_current_sender():
    system = prompts.build_chat_system("许博涵", "你是哈基米。")
    assert "当前这条消息来自群成员「许博涵」" in system
    assert "我是谁" in system


def test_build_chat_system_fallback_without_persona():
    system = prompts.build_chat_system("", "")
    assert "助教「助教哈基米」" in system
    assert "不要编造任何打卡记录" in system
    assert "统计" in system


def test_default_persona_contains_training_knowledge():
    """默认人设文件应带上 paper 文献整理出的训练知识库。"""
    text = persona.load_persona("docs/哈基米.md")
    assert "训练知识库" in text
    assert "800 米" in text
    assert "挪威双阈值" in text
    assert "法特莱克" in text
