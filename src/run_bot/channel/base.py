"""消息通道抽象:企业微信 / 个人微信共用。

业务层(bot/core)只依赖 IncomingMessage 与 Channel,不感知具体平台。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, runtime_checkable

TEXT = "text"
IMAGE = "image"
OTHER = "other"

MessageHandler = Callable[["IncomingMessage"], None]


@dataclass
class IncomingMessage:
    """统一后的入站消息。"""

    channel: str                 # wecom / wechat
    msg_id: str                  # 平台消息 id(去重用)
    chat_id: str                 # 群 id 或单聊对方 id
    sender_id: str               # 发送者 id
    is_group: bool
    msg_type: str                # text / image / other
    text: Optional[str] = None
    image_ref: Optional[str] = None   # 图片引用(media_id / 本地路径 / 下载句柄),由通道解析
    mentioned: bool = True       # 是否被 @/直接点名;未知来源默认按被叫处理(保持旧行为)
    quoted: bool = False         # 是否引用了其他消息(引用消息不参与复读,接话不合并等待)
    raw: Any = None


@runtime_checkable
class Channel(Protocol):
    """通道接口。start 用于长连接通道;回调型通道(企业微信)由网关调用 dispatch。"""

    name: str

    def start(self, on_message: MessageHandler) -> None:
        """开始接收消息(企业微信为空实现,由 HTTP 回调驱动)。"""

    def stop(self) -> None:
        """停止接收并释放资源。"""

    def send_text(self, chat_id: str, text: str, is_group: bool) -> None:
        """向群或单聊发送文本。"""

    def download_image(self, image_ref: str) -> bytes:
        """取得图片字节。"""

    def get_member_name(self, user_id: str, chat_id: Optional[str] = None) -> Optional[str]:
        """取成员显示名;失败返回 None(调用方回退显示 id)。"""

    def get_group_name(self, chat_id: str) -> Optional[str]:
        """取群名;失败返回 None。"""
