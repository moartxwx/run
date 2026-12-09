"""企业微信回调消息模型(XML → pydantic)。"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Optional

from pydantic import BaseModel


class WeComMessage(BaseModel):
    """回调消息统一模型(文本/图片/事件)。"""

    to_user_name: str = ""      # 企业 ID
    from_user_name: str = ""    # 发送者 userid
    create_time: int = 0
    msg_type: str = ""          # text / image / event ...
    msg_id: Optional[str] = None
    agent_id: Optional[str] = None
    # text
    content: Optional[str] = None
    # image
    pic_url: Optional[str] = None
    media_id: Optional[str] = None
    # 群聊
    chat_id: Optional[str] = None
    chat_type: Optional[str] = None  # single / group
    # 引用消息(回调 XML 里带 Quote 元素时)
    quote: bool = False
    # event
    event: Optional[str] = None

    @property
    def is_group(self) -> bool:
        return self.chat_type == "group" and bool(self.chat_id)

    @property
    def target_chat_id(self) -> Optional[str]:
        """回复目标:群聊取 chat_id,单聊取发送者 userid。"""
        return self.chat_id if self.is_group else self.from_user_name


def parse_message_xml(xml_text: str) -> WeComMessage:
    """解析回调明文 XML 为消息模型;无法识别时返回空消息对象。"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return WeComMessage()

    def get(tag: str) -> Optional[str]:
        node = root.find(tag)
        return node.text if node is not None else None

    return WeComMessage(
        to_user_name=get("ToUserName") or "",
        from_user_name=get("FromUserName") or "",
        create_time=int(get("CreateTime") or 0),
        msg_type=get("MsgType") or "",
        msg_id=get("MsgId"),
        agent_id=get("AgentID"),
        content=get("Content"),
        pic_url=get("PicUrl"),
        media_id=get("MediaId"),
        chat_id=get("ChatId"),
        chat_type=get("ChatType"),
        quote=root.find("Quote") is not None,
        event=get("Event"),
    )
