"""诊断微信 4.x 截图通道:用机器人相同的截图/解析逻辑,只读不放。

用于排查「启动后不理人」:看当前屏幕能否读到群标题、消息行、
以及 parse_commands 最终会派发哪些命令。

用法:
    python scripts/diag_wechat4_parse.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    from rapidocr_onnxruntime import RapidOCR

    from run_bot.channel.wechat4 import (
        Wechat4Channel,
        parse_commands,
        parse_header,
    )

    channel = Wechat4Channel()
    channel._ocr = RapidOCR()  # 主循环启动时也会先初始化
    lines, width, height = channel._read_chat()
    header = parse_header(lines)
    min_y = int(height * 0.55)
    print(f"crop={width}x{height} min_y={min_y}")
    print(f"header={header!r} target={channel._group!r} matches={channel._header_matches(header)}")
    print(f"self_name={channel._self_name!r} at_only={channel._at_only}")
    print("--- OCR 行(从左到右、从上到下)---")
    for line in sorted(lines, key=lambda l: (l.y, l.x)):
        print(f"  x={line.x:4d} y={line.y:4d} w={line.w:3d} | {line.text}")

    commands = parse_commands(
        lines,
        channel._self_name,
        width,
        at_only=channel._at_only,
        min_y=min_y,
        all_text=channel._listens_all(),
    )
    print("--- parse_commands 结果 ---")
    if not commands:
        print("  (无:当前屏幕没有会被派发的命令)")
    for cmd in commands:
        print(
            f"  sender={cmd.sender!r} text={cmd.text!r} "
            f"mentioned={cmd.mentioned} y={cmd.line.y}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
