"""接话提示词(Diana 两段可编辑):默认拼接、文件覆盖、缺失回退。"""

from run_bot.llm import prompts


def test_default_template_has_both_sections():
    template = prompts.default_chime_prompt_template()
    assert "## 回应提问" in template
    assert "## 主动闲聊" in template
    assert prompts.CHIME_QUESTION_DEFAULT in template
    assert prompts.CHIME_PROACTIVE_DEFAULT in template


def test_compose_uses_defaults_when_empty():
    system = prompts.compose_chime_system()
    assert prompts.CHIME_QUESTION_DEFAULT in system
    assert prompts.CHIME_PROACTIVE_DEFAULT in system
    assert "reply_index" in system


def test_load_custom_sections(tmp_path):
    path = tmp_path / "chime.md"
    path.write_text(
        "# 接话提示词\n\n## 回应提问\n自定义提问段\n\n## 主动闲聊\n自定义闲聊段\n",
        encoding="utf-8",
    )
    question, proactive = prompts.load_chime_prompt_sections(str(path))
    assert question == "自定义提问段"
    assert proactive == "自定义闲聊段"
    system = prompts.compose_chime_system(question, proactive)
    assert "自定义提问段" in system
    assert "自定义闲聊段" in system
    assert prompts.CHIME_QUESTION_DEFAULT not in system


def test_partial_file_only_overrides_present_section(tmp_path):
    path = tmp_path / "partial.md"
    path.write_text("## 主动闲聊\n只改闲聊段\n", encoding="utf-8")
    question, proactive = prompts.load_chime_prompt_sections(str(path))
    system = prompts.compose_chime_system(question, proactive)
    assert prompts.CHIME_QUESTION_DEFAULT in system
    assert "只改闲聊段" in system


def test_missing_file_falls_back_to_defaults():
    assert prompts.load_chime_prompt_sections("") == ("", "")
    assert prompts.load_chime_prompt_sections("no/such/file.md") == ("", "")
