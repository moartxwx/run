"""人类化操作演示:全屏识别 -> 切群 -> 右击头像 -> 选 @ -> 输入。

在**你自己的终端**里运行(不要在无人值守的沙箱里跑,系统会拦截模拟鼠标):

    python scripts/human_ops_demo.py --group 江财田径队 --probe
    python scripts/human_ops_demo.py --group 江财田径队 --sender 张三 --text "收到啦"
    python scripts/human_ops_demo.py --group 江财田径队 --sender 张三 --text "收到啦" --send

默认是干跑:只把 @ 和正文填进输入框,读回确认后清空,不按回车。
加 --send 才会真的发出去。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="微信 4.x 人类化操作演示")
    parser.add_argument("--group", default="", help="目标群名,例如 江财田径队")
    parser.add_argument("--sender", default="", help="要 @ 的发送人名字")
    parser.add_argument("--text", default="", help="回复正文")
    parser.add_argument("--send", action="store_true", help="真的按回车发送")
    parser.add_argument("--probe", action="store_true", help="只打印全屏 OCR 结果")
    args = parser.parse_args()

    from rapidocr_onnxruntime import RapidOCR

    from run_bot.channel.wechat4 import Wechat4Channel
    from run_bot.channel.wechat4_human import ChatView, HumanOperator

    channel = Wechat4Channel()
    channel._ocr = RapidOCR()
    op = HumanOperator(channel)

    if args.probe:
        with op.window.topmost():
            view = ChatView(op.window).refresh()
            print("微信窗口:", op.window.rect())
            print("当前聊天:", view.header or "(无)")
            print("发送人候选:")
            for line in view.lines:
                if 2 <= len(line.text.strip()) <= 20:
                    anchor = view.find_sender(line.text.strip())
                    if anchor:
                        print(f"  {line.text.strip()!r} 名字=({line.x},{line.y}) 头像={anchor.avatar}")
        return 0

    if not args.group:
        parser.error("需要 --group;或先用 --probe 看看当前聊天")
    if not op.open_chat(args.group):
        print(f"[FAIL] 没能打开群「{args.group}」,请先手动打开该群再试")
        return 2
    print(f"[OK] 已切到群「{args.group}」")

    if not args.sender or not args.text:
        print("未提供 --sender/--text,仅完成切群")
        return 0

    if not args.send:
        def dry(body: str) -> bool:
            import pyautogui
            import pyperclip

            pyperclip.copy(body)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.5)
            print("输入框:", op._input_lines())
            op.clear_input()
            print("已清空,未发送(加 --send 才会发)")
            return True

        op._paste_and_send = dry

    ok = op.send_reply(args.sender, args.text)
    print("[OK] 人类化回复完成" if ok else "[FAIL] 回复未完成,看上面日志")
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
