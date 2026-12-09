"""微信 4.x 人类化操作层(全屏坐标版)。

思路:先全屏截图,定位微信窗口的屏幕矩形,再在屏幕坐标里 OCR 找群聊会话、
发送人名字和头像,最后模拟人的动作:切群 -> 右击头像 -> 选「@」-> 输入 -> 发送。

对象划分:
    WeChatWindow   窗口矩形、全屏截图、置顶/前台、窗口消息点击
    ChatView       全屏图里裁出聊天区,找发送人及其头像(屏幕坐标)
    ContextMenu    右键头像后的菜单:定位菜单窗口、找「@」行、点选
    HumanOperator  把上述动作串成记录员的操作流程

正常环境用真实鼠标;鼠标注入被拦截时自动退回 PostMessage 窗口消息。
所有位置都来自当前全屏 OCR,窗口大小/位置变化不需要改代码。
"""

from __future__ import annotations

import contextlib
import logging
import math
import re
import time
from dataclasses import dataclass
from typing import Callable, Iterator, Optional, Sequence

from run_bot.config import settings

logger = logging.getLogger(__name__)

# 相对微信窗口矩形的比例
CHAT_RATIOS = (0.34, 0.06, 0.995, 0.81)  # 底边 81%:再高会裁掉贴着输入框的最后一条消息
SIDEBAR_RATIOS = (0.03, 0.08, 0.34, 0.98)
INPUT_RATIOS = (0.34, 0.81, 0.995, 0.99)

# 发送人名字左边界 -> 头像中心(96 DPI 校准值)
AVATAR_DX = 33
AVATAR_DY = 13
MENU_SEARCH_DX = 420
MENU_SEARCH_DY = 480
MENU_MAX_DISTANCE = 300  # 菜单项离右键位置很近;过大可能误点聊天区里的 @

TIMESTAMP_RE = re.compile(r"^\d{1,2}:\d{2}$")


@dataclass
class OcrLine:
    x: int
    y: int
    w: int
    h: int
    text: str
    score: float = 1.0

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2


@dataclass
class SenderAnchor:
    name: str
    name_y: int
    message_y: int
    avatar: tuple[int, int]  # 屏幕坐标


@dataclass
class MenuTarget:
    item: OcrLine
    hwnd: int = 0  # 菜单是独立窗口时用它发窗口消息


def _line_from_item(item, offset: tuple[int, int] = (0, 0)) -> OcrLine:
    box, text, score = item[0], item[1], item[2]
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    ox, oy = offset
    return OcrLine(
        x=int(min(xs)) + ox,
        y=int(min(ys)) + oy,
        w=int(max(xs) - min(xs)),
        h=int(max(ys) - min(ys)),
        text=str(text),
        score=float(score),
    )


def _message_line_below(lines: Sequence[OcrLine], index: int) -> Optional[OcrLine]:
    name = lines[index]
    for nxt in lines[index + 1:]:
        dy = nxt.y - name.y
        if dy < 5:
            continue
        if dy > 70:
            return None
        if TIMESTAMP_RE.match(nxt.text.strip()):
            continue  # 时间分割线可能插在名字和消息之间
        if name.x + 5 <= nxt.x <= name.x + 40:
            return nxt
        return None
    return None


def _is_sender_name(
    lines: Sequence[OcrLine], index: int, x0: int, width: int
) -> bool:
    """名字在聊天区左侧、下面紧跟缩进 5~40px 的消息。"""
    line = lines[index]
    rel_x = line.x - x0
    # 名字列随窗口宽度变化:窄窗口下会从 ~12% 移到 ~23%,上限放宽到 25%
    if not (width * 0.08 <= rel_x <= width * 0.25):
        return False
    text = line.text.strip()
    if not text or len(text) > 20:
        return False
    if text.startswith("@") or TIMESTAMP_RE.match(text):
        return False
    return _message_line_below(lines, index) is not None


def _avatar_similarity(screen, cx: int, cy: int, expected) -> float:
    """屏幕头像与解析时头像直方图的相似度;不同对象返回低分。"""
    import cv2
    import numpy as np

    h, w = screen.shape[:2]
    x1, y1 = max(0, cx - 20), max(0, cy - 20)
    x2, y2 = min(w, cx + 20), min(h, cy + 20)
    if x2 - x1 < 16 or y2 - y1 < 16:
        return 0.0
    try:
        crop = screen[y1:y2, x1:x2]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [12, 8], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        a = np.asarray(expected, dtype=np.float64)
        b = hist.flatten().astype(np.float64)
        a -= a.mean()
        b -= b.mean()
        denom = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
        return float(a.dot(b) / denom)
    except Exception:  # noqa: BLE001
        logger.debug("头像相似度计算失败", exc_info=True)
        return 0.0


def pick_sender_anchor(
    lines: Sequence[OcrLine],
    chat_rect: tuple[int, int, int, int],
    sender: str,
    near_y: Optional[int] = None,
    avatar_dx: int = AVATAR_DX,
    avatar_dy: int = AVATAR_DY,
) -> Optional[SenderAnchor]:
    """在屏幕坐标 OCR 结果里找 sender 最近一条可回复消息的头像。

    精确昵称优先;只有昵称长度 >=2 时才允许子串兜底。
    这样 "6" 不会匹配到 "671",不同成员不会被合并。
    """
    sender = (sender or "").strip()
    if not sender:
        return None
    x0, _, x1, _ = chat_rect
    width = x1 - x0

    def _search(allow_partial: bool) -> Optional[SenderAnchor]:
        best: Optional[SenderAnchor] = None
        best_score = math.inf
        for i, line in enumerate(lines):
            text = line.text.strip()
            if not text:
                continue
            exact = text == sender
            if not exact and not (
                allow_partial and len(sender) >= 2 and sender in text
            ):
                continue
            if not _is_sender_name(lines, i, x0, width):
                continue
            msg = _message_line_below(lines, i)
            if msg is None:
                continue
            score = abs(msg.y - near_y) if near_y is not None else -msg.y
            if exact:
                score -= 1_000_000  # 精确昵称优先
            if score < best_score:
                best_score = score
                best = SenderAnchor(
                    name=text,
                    name_y=line.y,
                    message_y=msg.y,
                    avatar=(line.x - avatar_dx, line.y + avatar_dy),
                )
        return best

    return _search(False) or _search(True)


def pick_menu_item(
    items: Sequence[OcrLine],
    click: tuple[int, int],
    predicate: Callable[[str], bool],
    max_distance: int = MENU_MAX_DISTANCE,
) -> Optional[OcrLine]:
    cx, cy = click
    best: Optional[OcrLine] = None
    best_dist = float(max_distance)
    for item in items:
        if not predicate(item.text.strip()):
            continue
        dist = math.hypot(item.cx - cx, item.cy - cy)
        if dist <= best_dist:
            best, best_dist = item, dist
    return best


def split_mention(text: str, sender: str = "") -> tuple[str, str]:
    if sender:
        prefix = "@" + sender
        if text.startswith(prefix):
            return sender, text[len(prefix):].lstrip()
    m = re.match(r"^@(\S+)\s+(.*)$", text, re.S)
    if m:
        return m.group(1), m.group(2)
    return "", text


def _rect_from_ratios(
    rect: tuple[int, int, int, int], ratios: tuple[float, float, float, float]
) -> tuple[int, int, int, int]:
    l, t, r, b = rect
    w, h = r - l, b - t
    x0, y0, x1, y1 = ratios
    return (
        l + int(w * x0), t + int(h * y0),
        l + int(w * x1), t + int(h * y1),
    )


def _ocr(channel):
    if channel._ocr is None:
        from rapidocr_onnxruntime import RapidOCR

        channel._ocr = RapidOCR(use_cls=False)
    return channel._ocr


def _run_ocr(channel, image):
    """和监听线程共用一把 OCR 锁,避免两个线程同时跑 ONNX 推理。"""
    engine = _ocr(channel)
    lock = getattr(channel, "_ocr_lock", None)
    if lock is None:
        return engine(image)
    with lock:
        return engine(image)


class WeChatWindow:
    """微信主窗口:屏幕矩形、全屏截图、置顶、窗口消息点击。"""

    def __init__(self, channel) -> None:
        self.channel = channel
        self.hwnd = 0

    def ensure(self) -> bool:
        self.hwnd = self.channel._find_window()
        return bool(self.hwnd)

    def rect(self) -> tuple[int, int, int, int]:
        import win32gui

        self.ensure()
        return win32gui.GetWindowRect(self.hwnd)

    def screen(self):
        """全屏截图(BGR),后续元素定位都在屏幕坐标里做。"""
        import numpy as np
        from PIL import ImageGrab

        return np.array(ImageGrab.grab())[:, :, ::-1]

    def foreground(self) -> bool:
        return self.ensure() and self.channel._force_foreground(self.hwnd)

    @contextlib.contextmanager
    def topmost(self) -> Iterator[None]:
        """操作期间把微信置顶;结束后把焦点还给原来的窗口。

        已经在前面时不再重复 ShowWindow/置顶/切前台,减少微信卡顿。
        """
        import win32con
        import win32gui

        self.ensure()
        prev = win32gui.GetForegroundWindow()
        already = prev == self.hwnd
        if not already:
            win32gui.ShowWindow(self.hwnd, win32con.SW_RESTORE)
            win32gui.SetWindowPos(
                self.hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
            )
            self.channel._force_foreground(self.hwnd)
        try:
            yield
        finally:
            if not already:
                try:
                    win32gui.SetWindowPos(
                        self.hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                        win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
                    )
                except Exception:  # noqa: BLE001
                    pass
                if prev and prev != self.hwnd and win32gui.IsWindow(prev):
                    try:
                        win32gui.SetForegroundWindow(prev)
                    except Exception:  # noqa: BLE001
                        pass

    def post_click(
        self, screen_point: tuple[int, int], right: bool = False, hwnd: int = 0
    ) -> None:
        """窗口消息点击(鼠标注入被拦截时的兜底)。

        菜单可能是临时窗口,点击前就已关闭;句柄失效时静默放弃,
        不能把 ScreenToClient 的 1400 异常抛到整个发送流程。
        """
        import win32api
        import win32gui

        target = hwnd or self.hwnd
        if not target or not win32gui.IsWindow(target):
            return
        try:
            cx, cy = win32gui.ScreenToClient(target, screen_point)
        except Exception:  # noqa: BLE001
            logger.debug("窗口消息点击失败:句柄已失效 hwnd=%s", target)
            return
        lp = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
        down, up, key = (
            (0x0204, 0x0205, 0x0002) if right else (0x0201, 0x0202, 0x0001)
        )
        try:
            win32api.PostMessage(target, 0x0200, 0, lp)
            win32api.PostMessage(target, down, key, lp)
            time.sleep(0.06)
            win32api.PostMessage(target, up, 0, lp)
        except Exception:  # noqa: BLE001
            logger.debug("窗口消息点击失败 hwnd=%s", target, exc_info=True)


class ChatView:
    """全屏图里裁出聊天区,定位标题、发送人和头像。"""

    def __init__(self, window: WeChatWindow) -> None:
        self.window = window
        self.lines: list[OcrLine] = []
        self.chat_rect = (0, 0, 0, 0)
        self.window_rect = (0, 0, 0, 0)
        self.screen = None

    def refresh(self) -> "ChatView":
        self.window_rect = self.window.rect()
        screen = self.window.screen()
        self.screen = screen
        x0, y0, x1, y1 = _rect_from_ratios(self.window_rect, CHAT_RATIOS)
        self.chat_rect = (x0, y0, x1, y1)
        crop = screen[y0:y1, x0:x1]
        result, _ = _run_ocr(self.window.channel, crop)
        self.lines = sorted(
            (_line_from_item(item, (x0, y0)) for item in result or []),
            key=lambda l: (l.y, l.x),
        )
        return self

    @property
    def header(self) -> str:
        top = self.chat_rect[1] + 30
        for line in self.lines:
            if line.y > top:
                break
            text = line.text.strip()
            if text and not TIMESTAMP_RE.match(text):
                return re.sub(r"\(\s*\d+\s*\)\s*$", "", text).strip()
        return ""

    def find_sender(self, sender: str, near_y: Optional[int] = None) -> Optional[SenderAnchor]:
        return pick_sender_anchor(self.lines, self.chat_rect, sender, near_y)

    def find_anchor_by_avatar(self, expected) -> Optional[SenderAnchor]:
        """不看昵称,按头像直方图在所有名字行里找最相似的人。

        用于昵称被 OCR 读成 -/— 变体、或同名成员并存时,直接以头像为准。
        """
        if expected is None or self.screen is None:
            return None
        x0, _, x1, _ = self.chat_rect
        width = x1 - x0
        best: Optional[SenderAnchor] = None
        best_sim = 0.0
        for i, line in enumerate(self.lines):
            if not _is_sender_name(self.lines, i, x0, width):
                continue
            msg = _message_line_below(self.lines, i)
            if msg is None:
                continue
            avatar = (line.x - AVATAR_DX, line.y + AVATAR_DY)
            sim = _avatar_similarity(self.screen, avatar[0], avatar[1], expected)
            if sim > best_sim:
                best_sim = sim
                best = SenderAnchor(
                    name=line.text.strip(),
                    name_y=line.y,
                    message_y=msg.y,
                    avatar=avatar,
                )
        if best is not None and best_sim >= 0.95:
            logger.info(
                "头像定位发送人: 匹配=%s 相似度=%.2f", best.name, best_sim
            )
            return best
        return None

    def input_lines(self) -> list[str]:
        screen = self.window.screen()
        x0, y0, x1, y1 = _rect_from_ratios(self.window_rect, INPUT_RATIOS)
        result, _ = _run_ocr(self.window.channel, screen[y0:y1, x0:x1])
        return [str(item[1]).strip() for item in result or [] if str(item[1]).strip()]


class ContextMenu:
    """右击头像后的菜单:定位菜单窗口,按「拍一拍上面一行」找 @ 项。"""

    def __init__(self, window: WeChatWindow) -> None:
        self.window = window

    def popup(self, click: tuple[int, int]) -> tuple[int, tuple[int, int, int, int]]:
        """找点击位置附近、属于微信的小弹出窗口。"""
        import win32gui
        import win32process

        self.window.ensure()
        pid = win32process.GetWindowThreadProcessId(self.window.hwnd)[1]
        best = (0, (0, 0, 0, 0))
        best_dist = 1e9
        found: list[tuple[int, tuple[int, int, int, int]]] = []

        def cb(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd) or hwnd == self.window.hwnd:
                    return
                _, p = win32process.GetWindowThreadProcessId(hwnd)
                if p != pid:
                    return
                cls = win32gui.GetClassName(hwnd)
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                if cls.startswith("Qt") and 0 < r - l < 500 and 0 < b - t < 500:
                    found.append((hwnd, (l, t, r, b)))
            except Exception:  # noqa: BLE001
                pass

        win32gui.EnumWindows(cb, None)
        for hwnd, rect in found:
            l, t, r, b = rect
            dist = math.hypot((l + r) / 2 - click[0], (t + b) / 2 - click[1])
            if dist < best_dist:
                best, best_dist = (hwnd, rect), dist
        return best

    def locate(self, click: tuple[int, int]) -> Optional[MenuTarget]:
        """返回 @ 菜单项(屏幕坐标)及菜单窗口 hwnd。"""
        import numpy as np
        from PIL import ImageGrab

        hwnd, rect = self.popup(click)
        if hwnd:
            # ImageGrab 返回 PIL Image,OCR 需要 numpy 数组;直接切片会 TypeError
            img = np.array(ImageGrab.grab(bbox=rect))[:, :, ::-1]
            result, _ = _run_ocr(self.window.channel, img)
            lines = sorted(
                (_line_from_item(item, (rect[0], rect[1])) for item in result or []),
                key=lambda l: (l.y, l.x),
            )
            pait = next(
                (l for l in lines if "拍一拍" in l.text),
                None,
            )
            if pait is not None:
                # “拍一拍”上一行不一定是 @,必须验证;点错项会导致输入框没有 @
                cands = [
                    l for l in lines
                    if pait.y - 70 < l.y < pait.y
                    and l.text.strip().startswith(("@", "＠"))
                ]
                if cands:
                    return MenuTarget(item=max(cands, key=lambda l: l.y), hwnd=hwnd)
            # 菜单窗口 OCR 不稳时,退回全屏找 @
        screen = self.window.screen()
        left = max(0, click[0] - MENU_SEARCH_DX)
        top = max(0, click[1] - MENU_SEARCH_DY)
        right = min(screen.shape[1], click[0] + MENU_SEARCH_DX)
        bottom = min(screen.shape[0], click[1] + MENU_SEARCH_DY)
        if right <= left or bottom <= top:
            return None
        region = screen[top:bottom, left:right]
        result, _ = _run_ocr(self.window.channel, region)
        items = [
            _line_from_item(item, (left, top)) for item in result or []
        ]
        item = pick_menu_item(
            items, click,
            lambda t: t.strip().startswith(("@", "＠")) and len(t.strip()) < 40,
        )
        return MenuTarget(item=item, hwnd=0) if item else None

    def close(self) -> None:
        import pyautogui

        pyautogui.press("esc")
        time.sleep(0.1)


class HumanOperator:
    """记录员的人类操作:切群、右击头像、选 @、输入、发送。"""

    def __init__(self, channel) -> None:
        self.channel = channel
        self.window = WeChatWindow(channel)
        self.menu = ContextMenu(self.window)

    # ---------- 切群 ----------

    def open_chat(self, name: str) -> bool:
        name = (name or "").strip()
        if not name:
            return False
        import pyautogui

        with self.window.topmost():
            screen = self.window.screen()
            rect = self.window.rect()
            x0, y0, x1, y1 = _rect_from_ratios(rect, SIDEBAR_RATIOS)
            result, _ = _run_ocr(self.channel, screen[y0:y1, x0:x1])
            lines = sorted(
                (_line_from_item(item, (x0, y0)) for item in result or []),
                key=lambda l: (l.y, l.x),
            )
            target = next((l for l in lines if name in l.text), None)
            if target is None:
                logger.warning("会话列表里没有找到「%s」", name)
                return False
            pyautogui.click(target.cx, target.cy)
            time.sleep(settings.wechat4_chat_delay)
            if name in ChatView(self.window).refresh().header:
                return True
            # 鼠标没生效:窗口消息兜底
            self.window.post_click((target.cx, target.cy))
            time.sleep(settings.wechat4_chat_delay)
            return name in ChatView(self.window).refresh().header

    # ---------- 回复 ----------

    def send_reply(
        self,
        sender: str,
        body: str,
        near_y: Optional[int] = None,
        expected_hist: Optional[tuple[float, ...]] = None,
    ) -> bool:
        if not sender:
            return False
        import pyautogui

        group = getattr(self.channel, "_group", "")
        with self.window.topmost():
            # 发送前用当前屏幕确认聊天没被切走;切走了先切回目标群,失败就取消
            view = ChatView(self.window).refresh()
            if group and group not in view.header:
                logger.warning(
                    "回复前当前聊天是「%s」,切回目标群「%s」",
                    view.header or "(空)", group,
                )
                if not self.open_chat(group):
                    logger.warning("未能切回目标群「%s」,取消回复", group)
                    return False
                view = ChatView(self.window).refresh()
                if group not in view.header:
                    logger.warning(
                        "切回后聊天仍不是目标群「%s」,取消回复",
                        view.header or "(空)",
                    )
                    return False

            # 专用小号:直接清空输入框,省掉一次整块输入区 OCR(约 1.3s)
            self.clear_input()
            target = None
            for attempt in range(3):
                if attempt > 0:
                    view = ChatView(self.window).refresh()
                anchor = None
                if expected_hist is not None:
                    # 优先按头像找人:昵称的 -/— 变体、同名成员都不会找错
                    anchor = view.find_anchor_by_avatar(expected_hist)
                if anchor is None:
                    anchor = view.find_sender(sender, near_y)
                if anchor is None:
                    logger.info("第 %d 次未找到发送人「%s」", attempt + 1, sender)
                    time.sleep(0.2)
                    continue
                # 昵称可能重名/读错,再用头像直方图核对一次锚点
                if expected_hist is not None and view.screen is not None:
                    sim = _avatar_similarity(
                        view.screen, anchor.avatar[0], anchor.avatar[1], expected_hist
                    )
                    if sim < 0.95:
                        logger.warning(
                            "锚点头像不匹配(%.2f),可能找错人,跳过 name=%s",
                            sim, anchor.name,
                        )
                        continue
                logger.info(
                    "人类化回复: 请求=%s 匹配=%s avatar=%s",
                    sender, anchor.name, anchor.avatar,
                )
                pyautogui.rightClick(*anchor.avatar)
                time.sleep(settings.wechat4_menu_delay)
                target = self.menu.locate(anchor.avatar)
                if target is None:
                    self.window.post_click(anchor.avatar, right=True)
                    time.sleep(settings.wechat4_menu_delay)
                    target = self.menu.locate(anchor.avatar)
                if target is not None:
                    break
                self.menu.close()
                time.sleep(0.3)
            if target is None:
                logger.warning("右键菜单里没找到 @ 项")
                self.menu.close()
                return False

            item = target.item
            mentioned = False
            for mention_attempt in range(2):
                if mention_attempt > 0:
                    # 这一次 @ 没插进去:清空输入,重新右击头像、重新找菜单项再点
                    self.menu.close()
                    self.clear_input()
                    pyautogui.rightClick(*anchor.avatar)
                    time.sleep(settings.wechat4_menu_delay)
                    target = self.menu.locate(anchor.avatar)
                    if target is None:
                        break
                    item = target.item
                logger.info("菜单项: %r", item.text)
                pyautogui.click(item.cx, item.cy)
                # 菜单是临时窗口,点击后句柄会失效;只重试输入框 OCR,
                # 不再向已关闭的菜单窗口补发消息(否则 ScreenToClient 1400)。
                for _ in range(4):
                    time.sleep(settings.wechat4_mention_delay)
                    if self._input_has_mention(sender):
                        mentioned = True
                        break
                if mentioned:
                    break
            if not mentioned:
                # 菜单项已确认是 @,只是输入框 OCR 没认出来。此时继续粘贴发送,
                # 至少不会因为 OCR 误判把已经插入的 @ 清掉、再退回纯文本。
                logger.warning(
                    "未确认输入框出现 @%s,但菜单项已是 @,继续发送", sender
                )

            if not self._paste_and_send(body):
                return False
            logger.info("已发送人类化回复 %d 字", len(body))
            return True

    def clear_input(self) -> None:
        import pyautogui
        import win32gui

        if not self.window.ensure():
            return
        # 已在 topmost() 里切过前台时不重复强制前台(每次约 0.4s)
        if win32gui.GetForegroundWindow() != self.window.hwnd:
            self.window.foreground()
        l, t, r, b = self.window.rect()
        x, y = l + int((r - l) * 0.66), t + int((b - t) * 0.84)
        pyautogui.click(x, y)
        time.sleep(0.2)
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.05)
        pyautogui.press("delete")
        time.sleep(0.2)

    # ---------- 内部 ----------

    def _paste_and_send(self, body: str) -> bool:
        import pyautogui
        import pyperclip
        import win32gui

        pyperclip.copy(body)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.2)
        if win32gui.GetForegroundWindow() != self.window.hwnd:
            logger.warning("粘贴后焦点被抢,取消发送")
            return False
        pyautogui.press("enter")
        time.sleep(0.4)
        return True

    def _input_lines(self) -> list[str]:
        self.window.ensure()
        screen = self.window.screen()
        x0, y0, x1, y1 = _rect_from_ratios(self.window.rect(), INPUT_RATIOS)
        result, _ = _run_ocr(self.window.channel, screen[y0:y1, x0:x1])
        return [
            str(item[1]).strip()
            for item in result or []
            if str(item[1]).strip()
        ]

    def _input_has_text(self) -> bool:
        return any("语音输入" not in t for t in self._input_lines())

    def _input_has_mention(self, sender: str = "") -> bool:
        # @ 提及在输入框里可能被 OCR 读成蓝色卡片,只看到昵称看不到 @;
        # 两种都算,减少“明明插入成功却被判失败”。
        return any(
            "@" in t or (sender and sender in t)
            for t in self._input_lines()
        )
