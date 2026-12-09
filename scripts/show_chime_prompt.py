"""预览/导出接话提示词(参考 Diana「接话」的两段可编辑提示词)。

用法:
    python scripts/show_chime_prompt.py
    python scripts/show_chime_prompt.py --file docs/chime-prompt.md
    python scripts/show_chime_prompt.py --write-default docs/chime-prompt.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="预览/导出接话评分提示词")
    parser.add_argument(
        "--file", default="",
        help="提示词文件路径;默认读取 .env 的 CHIME_PROMPT_FILE",
    )
    parser.add_argument(
        "--write-default", default="", metavar="PATH",
        help="把默认的两段提示词导出为可编辑模板",
    )
    parser.add_argument(
        "--force", action="store_true", help="导出时覆盖已存在的文件",
    )
    args = parser.parse_args()

    from run_bot.config import settings
    from run_bot.llm import prompts

    if args.write_default:
        path = Path(args.write_default)
        if not path.is_absolute():
            path = ROOT / path
        if path.exists() and not args.force:
            print(f"文件已存在,未覆盖: {path}(加 --force 覆盖)")
            return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(prompts.default_chime_prompt_template(), encoding="utf-8")
        print(f"已导出默认模板: {path}")
        print(f"在 .env 设置 CHIME_PROMPT_FILE={args.write_default} 后生效;删掉文件即恢复默认。")
        return 0

    source = args.file or settings.chime_prompt_file
    question, proactive = prompts.load_chime_prompt_sections(source)
    system = prompts.compose_chime_system(question, proactive)

    print("=== 提示词来源 ===")
    if source and (question or proactive):
        print(f"自定义文件: {source}")
        print(f"回应提问段: {'自定义' if question else '内置默认'};"
              f"主动闲聊段: {'自定义' if proactive else '内置默认'}")
    elif source:
        print(f"配置文件 {source} 没有读到有效段落,使用内置默认")
    else:
        print("未配置 CHIME_PROMPT_FILE,使用内置默认")

    print("\n=== 系统提示词(实际发给模型)===")
    print(system)

    messages = prompts.build_chime_messages(
        [("张三", "今天跑了 10 公里")],
        [("李四", "最近配速怎么练?")],
        question_prompt=question,
        proactive_prompt=proactive,
    )
    print("\n=== 用户消息示例 ===")
    print(messages[1]["content"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
