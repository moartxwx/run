"""微信 4.x 截图通道:一次性回复测试。

会真的向当前打开的群聊发送一条帮助文本。
流程:WGC 后台截图 -> 切前台 -> 点输入框 -> 粘贴 -> Enter -> 切回原窗口 -> 再截图。
"""

from __future__ import annotations

import ctypes
import time
import win32gui
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOT = ROOT / "data" / "wechat4_after_send.png"
HELP = """🏃 跑步打卡机器人使用说明

• 打卡:发送「打卡 5公里 30分钟」
• 补打卡:发送「打卡 昨天 5公里」
• 统计:发送「统计」查看个人累计/本周/本月
• 排行:发送「排行」或「排行 本月」「排行 总」
• 连续:发送「连续」查看连续打卡天数
• 同一天可以多次打卡,同一张截图只算一次"""


def find_hwnd() -> int:
    return win32gui.FindWindow("Qt51514QWindowIcon", "微信")


def capture(hwnd: int, path: Path) -> tuple[int, int]:
    from windows_capture import Frame, InternalCaptureControl, WindowsCapture

    cap = WindowsCapture(
        cursor_capture=False, draw_border=False, window_hwnd=hwnd,
        minimum_update_interval=300,
    )
    size: list[tuple[int, int]] = []

    @cap.event
    def on_frame_arrived(frame: Frame, control: InternalCaptureControl):
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.save_as_image(str(path))
        size.append((frame.width, frame.height))
        control.stop()

    @cap.event
    def on_closed():
        pass

    control = cap.start_free_threaded()
    control.wait()
    return size[0] if size else (0, 0)


def main() -> int:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    hwnd = find_hwnd()
    if not hwnd:
        print("[FAIL] 未找到微信窗口")
        return 2

    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR
    import pyautogui
    import pyperclip

    w, h = capture(hwnd, ROOT / "data" / "wechat4_before_send.png")
    print(f"[1] 发送前截图 {w}x{h}")

    prev = win32gui.GetForegroundWindow()
    win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
    for _ in range(3):
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception as e:
            print("[WARN] SetForegroundWindow:", e)
        time.sleep(0.4)
        if win32gui.GetForegroundWindow() == hwnd:
            break

    if win32gui.GetForegroundWindow() != hwnd:
        print("[FAIL] 无法把微信切到前台,已中止,未发送任何内容")
        return 3

    cw, ch = win32gui.GetClientRect(hwnd)[2:]
    x, y = win32gui.ClientToScreen(hwnd, (int(cw * 0.66), int(ch * 0.84)))
    print(f"[2] 点击输入框 client=({int(cw * 0.66)},{int(ch * 0.84)}) screen=({x},{y})")
    pyautogui.click(x, y)
    time.sleep(0.3)
    if win32gui.GetForegroundWindow() != hwnd:
        print("[FAIL] 点击后微信不在前台,已中止,未发送任何内容")
        return 4

    pyperclip.copy(HELP)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.4)
    pyautogui.press("enter")
    print("[3] 已按 Enter 发送")
    time.sleep(1.5)

    try:
        win32gui.SetForegroundWindow(prev)
    except Exception:
        pass

    capture(hwnd, SHOT)
    print(f"[4] 发送后截图: {SHOT}")

    # OCR 验证
    img = Image.open(SHOT)
    iw, ih = img.size
    crop = img.crop((int(iw * 0.30), int(ih * 0.08), int(iw * 0.995), int(ih * 0.75)))
    tmp = ROOT / "data" / "wechat4_after_crop.png"
    crop.save(tmp)
    engine = RapidOCR()
    result, _ = engine(str(tmp))
    print("[5] 发送后聊天区 OCR:")
    for item in result or []:
        box, text, score = item[0], item[1], item[2]
        y0 = int(min(p[1] for p in box))
        x0 = int(min(p[0] for p in box))
        print(f"  x={x0:4d} y={y0:4d} score={score:.2f}  {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
