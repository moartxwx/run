"""微信 4.x 截图 OCR 通道(实验性 RPA)。

不依赖微信 UI 自动化树,也不注入进程:
- 用 Windows Graphics Capture 后台抓取微信窗口(被其他窗口遮挡也能抓);
- 用 RapidOCR 在本地识别聊天区文字与坐标;
- 解析出「发送人 + 消息」;默认只处理 @机器人 的群消息,
  开启触发词/接话/复读后也解析普通群消息(见 .env.example);
- 回复时模拟键鼠:切前台 → 点输入框 → 粘贴 → Enter → 切回原窗口。

限制:
- 微信窗口必须保持运行且未最小化(可以被遮挡);
- 发送人只有群昵称,没有 wxid;
- 暂不支持图片打卡;
- 布局变化/微信升级可能导致解析失效。
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import queue
import re
import sys
import threading
import time
from difflib import SequenceMatcher
from dataclasses import dataclass
from typing import Optional

# Windows 高 DPI:必须在 pyautogui / 截图前设置,否则坐标会错位。
if sys.platform == "win32":
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

from run_bot.channel.base import IMAGE, TEXT, Channel, IncomingMessage, MessageHandler
from run_bot.config import settings
from run_bot.core.events import record_event

logger = logging.getLogger(__name__)

WINDOW_CLASS = "Qt51514QWindowIcon"
WINDOW_TITLES = ("微信", "Weixin")
TIMESTAMP_RE = re.compile(r"^\d{1,2}:\d{2}$")
HEADER_COUNT_RE = re.compile(r"\(\s*\d+\s*\)\s*$")
NEW_MESSAGE_RE = re.compile(r"^\d+\s*条新消息$")

# 群聊里不带 @ 时也响应的命令(仅 WECHAT4_AT_ONLY=false 时使用)
COMMAND_PREFIXES = (
    "打卡", "补打卡", "跑步打卡", "晨跑打卡", "夜跑打卡",
    "统计", "我的统计", "个人统计", "我的数据", "数据",
    "排行", "排名", "排行榜", "榜单",
    "连续", "连续打卡", "streak",
    "帮助", "help", "?", "？",
)


@dataclass
class OcrLine:
    """OCR 识别出的一行文字及位置(坐标为聊天区裁剪图内的像素)。"""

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
class Command:
    sender: str
    text: str
    line: OcrLine
    timestamp: str = ""
    mentioned: bool = True
    sender_line: Optional[OcrLine] = None   # 名字行,用于截取头像
    avatar_hist: Optional[tuple[float, ...]] = None  # 发送人头像颜色直方图


@dataclass
class ImageBubble:
    x: int
    y: int
    w: int
    h: int


def _bubble_has_number_text(lines: list[OcrLine], bubble: ImageBubble) -> bool:
    """图片气泡内部是否有带数字的文字(运动截图一定有距离/时间/配速)。

    表情包/贴纸通常没有文字,用这个过滤掉,避免把表情当截图识别。
    """
    for line in lines:
        if line.y < bubble.y + 20:          # 跳过顶部发送人名字
            continue
        if line.y > bubble.y + bubble.h:
            continue
        if not (bubble.x - 5 <= line.x <= bubble.x + bubble.w):
            continue
        if re.search(r"\d", line.text):
            return True
    return False


def detect_image_bubbles(
    crop, min_w: int = 140, min_h: int = 120
) -> list[ImageBubble]:
    """在聊天区截图里找大块彩色/深色区域,作为图片气泡候选。

    过滤头像、表情、文字气泡;只保留左侧(别人发的)图片。
    """
    import cv2
    import numpy as np

    h, w = crop.shape[:2]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    # 彩色或明显偏暗的像素;浅灰聊天背景和白色文字气泡不会被选中
    mask = ((hsv[:, :, 1] > 45) | (hsv[:, :, 2] < 165)).astype(np.uint8) * 255
    # 去掉头像列,避免头像和图片气泡被合并成一个框
    mask[:, : int(w * 0.08)] = 0
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[list[int]] = []
    for c in contours:
        x, y, bw, bh = cv2.boundingRect(c)
        if bw < min_w or bh < min_h:
            continue
        # 只接受左侧头像列的图片气泡;右侧绿色回复气泡/自己的消息从更右边开始
        if x < w * 0.06 or x > w * 0.22:
            continue
        # 自己发的消息右对齐:长文本会折行到左侧,但气泡右边缘仍贴近聊天区右侧。
        # 别人的图片气泡不会占满整行,用右边缘排除自己的长回复。
        if x + bw > w * 0.90:
            continue
        # 自己的微信绿色气泡整块偏绿;长回复里有数字,不能只靠"含数字"判断。
        bubble = hsv[y:y + bh, x:x + bw]
        if bubble.size:
            hh, ss, vv = bubble[:, :, 0], bubble[:, :, 1], bubble[:, :, 2]
            green = (hh >= 35) & (hh <= 75) & (ss > 80) & (vv > 140)
            if green.mean() > 0.45:
                continue
        # 文字气泡只有文字像素命中,覆盖率低;运动截图/照片覆盖率高。
        # 别人的长文字气泡即使含数字也不会被当成图片。
        coverage = mask[y:y + bh, x:x + bw].mean() / 255.0
        if coverage < 0.30:
            continue
        if y < h * 0.03 or y + bh > h * 1.02:
            continue
        boxes.append([x, y, x + bw, y + bh])

    # 图片内部文字/色块可能被拆成多个轮廓,合并相近的框
    changed = True
    while changed and boxes:
        changed = False
        merged: list[list[int]] = []
        for box in boxes:
            for other in merged:
                if not (
                    box[2] + 15 < other[0]
                    or other[2] + 15 < box[0]
                    or box[3] + 15 < other[1]
                    or other[3] + 15 < box[1]
                ):
                    other[0] = min(other[0], box[0])
                    other[1] = min(other[1], box[1])
                    other[2] = max(other[2], box[2])
                    other[3] = max(other[3], box[3])
                    changed = True
                    break
            else:
                merged.append(box)
        boxes = merged

    result = [
        ImageBubble(x=b[0], y=b[1], w=b[2] - b[0], h=b[3] - b[1])
        for b in boxes
        if b[2] - b[0] >= min_w and b[3] - b[1] >= min_h
    ]
    result.sort(key=lambda b: b.y)
    return result


def _nearest_timestamp(lines: list[OcrLine], y: int, width: int) -> str:
    """找命令附近最近的一条时间分割线(如 18:15),用于区分重复文字的新旧消息。"""
    best = ""
    best_dist = 10**9
    for line in lines:
        text = line.text.strip()
        if not TIMESTAMP_RE.match(text):
            continue
        if not (width * 0.35 <= line.x <= width * 0.65):
            continue
        dist = abs(line.y - y)
        if dist < best_dist and dist <= 260:
            best, best_dist = text, dist
    return best


def _is_command_text(text: str) -> bool:
    t = text.strip().lstrip("，,。.!！:：")
    return any(t.startswith(p) for p in COMMAND_PREFIXES)


_PERSON_STOP_WORDS = (
    "配速", "距离", "时长", "心率", "消耗", "千卡", "公里", "分钟", "步频", "步幅",
    "运动", "跑步", "轨迹", "地图", "天气", "平均", "总计", "数据",
)


def _looks_like_person_name(text: str) -> bool:
    """粗过滤:排除图片里的数字/配速/运动 App 文案,只保留像群昵称的短文本。"""
    t = text.strip().strip(":：")
    if not (2 <= len(t) <= 20):
        return False
    if t.startswith("@") or TIMESTAMP_RE.match(t) or _is_command_text(t):
        return False
    if not re.search(r"[一-鿿A-Za-z]", t):
        return False
    if re.fullmatch(r"[\d\s,.:%+\-/]+", t):
        return False
    if any(w in t for w in _PERSON_STOP_WORDS):
        return False
    return True


_SENDER_LOOKAHEAD_PX = 70   # 名字行下方多远内找消息行
_SENDER_STALE_PX = 220      # 消息距最近名字行超过这个距离,不再沿用
_AVATAR_DX = 33             # 名字行 -> 头像中心
_AVATAR_DY = 13
_DASH_VARIANTS_RE = re.compile(r"[—–－]")


def _canonical_sender(name: str) -> str:
    """昵称里的长横线/短横线统一成 '-',避免 OCR 变体被当成不同人。"""
    name = re.sub(r"\s+", " ", (name or "").strip())
    return _DASH_VARIANTS_RE.sub("-", name)
_AVATAR_SIM_THRESHOLD = 0.95  # 头像颜色直方图相似度阈值


def _avatar_hist(frame, cx: int, cy: int) -> Optional[tuple[float, ...]]:
    """截取头像,返回 HSV 颜色直方图(L2 归一化);失败返回 None。

    直方图对裁剪位置的小幅抖动不敏感(实测同一头像偏移 2~4px 相似度仍 >0.98),
    比逐像素 dHash 更适合做头像身份判断。
    """
    import cv2

    h, w = frame.shape[:2]
    x1, y1 = max(0, cx - 20), max(0, cy - 20)
    x2, y2 = min(w, cx + 20), min(h, cy + 20)
    if x2 - x1 < 16 or y2 - y1 < 16:
        return None
    crop = frame[y1:y2, x1:x2]
    try:
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [12, 8], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        return tuple(float(v) for v in hist.flatten())
    except Exception:  # noqa: BLE001
        logger.debug("头像直方图计算失败", exc_info=True)
        return None


def _hist_similarity(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """两个 L2 归一化直方图的相关系数(-1~1)。"""
    import numpy as np

    va = np.asarray(a, dtype=np.float64)
    vb = np.asarray(b, dtype=np.float64)
    va = va - va.mean()
    vb = vb - vb.mean()
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb)) or 1.0
    return float(va.dot(vb) / denom)


def _sender_message_y(lines: list[OcrLine], i: int, width: int) -> Optional[int]:
    """判断当前行是不是发送人,返回其消息行的 y;不是则返回 None。

    OCR 里时间分割线(21:40)可能排在名字行和消息行之间,遇到时跳过,
    否则名字会被误判失败,导致后续消息沿用上一个人的名字。
    """
    line = lines[i]
    text = line.text.strip()
    if not text or len(text) > 20:
        return None
    if text.startswith("@") or TIMESTAMP_RE.match(text) or _is_command_text(text):
        return None
    # 引用消息块常显示成「许博涵: 原消息」,不是发送人名字行
    if ":" in text or "：" in text:
        return None
    # 名字列随窗口宽度变化:窄窗口下会从 ~12% 移到 ~23%,上限放宽到 25%
    if not (width * 0.08 <= line.x <= width * 0.25):
        return None
    for nxt in lines[i + 1:]:
        dy = nxt.y - line.y
        if dy < 5:
            continue
        if dy > _SENDER_LOOKAHEAD_PX:
            return None
        if TIMESTAMP_RE.match(nxt.text.strip()):
            continue  # 时间分割线插在名字和消息之间,跳过继续找
        # 消息气泡相对名字向右缩进几个像素
        if line.x + 5 <= nxt.x <= line.x + 40:
            return nxt.y
        return None
    return None


def parse_commands(
    lines: list[OcrLine],
    self_name: str,
    width: int,
    at_only: bool = True,
    min_y: int = 0,
    all_text: bool = False,
) -> list[Command]:
    """把 OCR 行解析成需要机器人处理的命令。

    min_y: 只处理该 y 坐标以下的命令(聊天区底部的新消息区),
           避免把仍留在屏幕上的历史命令当成新命令。
    all_text: 除 @ 消息外,把普通群消息也交给 Bot(触发词/接话/复读需要),
           这些消息的 mentioned=False。
    """
    if not self_name:
        return []
    lines = sorted(lines, key=lambda l: (l.y, l.x))
    own_x = width * 0.30
    result: list[Command] = []
    last_sender = ""
    last_sender_y = -1
    last_sender_line: Optional[OcrLine] = None
    for i, line in enumerate(lines):
        text = line.text.strip()
        if not text:
            continue
        if line.y < 30:                       # 群名标题
            continue
        if TIMESTAMP_RE.match(text):          # 时间分割线
            continue
        if line.x > own_x:                    # 自己发的消息(右对齐)或输入区
            continue
        if line.x < width * 0.06:             # 头像/杂讯
            continue
        sender_msg_y = _sender_message_y(lines, i, width)
        if sender_msg_y is not None:
            last_sender = text
            last_sender_y = sender_msg_y
            last_sender_line = line
            continue
        if line.y < min_y:                    # 只处理底部新消息区
            continue
        # 距最近一次识别到的名字太远,不再沿用,避免把别人的消息算到旧名字头上
        if last_sender and (
            last_sender_y < 0 or line.y - last_sender_y > _SENDER_STALE_PX
        ):
            last_sender, last_sender_y = "", -1
            last_sender_line = None

        m = re.search(r"@\s*" + re.escape(self_name) + r"\s*", text)
        if m:
            mentioned, payload = True, text[m.end():].strip()
        elif not at_only and _is_command_text(text):
            # 普通模式下不带 @ 的指令照样处理
            mentioned, payload = True, text
        elif all_text:
            # 没叫它:交给 Bot 判断触发词/复读/接话
            mentioned, payload = False, text
        else:
            continue
        result.append(
            Command(
                sender=_canonical_sender(last_sender or "未知"),
                text=payload,
                line=line,
                timestamp=_nearest_timestamp(lines, line.y, width),
                mentioned=mentioned,
                sender_line=last_sender_line,
            )
        )
    return result


def parse_header(lines: list[OcrLine]) -> str:
    """从聊天区顶部读群名,去掉末尾的 (人数)。"""
    for line in sorted(lines, key=lambda l: l.y):
        if line.y > 30:
            break
        text = line.text.strip()
        if text and not TIMESTAMP_RE.match(text):
            return HEADER_COUNT_RE.sub("", text).strip()
    return ""


class Wechat4Channel:
    """微信 4.x 截图 OCR 通道。"""

    name = "wechat4"

    def __init__(
        self,
        group: Optional[str] = None,
        self_name: Optional[str] = None,
        poll_seconds: Optional[float] = None,
        at_only: Optional[bool] = None,
        forward_all_text: Optional[bool] = None,
    ) -> None:
        self._group = group if group is not None else settings.wechat4_group
        self._self_name = (
            self_name if self_name is not None else settings.wechat4_self_name
        )
        self._poll = poll_seconds if poll_seconds is not None else settings.wechat4_poll_seconds
        self._at_only = at_only if at_only is not None else settings.wechat4_at_only
        # 未 @ 的群文字是否也解析(触发词/接话/复读需要);None=按配置动态判断
        self._forward_all_text = forward_all_text
        self._on_message: Optional[MessageHandler] = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._hwnd = 0
        self._last_header = ""
        # 命令签名 -> 最近处理时间;去重不再依赖屏幕位置(回复会让消息上滚)
        self._seen_sig: dict[str, float] = {}
        # 最近命令的归一化文本 + 发送人头像直方图,用于 OCR 抖动时的模糊去重
        self._recent_cmds: list[
            tuple[str, str, Optional[tuple[float, ...]], float]
        ] = []
        # 头像直方图 -> 昵称投票,用于纠正 OCR 读错的名字
        self._avatar_profiles: list[tuple[tuple[float, ...], dict[str, int]]] = []
        # 图片 dHash -> 处理时间,全局去重(同一张截图被重复检测/换马甲)
        self._seen_image_hashes: dict[str, float] = {}
        self._last_image_at = 0.0
        self._baseline_done = False
        self._image_baseline_done = False
        self._last_frame = None
        self._crop_box = (0, 0, 0, 0)
        self._last_error_log = 0.0
        self._ocr = None
        # OCR 推理不是线程安全的:监听线程和发送线程共用一把锁
        self._ocr_lock = threading.Lock()
        # 常驻截图会话:反复 start/stop WGC 会拖慢甚至卡住窗口渲染
        self._capture_lock = threading.Lock()
        self._capture = None
        self._capture_control = None
        self._capture_hwnd = 0
        self._capture_ready = threading.Event()
        self._latest_frame = None
        self._frame_lock = threading.Lock()
        self._operator = None
        self._reply_context: Optional[Command] = None
        self._last_open_attempt = 0.0
        self._header_mismatch = 0
        # 发送队列:OCR 轮询线程只入队,发送线程串行执行,避免发送时堵住监听
        self._send_queue: queue.Queue = queue.Queue()
        self._send_thread: Optional[threading.Thread] = None
        # 处理队列:LLM/业务在独立线程跑,OCR 轮询不被模型调用卡住
        self._process_queue: queue.Queue = queue.Queue()
        self._process_thread: Optional[threading.Thread] = None

    # ---------- Channel 接口 ----------

    def start(self, on_message: MessageHandler) -> None:
        self._on_message = on_message
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="wechat4-loop", daemon=True)
        self._thread.start()
        self._ensure_send_thread()
        self._ensure_process_thread()

    def stop(self) -> None:
        self._running = False
        with self._capture_lock:
            self._stop_capture()
        self._send_queue.put(None)
        self._process_queue.put(None)

    def _ensure_send_thread(self) -> None:
        if self._send_thread is None or not self._send_thread.is_alive():
            self._send_thread = threading.Thread(
                target=self._send_loop, name="wechat4-send", daemon=True
            )
            self._send_thread.start()

    def _ensure_process_thread(self) -> None:
        if self._process_thread is None or not self._process_thread.is_alive():
            self._process_thread = threading.Thread(
                target=self._process_loop, name="wechat4-process", daemon=True
            )
            self._process_thread.start()

    def _process_loop(self) -> None:
        """业务/LLM 处理线程:逐条处理,不阻塞 OCR 轮询。"""
        while True:
            cmd = self._process_queue.get()
            started = time.time()
            try:
                if cmd is None:
                    return
                self._dispatch(cmd)
            except Exception:  # noqa: BLE001
                logger.exception("处理命令失败")
            finally:
                if cmd is not None:
                    logger.info(
                        "处理命令耗时 %.2fs sender=%s", time.time() - started, cmd.sender
                    )
                self._process_queue.task_done()

    def send_text(self, chat_id: str, text: str, is_group: bool) -> None:
        if not text:
            return
        if self._group and chat_id and chat_id != self._group:
            logger.warning("wechat4 只支持当前打开的群(%s),忽略发送到 %s", self._group, chat_id)
            return
        if self._last_header and self._group and self._group not in self._last_header:
            logger.warning("当前微信聊天不是目标群(%s),取消发送", self._group)
            return

        from run_bot.channel.wechat4_human import split_mention

        ctx = self._reply_context
        mention, body = split_mention(text, ctx.sender if ctx else "")
        # cmd.line.y 是截图裁剪坐标,与 ChatView 的屏幕坐标不一致,
        # 传下去会把“最近消息”选错;不传,让锚点按头像/最底部消息选。
        near_y = None
        avatar_hist = ctx.avatar_hist if ctx else None
        self._ensure_send_thread()
        self._send_queue.put((mention, body, near_y, text, avatar_hist))

    def _send_loop(self) -> None:
        """串行发送:一次只做一条,不阻塞 OCR 轮询线程。"""
        while True:
            job = self._send_queue.get()
            started = time.time()
            mention = ""
            try:
                if job is None:
                    return
                mention, body, near_y, fallback, expected_hist = job
                if self._operator is not None and mention:
                    try:
                        if self._operator.send_reply(
                            mention, body, near_y, expected_hist
                        ):
                            continue
                    except Exception:  # noqa: BLE001
                        logger.exception("人类化 @ 回复异常,回退纯文本")
                    logger.warning("人类化 @ 回复未完成,回退纯文本发送")
                # 回退发送前再确认一次群名,避免把回复发到别的聊天。
                # 必须用当前屏幕(置顶后 ImageGrab)重读:常驻截图的“最新帧”
                # 可能还是用户切走前的旧画面,拿它判断会把回复发到错误聊天。
                if self._group and self._operator is not None:
                    try:
                        from run_bot.channel.wechat4_human import ChatView

                        with self._operator.window.topmost():
                            header = ChatView(self._operator.window).refresh().header
                    except Exception:  # noqa: BLE001
                        logger.exception("发送前校验目标群失败")
                        header = ""
                    if self._group not in header:
                        logger.warning(
                            "发送前聊天不是目标群「%s」(当前「%s」),放弃发送",
                            self._group, header or "(空)",
                        )
                        record_event(
                            "send_failed", channel=self.name,
                            reason=f"wrong chat: {header or '(空)'}",
                        )
                        continue
                try:
                    # 焦点被抢/粘贴失败时重试一次;发送前会 ctrl+a 清空,不会重复贴
                    for attempt in range(2):
                        try:
                            self._send_via_keyboard(fallback)
                            break
                        except Exception as e:  # noqa: BLE001
                            logger.warning(
                                "回退发送失败(第 %d/2 次): %s", attempt + 1, e
                            )
                            if attempt == 1:
                                raise
                            time.sleep(0.5)
                except Exception as e:  # noqa: BLE001
                    logger.exception("wechat4 发送失败")
                    record_event(
                        "send_failed", channel=self.name, reason=str(e)
                    )
            finally:
                if job is not None:
                    logger.info(
                        "发送流程耗时 %.2fs mention=%s",
                        time.time() - started, mention,
                    )
                self._send_queue.task_done()

    def download_image(self, image_ref: str) -> bytes:
        from pathlib import Path

        path = Path(image_ref)
        if not path.is_file():
            raise RuntimeError(f"图片文件不存在: {image_ref}")
        return path.read_bytes()

    def get_member_name(self, user_id: str, chat_id: Optional[str] = None) -> Optional[str]:
        return user_id or None

    def get_group_name(self, chat_id: str) -> Optional[str]:
        return chat_id or None

    def _listens_all(self) -> bool:
        """未 @ 的群文字是否也交给 Bot(触发词/接话/复读需要)。"""
        if self._forward_all_text is not None:
            return self._forward_all_text
        return settings.bot_needs_unaddressed

    def _attach_avatar_histograms(self, commands: list[Command]) -> None:
        """用名字行旁边的头像算颜色直方图,身份判断不只看昵称。"""
        frame = self._last_frame
        if frame is None:
            return
        x0, y0 = self._crop_box[0], self._crop_box[1]
        for cmd in commands:
            if cmd.sender_line is None:
                continue
            cx = x0 + cmd.sender_line.x - _AVATAR_DX
            cy = y0 + cmd.sender_line.y + _AVATAR_DY
            cmd.avatar_hist = _avatar_hist(frame, cx, cy)
            if cmd.avatar_hist is not None:
                self._resolve_sender(cmd)

    def _resolve_sender(self, cmd: Command) -> None:
        """头像直方图 + 昵称投票:纠正 OCR 读错的名字,但不同头像不合并。"""
        hist = cmd.avatar_hist
        if hist is None or not cmd.sender or cmd.sender == "未知":
            return
        best_idx = -1
        best_sim = 0.0
        for idx, (other_hist, _names) in enumerate(self._avatar_profiles):
            sim = _hist_similarity(hist, other_hist)
            if sim > best_sim:
                best_idx, best_sim = idx, sim
        if best_idx < 0 or best_sim < _AVATAR_SIM_THRESHOLD:
            self._avatar_profiles.append((hist, {cmd.sender: 1}))
            if len(self._avatar_profiles) > 200:
                self._avatar_profiles = self._avatar_profiles[-200:]
            return
        names = self._avatar_profiles[best_idx][1]
        names[cmd.sender] = names.get(cmd.sender, 0) + 1
        name, count = max(names.items(), key=lambda kv: kv[1])
        if name != cmd.sender and count >= 2:
            logger.info("头像识别纠正发送人: %s -> %s", cmd.sender, name)
            cmd.sender = name

    def _current_header(self) -> str:
        """用监听同源的 WGC 截图读群标题(窗口被遮挡也能读)。"""
        if self._ocr is None:
            return ""
        try:
            lines, _, _ = self._read_chat()
            return parse_header(lines)
        except Exception:  # noqa: BLE001
            logger.exception("发送前读取群标题失败")
            return ""

    def _header_matches(self, header: str) -> bool:
        """群名模糊匹配,避免 OCR 少量抖动就触发切群。"""
        if not self._group:
            return True
        if not header:
            return False

        def norm(value: str) -> str:
            return re.sub(r"[\s()（）\d]+", "", value or "")

        group, current = norm(self._group), norm(header)
        if not group:
            return True
        if group in current or current in group:
            return True
        return SequenceMatcher(None, group, current).ratio() >= 0.6

    # ---------- 主循环 ----------

    def _loop(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            logger.exception(
                "未安装 OCR 依赖,请执行: pip install -r requirements-wechat4.txt"
            )
            return
        # 聊天截图都是水平文字,关闭角度分类器可省一点 OCR 时间
        self._ocr = RapidOCR(use_cls=False)
        if settings.wechat4_human_ops:
            try:
                from run_bot.channel.wechat4_human import HumanOperator

                self._operator = HumanOperator(self)
                logger.info("人类化操作已启用:右击头像选择 @")
            except Exception:  # noqa: BLE001
                logger.exception("人类化操作初始化失败,回退纯文本发送")
        logger.info(
            "微信4.x截图通道启动: group=%s self=%s at_only=%s poll=%.1fs",
            self._group or "(自动读取)", self._self_name, self._at_only, self._poll,
        )
        if self._operator is not None and self._group:
            logger.info("启动链路: 微信窗口 -> 目标群「%s」 -> 发送人 -> 回复", self._group)
            self._last_open_attempt = time.time()
            try:
                if self._operator.open_chat(self._group):
                    logger.info("已切换到目标群「%s」", self._group)
                else:
                    logger.warning(
                        "暂未切到目标群「%s」,监听中每 %.0fs 重试",
                        self._group, settings.wechat4_group_check_seconds,
                    )
            except Exception:  # noqa: BLE001
                logger.exception("启动时切换目标群失败,监听中继续重试")
        while self._running:
            started = time.time()
            try:
                lines, width, height = self._read_chat()
                if not lines:
                    time.sleep(self._poll)
                    continue
                # 聊天被向上滚动时会出现「N条新消息」,先滚到底部再看
                banner = next(
                    (l for l in lines if NEW_MESSAGE_RE.match(l.text.strip())), None
                )
                if banner is not None:
                    logger.info("检测到「%s」,滚动到底部", banner.text)
                    try:
                        self._jump_to_bottom(banner)
                    except Exception:
                        logger.warning("滚动到底部失败", exc_info=True)
                    time.sleep(0.8)
                    continue
                header = parse_header(lines)
                if header:
                    self._last_header = header
                    if not self._group:
                        self._group = header
                if self._group and not self._header_matches(header):
                    # 连续 2 次对不上才切群,避免 OCR 一次抖动就触发耗时操作
                    self._header_mismatch += 1
                    now_open = time.time()
                    if (
                        self._header_mismatch >= 2
                        and self._operator is not None
                        and now_open - self._last_open_attempt
                        >= settings.wechat4_group_check_seconds
                    ):
                        self._last_open_attempt = now_open
                        logger.info(
                            "当前聊天是「%s」,尝试切回目标群「%s」",
                            header or "(空)", self._group,
                        )
                        try:
                            if self._operator.open_chat(self._group):
                                # 重新建基线,避免把切群前刚出现的旧消息当新消息回复
                                self._header_mismatch = 0
                                self._baseline_done = False
                                self._image_baseline_done = False
                                logger.info("已切回目标群「%s」,重新建立基线", self._group)
                        except Exception:  # noqa: BLE001
                            logger.exception("切回目标群失败")
                    else:
                        logger.debug(
                            "当前聊天是「%s」,不是目标群「%s」",
                            header or "(空)", self._group,
                        )
                    time.sleep(self._poll)
                    continue
                self._header_mismatch = 0

                # 只看聊天区底部的新消息区,顶部是历史消息
                min_y = int(height * 0.55)
                commands = parse_commands(
                    lines, self._self_name, width, at_only=self._at_only,
                    min_y=min_y, all_text=self._listens_all(),
                )
                self._attach_avatar_histograms(commands)
                now = time.time()
                if not self._baseline_done:
                    # 启动时把已有命令记为已处理,避免回复历史消息
                    for cmd in commands:
                        self._mark_seen(cmd, now)
                    self._baseline_done = True
                    logger.info("已建立基线,历史命令 %d 条,之后只处理新消息", len(commands))
                else:
                    for cmd in commands:
                        if self._is_duplicate(cmd, now):
                            continue
                        self._mark_seen(cmd, now)
                        self._ensure_process_thread()
                        self._process_queue.put(cmd)

                # 图片消息不需要 @:检测聊天区里的图片气泡
                self._process_images(lines, width, height, now)
            except Exception:
                now = time.time()
                if now - self._last_error_log >= 30:
                    logger.exception("wechat4 轮询异常")
                    self._last_error_log = now
            elapsed = time.time() - started
            time.sleep(max(0.2, self._poll - elapsed))

    def _dispatch(self, cmd: Command) -> None:
        text = cmd.text.strip() or "在吗"
        msg_id = "wx4:" + hashlib.sha1(
            f"{cmd.sender}|{text}|{time.time_ns()}".encode("utf-8")
        ).hexdigest()[:16]
        incoming = IncomingMessage(
            channel=self.name,
            msg_id=msg_id,
            chat_id=self._group or self._last_header or "wechat4-group",
            sender_id=cmd.sender,
            is_group=True,
            msg_type=TEXT,
            text=text,
            mentioned=cmd.mentioned,
            raw=cmd,
        )
        logger.info("收到命令 sender=%s text=%r", cmd.sender, text)
        self._reply_context = cmd
        try:
            if self._on_message is not None:
                self._on_message(incoming)
        finally:
            self._reply_context = None

    @staticmethod
    def _norm_text(value: str) -> str:
        """去掉空白和常见标点,并把横线变体归一,避免 OCR 抖动导致签名变化。"""
        value = _DASH_VARIANTS_RE.sub("-", value or "")
        return re.sub(r"[\s，,。.!！?？:：;；]+", "", value)

    def _signature(self, cmd: Command) -> str:
        # 只用「发送人 + 文字」:时间分割线和屏幕位置都会随聊天滚动变化,
        # 放进签名会把同一条消息判成新的。
        raw = f"{self._norm_text(cmd.sender)}|{self._norm_text(cmd.text)}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _is_duplicate(self, cmd: Command, now: float) -> bool:
        """同一签名在时间窗内只处理一次,与屏幕位置无关。

        新消息让聊天上滚时,同一条命令的 y 会变;按位置判重会把它当成新消息。
        另外对 10 秒内同一发送人、相似度 >=90% 的文本做模糊去重,
        覆盖 OCR 认错一两个字的情况。
        """
        sig = self._signature(cmd)
        last = self._seen_sig.get(sig)
        if last is not None and now - last <= settings.wechat4_dedup_seconds:
            return True

        sender = self._norm_text(cmd.sender)
        text = self._norm_text(cmd.text)
        for other_sender, other_text, other_hist, seen in self._recent_cmds:
            if now - seen > 10:
                continue
            if SequenceMatcher(None, text, other_text).ratio() < 0.9:
                continue
            # 昵称相同直接算重复;昵称被 OCR 读错时,用头像确认是不是同一个人。
            # 6 和 671 是两个真实成员,头像不同,不会被合并。
            if other_sender == sender:
                return True
            if cmd.avatar_hist and other_hist:
                if (
                    _hist_similarity(cmd.avatar_hist, other_hist)
                    >= _AVATAR_SIM_THRESHOLD
                ):
                    logger.info(
                        "同头像同文本,按重复消息丢弃 sender=%s/%s",
                        cmd.sender, other_sender,
                    )
                    return True

        if len(self._seen_sig) > 500:
            ttl = settings.wechat4_dedup_seconds
            self._seen_sig = {
                k: t for k, t in self._seen_sig.items() if now - t <= ttl
            }
        return False

    def _mark_seen(self, cmd: Command, now: float) -> None:
        self._seen_sig[self._signature(cmd)] = now
        self._recent_cmds.append(
            (
                self._norm_text(cmd.sender),
                self._norm_text(cmd.text),
                cmd.avatar_hist,
                now,
            )
        )
        if len(self._recent_cmds) > 50:
            del self._recent_cmds[:-50]

    def _jump_to_bottom(self, banner: OcrLine) -> None:
        """点击「N条新消息」提示,把聊天滚到最新位置。"""
        import pyautogui
        import win32con
        import win32gui

        hwnd = self._find_window()
        if not hwnd:
            return
        prev = win32gui.GetForegroundWindow()
        if not self._force_foreground(hwnd):
            return
        x0, y0, _, _ = self._crop_box
        cx = x0 + banner.x + banner.w // 2
        cy = y0 + banner.y + banner.h // 2
        x, y = win32gui.ClientToScreen(hwnd, (cx, cy))
        pyautogui.click(x, y)
        time.sleep(0.5)
        try:
            win32gui.SetWindowPos(
                hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
            )
        except Exception:
            pass
        if prev and prev != hwnd:
            try:
                win32gui.SetForegroundWindow(prev)
            except Exception:
                pass

    # ---------- 图片气泡 ----------

    def _process_images(self, lines: list[OcrLine], width: int, height: int, now: float) -> None:
        # 处理一张图后暂停 10 秒,等聊天滚动稳定,避免同一张图被反复裁切
        if self._last_image_at and now - self._last_image_at < 10.0:
            return
        frame = self._last_frame
        if frame is None:
            return
        x0, y0, x1, y1 = self._crop_box
        crop = frame[y0:y1, x0:x1]
        if crop.size == 0:
            return
        crop_h = crop.shape[0]
        try:
            bubbles = detect_image_bubbles(
                crop, settings.wechat4_image_min_w, settings.wechat4_image_min_h
            )
        except Exception:
            logger.exception("图片气泡检测失败")
            return

        import cv2
        import io
        from pathlib import Path

        from PIL import Image

        from run_bot.core import imagehash as ih

        found = 0
        for b in bubbles:
            # 只处理聊天底部的新图片;被回复顶上去的老图片不再处理
            if b.y + b.h < crop_h * 0.55:
                continue
            # 没有数字文字的大图大概率是表情包/贴纸,跳过
            if not _bubble_has_number_text(lines, b):
                logger.debug("图片气泡无数字文字,可能是表情,跳过 %s", b)
                continue
            abs_x, abs_y = x0 + b.x, y0 + b.y
            img = frame[abs_y:abs_y + b.h, abs_x:abs_x + b.w]
            if img.size == 0:
                continue
            ok, buf = cv2.imencode(".png", img)
            if not ok:
                continue
            data = buf.tobytes()
            image_hash = hashlib.sha1(data).hexdigest()
            # 用中心区域算 dHash,避免头像/名字/裁切边缘变化导致重复检测
            pil = Image.open(io.BytesIO(data)).convert("RGB")
            pw, ph = pil.size
            central = pil.crop(
                (int(pw * 0.12), int(ph * 0.12), int(pw * 0.88), int(ph * 0.88))
            )
            cbuf = io.BytesIO()
            central.save(cbuf, format="PNG")
            p_hash = ih.dhash(cbuf.getvalue())
            if self._image_hash_seen(p_hash, now):
                continue
            self._mark_image_hash(p_hash, now)
            self._last_image_at = now
            found += 1
            if not self._image_baseline_done:
                continue

            sender = self._find_image_sender(lines, b, width)
            if sender == "未知":
                sender = self._sender_from_sidebar()
            if sender == "未知":
                logger.warning("未识别图片发送人,跳过入库(避免记错人)")
                continue
            image_dir = Path(settings.wechat4_image_dir)
            image_dir.mkdir(parents=True, exist_ok=True)
            path = image_dir / f"{image_hash[:20]}.png"
            path.write_bytes(data)

            incoming = IncomingMessage(
                channel=self.name,
                msg_id="wx4img:" + image_hash[:16],
                chat_id=self._group or self._last_header or "wechat4-group",
                sender_id=sender,
                is_group=True,
                msg_type=IMAGE,
                image_ref=str(path),
                raw=b,
            )
            logger.info(
                "收到图片 sender=%s size=%sx%s file=%s", sender, b.w, b.h, path.name
            )
            if self._on_message is not None:
                self._on_message(incoming)

        if not self._image_baseline_done:
            self._image_baseline_done = True
            logger.info("已建立图片基线,历史图片 %d 张,之后只处理新图片", found)

    def _find_image_sender(self, lines: list[OcrLine], bubble: ImageBubble, width: int) -> str:
        best = ""
        best_y = -1
        # 第一轮:图片气泡上方/顶部附近的候选名字
        for line in lines:
            dy = bubble.y - line.y
            if dy < -35 or dy > 220:
                continue
            text = line.text.strip()
            if not _looks_like_person_name(text):
                continue
            # 发送人名字在头像右侧的最左列;消息正文会再向右缩进
            if not (width * 0.08 <= line.x <= width * 0.25):
                continue
            if line.y > best_y:
                best, best_y = text, line.y
        if best:
            return best
        # 第二轮:图片上方任意位置最近的一个像人名的文本(同样要求左列)
        for line in lines:
            if line.y >= bubble.y:
                continue
            text = line.text.strip()
            if not _looks_like_person_name(text):
                continue
            if not (width * 0.08 <= line.x <= width * 0.25):
                continue
            if line.y > best_y:
                best, best_y = text, line.y
        return best or "未知"

    def _sender_from_sidebar(self) -> str:
        """从左侧会话列表最新一条消息(如「张三: [图片]」)里提取发送人。"""
        frame = self._last_frame
        if frame is None or self._ocr is None:
            return "未知"
        h, w = frame.shape[:2]
        crop = frame[int(h * 0.10):int(h * 0.30), int(w * 0.03):int(w * 0.34)]
        if crop.size == 0:
            return "未知"
        try:
            with self._ocr_lock:
                result, _ = self._ocr(crop)
        except Exception:
            return "未知"
        candidates: list[str] = []
        for item in result or []:
            text = str(item[1]).strip()
            m = re.match(r"^(.{1,20}?)[:：]", text)
            if m and _looks_like_person_name(m.group(1)):
                candidates.append(m.group(1))
        for name in candidates:
            if self._group and (name in self._group or self._group in name):
                continue
            if self._self_name and name == self._self_name:
                continue
            return name
        return "未知"

    def _image_hash_seen(self, dhash: str, now: float) -> bool:
        from run_bot.core import imagehash as ih

        ttl = settings.wechat4_dedup_seconds
        expired = [k for k, t in self._seen_image_hashes.items() if now - t > ttl]
        for k in expired:
            self._seen_image_hashes.pop(k, None)
        return any(
            ih.hamming(dhash, other) <= settings.wechat4_image_dedup_hamming
            for other in self._seen_image_hashes
        )

    def _mark_image_hash(self, dhash: str, now: float) -> None:
        self._seen_image_hashes[dhash] = now

    # ---------- 截图 + OCR ----------

    def _find_window(self) -> int:
        import win32gui

        for title in WINDOW_TITLES:
            hwnd = win32gui.FindWindow(WINDOW_CLASS, title)
            if hwnd:
                return hwnd
        return 0

    def _read_chat(self) -> tuple[list[OcrLine], int, int]:
        frame = self._grab()
        h, w = frame.shape[:2]
        # 右侧聊天区:去掉会话列表、顶部标题栏和底部输入框。
        # 底边取 81%:输入框约从 82% 开始,78% 会把贴着输入框的最后一条消息裁掉。
        x0 = int(w * 0.34)
        y0 = int(h * 0.06)
        x1 = int(w * 0.995)
        y1 = int(h * 0.81)
        crop = frame[y0:y1, x0:x1]
        self._last_frame = frame
        self._crop_box = (x0, y0, x1, y1)
        if crop.size == 0:
            return [], 0, 0
        with self._ocr_lock:
            result, _ = self._ocr(crop)
        lines: list[OcrLine] = []
        for item in result or []:
            box, text, score = item[0], item[1], item[2]
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            lines.append(
                OcrLine(
                    x=int(min(xs)),
                    y=int(min(ys)),
                    w=int(max(xs) - min(xs)),
                    h=int(max(ys) - min(ys)),
                    text=str(text),
                    score=float(score),
                )
            )
        lines.sort(key=lambda l: (l.y, l.x))
        return lines, crop.shape[1], crop.shape[0]

    # ---------- 截图会话 ----------

    def _stop_capture(self) -> None:
        control = self._capture_control
        self._capture_control = None
        self._capture = None
        self._capture_hwnd = 0
        self._capture_ready.clear()
        if control is None:
            return
        try:
            control.stop()
        except Exception:  # noqa: BLE001
            logger.debug("停止截图会话失败", exc_info=True)
            return
        deadline = time.time() + 2.0
        while not control.is_finished() and time.time() < deadline:
            time.sleep(0.05)

    def _start_capture(self, hwnd: int) -> None:
        from windows_capture import Frame, InternalCaptureControl, WindowsCapture

        self._stop_capture()
        with self._frame_lock:
            self._latest_frame = None
        self._capture_ready.clear()

        cap = WindowsCapture(
            cursor_capture=False,
            draw_border=False,
            window_hwnd=hwnd,
            # 轮询间隔 1.5s,2fps 足够;降低捕获频率减少对微信渲染的负担
            minimum_update_interval=500,
        )

        @cap.event
        def on_frame_arrived(frame: Frame, control: InternalCaptureControl):
            try:
                bgr = frame.convert_to_bgr().frame_buffer.copy()
            except Exception:  # noqa: BLE001
                logger.exception("截图帧转换失败")
                return
            with self._frame_lock:
                self._latest_frame = bgr
            self._capture_ready.set()

        @cap.event
        def on_closed():
            logger.info("微信窗口截图会话已关闭")
            self._capture_ready.set()  # 唤醒等待者,由 _grab 重建

        self._capture = cap
        self._capture_hwnd = hwnd
        self._capture_control = cap.start_free_threaded()
        logger.info("已建立常驻截图会话 hwnd=%s", hwnd)

    def _frame_copy(self):
        with self._frame_lock:
            return None if self._latest_frame is None else self._latest_frame.copy()

    def _grab(self):
        """用常驻 WGC 会话抓取微信窗口最新帧(被遮挡也可以)。"""
        import win32con
        import win32gui

        with self._capture_lock:
            hwnd = self._find_window()
            if not hwnd:
                raise RuntimeError("未找到微信窗口,请先登录 PC 微信并打开群聊")
            self._hwnd = hwnd

            # WGC 对最小化/隐藏到托盘的窗口没有帧,自动恢复并重建会话
            restored = False
            if win32gui.IsIconic(hwnd) or not win32gui.IsWindowVisible(hwnd):
                if not settings.wechat4_auto_restore:
                    # 不强行拉起窗口:抢焦点会让微信卡顿,反而识别不出来。
                    # 用户只需保持微信打开,窗口可以被其他程序遮挡。
                    raise RuntimeError(
                        "微信窗口被最小化/隐藏;截图通道需要窗口保持打开"
                        "(可以被其他窗口遮挡),已按配置不自动恢复"
                    )
                logger.info("微信窗口被最小化或隐藏,按配置自动恢复")
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                time.sleep(0.6)
                restored = True

            if (
                restored
                or self._capture_control is None
                or self._capture_hwnd != hwnd
                or self._capture_control.is_finished()
            ):
                self._start_capture(hwnd)

            if not self._capture_ready.wait(timeout=2.0):
                logger.warning("截图会话 2 秒内没有帧,重建")
                self._start_capture(hwnd)
                if not self._capture_ready.wait(timeout=2.0):
                    self._stop_capture()
                    raise RuntimeError("截图失败(捕获会话没有帧)")

            frame = self._frame_copy()
            if frame is None:
                # 会话刚关闭(比如窗口被隐藏):重建一次
                self._start_capture(hwnd)
                if not self._capture_ready.wait(timeout=2.0):
                    raise RuntimeError("截图失败(没有可用帧)")
                frame = self._frame_copy()
            if frame is None:
                raise RuntimeError("截图失败(没有可用帧)")
            return frame

    # ---------- 模拟键鼠发送 ----------

    def _force_foreground(self, hwnd: int) -> bool:
        """尽量把微信切到前台(处理 Windows 前台锁)。

        已经在前面就直接返回;不再设置 HWND_TOPMOST——之前成功后没复位,
        微信会长期盖在其他窗口上,加剧焦点争抢和卡顿。
        """
        import win32con
        import win32gui

        if win32gui.GetForegroundWindow() == hwnd:
            return True
        user32 = ctypes.windll.user32
        for _ in range(3):
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.BringWindowToTop(hwnd)
                fg = win32gui.GetForegroundWindow()
                fg_thread = user32.GetWindowThreadProcessId(fg, None)
                cur_thread = ctypes.windll.kernel32.GetCurrentThreadId()
                user32.AttachThreadInput(cur_thread, fg_thread, True)
                user32.SetForegroundWindow(hwnd)
                user32.AttachThreadInput(cur_thread, fg_thread, False)
            except Exception:
                try:
                    win32gui.SetForegroundWindow(hwnd)
                except Exception:
                    pass
            time.sleep(0.4)
            if win32gui.GetForegroundWindow() == hwnd:
                return True
        return win32gui.GetForegroundWindow() == hwnd

    def _send_via_keyboard(self, text: str) -> None:
        import pyautogui
        import pyperclip
        import win32con
        import win32gui

        hwnd = self._find_window()
        if not hwnd:
            raise RuntimeError("未找到微信窗口")
        self._hwnd = hwnd
        prev = win32gui.GetForegroundWindow()
        if not self._force_foreground(hwnd):
            fg = win32gui.GetForegroundWindow()
            raise RuntimeError(
                f"无法把微信切到前台,取消发送(当前前台={fg} {win32gui.GetWindowText(fg)!r})"
            )

        cw, ch = win32gui.GetClientRect(hwnd)[2:]
        cx, cy = int(cw * 0.66), int(ch * 0.84)
        x, y = win32gui.ClientToScreen(hwnd, (cx, cy))
        logger.info(
            "发送点击: client=%sx%s target=(%s,%s) screen=(%s,%s) fg=%s",
            cw, ch, cx, cy, x, y, win32gui.GetForegroundWindow(),
        )

        clicked = False
        last_error = ""
        for attempt in range(3):
            if not self._force_foreground(hwnd):
                last_error = "无法把微信切到前台"
                time.sleep(0.4)
                continue
            under = win32gui.WindowFromPoint((x, y))
            root = win32gui.GetAncestor(under, 2) if under else 0
            if root != hwnd:
                last_error = (
                    f"输入框坐标不属于微信(target={x},{y}, under={under}, "
                    f"{win32gui.GetWindowText(root)!r})"
                )
                logger.warning("发送重试: %s", last_error)
                time.sleep(0.4)
                continue
            pyautogui.click(x, y)
            time.sleep(0.3)
            if win32gui.GetForegroundWindow() == hwnd:
                clicked = True
                break
            fg = win32gui.GetForegroundWindow()
            last_error = f"点击后焦点被抢(fg={fg} {win32gui.GetWindowText(fg)!r})"
            logger.warning("发送重试(%d/3): %s", attempt + 1, last_error)
            time.sleep(0.5)

        try:
            if not clicked:
                raise RuntimeError(f"发送失败,取消: {last_error}")

            # 清空输入框里可能已有的草稿
            pyautogui.hotkey("ctrl", "a")
            time.sleep(0.05)
            pyautogui.press("delete")
            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.35)
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("粘贴后焦点被抢,已取消发送")
            pyautogui.press("enter")
            time.sleep(0.8)
        finally:
            try:
                win32gui.SetWindowPos(
                    hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
                )
            except Exception:
                pass
            if prev and prev != hwnd:
                try:
                    win32gui.SetForegroundWindow(prev)
                except Exception:
                    pass
        logger.info("已发送回复 %d 字", len(text))
