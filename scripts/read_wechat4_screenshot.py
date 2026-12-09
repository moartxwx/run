"""微信 4.x 截图 OCR 原型(只读,不发消息)。

不依赖微信 UI 自动化树,直接截取当前微信窗口右侧聊天区,
用本地 RapidOCR 识别文字与坐标,用于验证“截图 + OCR”通道是否可行。

前置:
1. PC 微信 4.x 已登录,目标群聊窗口已打开并保持可见;
2. 已安装依赖:pip install rapidocr_onnxruntime

用法:
    python scripts/read_wechat4_screenshot.py
"""

from __future__ import annotations

import ctypes
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CROP_PATH = ROOT / "data" / "wechat4_chat_crop.png"


def find_wechat_hwnd() -> int:
    import win32gui

    for cls in ("Qt51514QWindowIcon",):
        hwnd = win32gui.FindWindow(cls, "微信")
        if hwnd:
            return hwnd
        hwnd = win32gui.FindWindow(cls, "Weixin")
        if hwnd:
            return hwnd
    return 0


def capture_chat_area() -> Path:
    import win32con
    import win32gui
    from PIL import ImageGrab

    ctypes.windll.user32.SetProcessDPIAware()
    hwnd = find_wechat_hwnd()
    if not hwnd:
        raise RuntimeError("未找到微信窗口,请先登录 PC 微信并打开群聊")

    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.8)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.8)

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    img = ImageGrab.grab(bbox=(left, top, right, bottom))
    w, h = img.size
    # 右侧聊天区:去掉左侧会话列表和底部输入框
    box = (int(w * 0.34), int(h * 0.05), int(w * 0.995), int(h * 0.72))
    crop = img.crop(box)
    CROP_PATH.parent.mkdir(parents=True, exist_ok=True)
    crop.save(CROP_PATH)
    print(f"窗口 {w}x{h},聊天区截图: {CROP_PATH} ({crop.size[0]}x{crop.size[1]})")
    return CROP_PATH


def ocr_lines(path: Path) -> list[tuple[int, int, str, float]]:
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()
    result, _ = engine(str(path))
    lines: list[tuple[int, int, str, float]] = []
    for item in result or []:
        box, text, score = item[0], item[1], item[2]
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        lines.append((int(min(xs)), int(min(ys)), str(text), float(score)))
    lines.sort(key=lambda x: (x[1], x[0]))
    return lines


def main() -> int:
    try:
        path = capture_chat_area()
    except Exception as e:
        print(f"[FAIL] 截图失败: {e}")
        return 2
    try:
        lines = ocr_lines(path)
    except ImportError as e:
        print(f"[FAIL] 未安装 OCR 依赖: {e}")
        print("请执行: .venv\\Scripts\\pip install rapidocr_onnxruntime -i https://pypi.tuna.tsinghua.edu.cn/simple")
        return 3
    except Exception as e:
        print(f"[FAIL] OCR 失败: {e}")
        return 4

    print("=" * 60)
    print(f"识别到 {len(lines)} 行(按位置排序):")
    for x, y, text, score in lines:
        print(f"  x={x:4d} y={y:4d} score={score:.2f}  {text}")
    print("=" * 60)
    print("如果文字识别正常,下一步可据此解析发送人/消息。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
