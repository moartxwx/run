"""个人微信通道(WeChatFerry / wcferry)。

运行前提:
- Windows + 与 wcferry 匹配的 PC 微信版本(见 requirements-wechat.txt 与发布页);
- 小号已登录 PC 微信,运行期间保持在线;
- 小号已加入跑步群。

消息模型(WeChatFerry):type 1=文本、3=图片;图片消息 extra 为本地文件路径。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from queue import Empty
from typing import Optional

from run_bot.channel.base import IMAGE, TEXT, IncomingMessage, MessageHandler
from run_bot.config import settings

logger = logging.getLogger(__name__)

TEXT_MSG_TYPE = 1
IMAGE_MSG_TYPE = 3

# 群消息里 @ 机器人后的特殊空格
_MENTION_RE = re.compile(r"^(?:@[^\s ]+\s*)+")


class WechatChannel:
    """wcferry 适配器。wcf 可注入(测试用),默认懒加载真客户端。"""

    name = "wechat"

    def __init__(
        self,
        wcf=None,
        self_wxid: str = "",
        at_only: Optional[bool] = None,
        room_ids: Optional[set[str]] = None,
        allow_private: Optional[bool] = None,
        image_dir: Optional[str] = None,
        forward_unaddressed: Optional[bool] = None,
    ) -> None:
        self._wcf = wcf
        self._self_wxid = self_wxid
        self._at_only = settings.wechat_at_only if at_only is None else at_only
        self._allow_private = (
            settings.wechat_allow_private if allow_private is None else allow_private
        )
        # 未 @ 的群文字是否转发给 Bot(触发词/接话/复读需要);None=按配置动态判断
        self._forward_unaddressed = forward_unaddressed
        self._room_ids = room_ids if room_ids is not None else self._parse_room_ids(
            settings.wechat_room_ids
        )
        self._image_dir = Path(image_dir or settings.wechat_image_dir)
        self._on_message: Optional[MessageHandler] = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._contacts: dict[str, str] = {}
        self._contacts_at: float = 0.0
        self._room_cache: dict[str, tuple[float, dict[str, str]]] = {}

    # ---------- Channel 接口 ----------

    def start(self, on_message: MessageHandler) -> None:
        self._on_message = on_message
        wcf = self._ensure_client()
        if not wcf.enable_receiving_msg():
            raise RuntimeError("开启微信消息接收失败,请检查微信是否已登录、版本是否匹配")
        self._running = True
        self._thread = threading.Thread(
            target=self._loop, name="wechat-msg-loop", daemon=True
        )
        self._thread.start()
        logger.info(
            "个人微信监听已启动 self=%s at_only=%s rooms=%s",
            self._self_wxid or "?", self._at_only, sorted(self._room_ids) or "全部",
        )

    def stop(self) -> None:
        self._running = False
        if self._wcf is None:
            return
        try:
            self._wcf.disable_recv_msg()
        except Exception as e:  # noqa: BLE001
            logger.debug("停止接收消息失败: %s", e)
        try:
            self._wcf.cleanup()
        except Exception as e:  # noqa: BLE001
            logger.debug("清理 wcferry 失败: %s", e)

    def send_text(self, chat_id: str, text: str, is_group: bool) -> None:
        wcf = self._ensure_client()
        status = wcf.send_text(text, chat_id)
        if status != 0:
            # 抛出让上层发送管线重试(见 bot/send.py)
            raise RuntimeError(f"微信发送消息失败(status={status}, chat={chat_id})")

    def download_image(self, image_ref: str) -> bytes:
        wcf = self._ensure_client()
        if image_ref.startswith("msgid:"):
            msg_id = int(image_ref.split(":", 1)[1])
            self._image_dir.mkdir(parents=True, exist_ok=True)
            path = wcf.download_image(msg_id, "", str(self._image_dir), timeout=30)
        else:
            path = image_ref
        return Path(path).read_bytes()

    def get_member_name(self, user_id: str, chat_id: Optional[str] = None) -> Optional[str]:
        try:
            if chat_id and chat_id.endswith("@chatroom"):
                name = self._room_members(chat_id).get(user_id)
                if name:
                    return name
            return self._contact_names().get(user_id)
        except Exception as e:  # noqa: BLE001
            logger.debug("获取微信成员名失败 %s: %s", user_id, e)
            return None

    def get_group_name(self, chat_id: str) -> Optional[str]:
        try:
            return self._contact_names().get(chat_id)
        except Exception:  # noqa: BLE001
            return None

    # ---------- 消息循环 ----------

    def _loop(self) -> None:
        while self._running:
            try:
                raw = self._wcf.get_msg()
            except Empty:
                continue
            except Exception as e:  # noqa: BLE001
                logger.warning("读取微信消息异常: %s", e)
                time.sleep(1)
                continue
            try:
                incoming = self.to_incoming(raw)
            except Exception:  # noqa: BLE001
                logger.exception("微信消息解析失败")
                continue
            if incoming is not None:
                logger.info(
                    "收到微信消息 type=%s msg_id=%s from=%s chat=%s",
                    incoming.msg_type, incoming.msg_id,
                    incoming.sender_id, incoming.chat_id,
                )
                if self._on_message is not None:
                    self._on_message(incoming)

    def to_incoming(self, raw) -> Optional[IncomingMessage]:
        """WxMsg → IncomingMessage;过滤自己、非文本图片;未 @ 的文字按需转发。"""
        if raw.from_self():
            return None
        if raw.type not in (TEXT_MSG_TYPE, IMAGE_MSG_TYPE):
            return None

        is_group = bool(raw.from_group())
        chat_id = (raw.roomid or "") if is_group else (raw.sender or "")
        if not chat_id or not raw.sender:
            return None

        mentioned = True
        if is_group:
            if self._room_ids and chat_id not in self._room_ids:
                return None
            at_bot = bool(self._self_wxid) and bool(raw.is_at(self._self_wxid))
            if not self._at_only:
                # 普通模式:群消息都按被叫处理(保持旧行为)
                mentioned = True
            elif at_bot:
                mentioned = True
            elif raw.type == IMAGE_MSG_TYPE or not self._listens_all():
                # 没 @:图片仍按旧行为必须 @;文字只在开了触发词/接话/复读时转发
                return None
            else:
                mentioned = False
        elif not self._allow_private:
            return None

        # 引用消息在 wcferry 的 xml 里带 <refermsg>
        quoted = "<refermsg>" in (getattr(raw, "xml", "") or "")

        if raw.type == TEXT_MSG_TYPE:
            text = _MENTION_RE.sub("", raw.content or "").strip()
            if not text:
                return None
            return IncomingMessage(
                channel=self.name,
                msg_id=str(raw.id),
                chat_id=chat_id,
                sender_id=raw.sender,
                is_group=is_group,
                msg_type=TEXT,
                text=text,
                mentioned=mentioned,
                quoted=quoted,
                raw=raw,
            )

        # 图片:优先使用客户端给出的本地文件路径,否则按消息 id 下载
        image_ref = raw.extra if raw.extra else f"msgid:{raw.id}"
        return IncomingMessage(
            channel=self.name,
            msg_id=str(raw.id),
            chat_id=chat_id,
            sender_id=raw.sender,
            is_group=is_group,
            msg_type=IMAGE,
            image_ref=image_ref,
            mentioned=mentioned,
            quoted=quoted,
            raw=raw,
        )

    def _listens_all(self) -> bool:
        if self._forward_unaddressed is not None:
            return self._forward_unaddressed
        return settings.bot_needs_unaddressed

    # ---------- 客户端与缓存 ----------

    def _ensure_client(self):
        if self._wcf is None:
            try:
                from wcferry import Wcf  # 懒加载,未安装时给出明确提示
            except ImportError as e:  # pragma: no cover - 依赖环境
                raise RuntimeError(
                    "未安装 wcferry,请执行: pip install -r requirements-wechat.txt"
                ) from e
            logger.info("正在启动 WeChatFerry,请确保 PC 微信已登录(首次需扫码/手机确认)...")
            # block=True: 等待微信登录
            self._wcf = Wcf(debug=settings.wechat_debug, block=True)
        if not self._self_wxid:
            self._self_wxid = self._wcf.get_self_wxid()
        return self._wcf

    def _contact_names(self) -> dict[str, str]:
        now = time.time()
        if self._contacts and now - self._contacts_at < settings.wechat_name_cache_seconds:
            return self._contacts
        names: dict[str, str] = {}
        for c in self._wcf.get_contacts():
            wxid = c.get("wxid") or ""
            if wxid:
                names[wxid] = c.get("remark") or c.get("name") or ""
        self._contacts = names
        self._contacts_at = now
        return names

    def _room_members(self, roomid: str) -> dict[str, str]:
        now = time.time()
        cached = self._room_cache.get(roomid)
        if cached and now - cached[0] < settings.wechat_name_cache_seconds:
            return cached[1]
        members = self._wcf.get_chatroom_members(roomid) or {}
        self._room_cache[roomid] = (now, members)
        return members

    @staticmethod
    def _parse_room_ids(value: str) -> set[str]:
        return {part.strip() for part in re.split(r"[,\s]+", value or "") if part.strip()}
