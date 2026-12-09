"""记录员事件日志:每条消息为什么记了/没记。

写日志失败绝不影响打卡主流程。
"""

from __future__ import annotations

import logging
from typing import Optional

from run_bot.core.db import session_scope
from run_bot.core.models import MessageEvent

logger = logging.getLogger(__name__)


def record_event(
    event: str,
    *,
    msg_id: str = "",
    channel: str = "",
    chat_id: str = "",
    sender_id: str = "",
    reason: str = "",
    detail: Optional[dict] = None,
) -> None:
    try:
        with session_scope() as s:
            s.add(
                MessageEvent(
                    msg_id=msg_id or "",
                    channel=channel or "",
                    chat_id=chat_id or "",
                    sender_id=sender_id or "",
                    event=event,
                    reason=reason or "",
                    detail=detail or None,
                )
            )
    except Exception:  # noqa: BLE001
        logger.warning("写事件日志失败 event=%s msg=%s", event, msg_id, exc_info=True)
