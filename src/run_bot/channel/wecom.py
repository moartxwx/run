"""企业微信通道适配:把 WeComMessage 转成 IncomingMessage,发送走 WeComClient。"""

from __future__ import annotations

import logging
from typing import Optional

from run_bot.channel.base import IMAGE, OTHER, TEXT, IncomingMessage, MessageHandler
from run_bot.wecom.client import WeComClient
from run_bot.wecom.schemas import WeComMessage

logger = logging.getLogger(__name__)


class WecomChannel:
    name = "wecom"

    def __init__(self, client: WeComClient) -> None:
        self.client = client
        self._on_message: Optional[MessageHandler] = None

    # ---------- Channel 接口 ----------

    def start(self, on_message: MessageHandler) -> None:
        # 企业微信是 HTTP 回调模型,消息由 callback 网关调用 dispatch
        self._on_message = on_message

    def stop(self) -> None:
        pass

    def send_text(self, chat_id: str, text: str, is_group: bool) -> None:
        if is_group:
            self.client.send_group_text(chat_id, text)
        else:
            self.client.send_user_text(chat_id, text)

    def download_image(self, image_ref: str) -> bytes:
        return self.client.get_media(image_ref)

    def get_member_name(self, user_id: str, chat_id: Optional[str] = None) -> Optional[str]:
        return self.client.get_user_name(user_id)

    def get_group_name(self, chat_id: str) -> Optional[str]:
        return self.client.get_chat_name(chat_id)

    # ---------- 回调入口 ----------

    def dispatch(self, msg: WeComMessage) -> None:
        incoming = self.to_incoming(msg)
        if incoming is not None and self._on_message is not None:
            self._on_message(incoming)

    @staticmethod
    def to_incoming(msg: WeComMessage) -> Optional[IncomingMessage]:
        if msg.msg_type == "text" and msg.content:
            msg_type: str = TEXT
        elif msg.msg_type == "image":
            msg_type = IMAGE
        else:
            return None  # event 等类型忽略
        return IncomingMessage(
            channel="wecom",
            msg_id=msg.msg_id or "",
            chat_id=(msg.chat_id or "") if msg.is_group else msg.from_user_name,
            sender_id=msg.from_user_name,
            is_group=msg.is_group,
            msg_type=msg_type,
            text=msg.content,
            image_ref=msg.media_id,
            mentioned=True,  # 企业微信自建应用只会推送 @ 机器人的群消息
            quoted=msg.quote,
            raw=msg,
        )
