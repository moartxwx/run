"""企业微信回调网关:验签、解密、立即 ack,消息交给通道分发。"""

from __future__ import annotations

import logging
import threading
import xml.etree.ElementTree as ET
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response

from run_bot.channel.base import MessageHandler
from run_bot.channel.wecom import WecomChannel
from run_bot.config import settings
from run_bot.wecom.crypto import CryptoError, WeComCrypto
from run_bot.wecom.schemas import parse_message_xml

logger = logging.getLogger(__name__)

router = APIRouter()

_crypto: Optional[WeComCrypto] = None
_channel: Optional[WecomChannel] = None


def setup(channel: WecomChannel, handler: MessageHandler) -> None:
    """应用启动时注入:加解密器 + 通道(通道内保存消息处理器)。"""
    global _crypto, _channel
    _channel = channel
    channel.start(handler)
    if not (settings.wecom_token and settings.wecom_encoding_aes_key and settings.wecom_corp_id):
        logger.warning("企业微信回调未配置(WECOM_*),回调接口将返回 503")
        return
    try:
        _crypto = WeComCrypto(
            settings.wecom_token, settings.wecom_encoding_aes_key, settings.wecom_corp_id
        )
    except ValueError as e:
        logger.error("回调加解密初始化失败(检查 WECOM_ENCODING_AES_KEY): %s", e)
        _crypto = None


def _require_crypto() -> WeComCrypto:
    if _crypto is None:
        raise HTTPException(status_code=503, detail="未初始化")
    return _crypto


def _require_channel() -> WecomChannel:
    if _channel is None:
        raise HTTPException(status_code=503, detail="未初始化")
    return _channel


@router.get(settings.callback_path)
def verify_url(
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
    echostr: str = Query(...),
) -> Response:
    """企业微信后台配置回调 URL 时的 GET 验证。"""
    crypto = _require_crypto()
    if not crypto.verify_signature(msg_signature, timestamp, nonce, echostr):
        raise HTTPException(status_code=403, detail="签名校验失败")
    try:
        plain = crypto.decrypt(echostr)
    except CryptoError as e:
        logger.warning("GET 验证解密失败: %s", e)
        raise HTTPException(status_code=403, detail="解密失败")
    return Response(content=plain, media_type="text/plain")


@router.post(settings.callback_path)
async def receive_message(request: Request) -> Response:
    """消息回调:验签 → 解密 → 立即 ack → 后台分发(幂等在 Bot 内统一处理)。"""
    crypto = _require_crypto()
    channel = _require_channel()
    body = await request.body()
    try:
        root = ET.fromstring(body)
        encrypt = root.findtext("Encrypt") or ""
        query = dict(request.query_params)
    except Exception as e:  # noqa: BLE001
        logger.warning("回调 XML 解析失败: %s", e)
        raise HTTPException(status_code=400, detail="bad request")

    if not crypto.verify_signature(
        query.get("msg_signature", ""), query.get("timestamp", ""), query.get("nonce", ""), encrypt
    ):
        logger.warning("回调验签失败")
        raise HTTPException(status_code=403, detail="签名校验失败")

    try:
        plain = crypto.decrypt(encrypt)
    except CryptoError as e:
        logger.warning("回调解密失败: %s", e)
        raise HTTPException(status_code=403, detail="解密失败")

    msg = parse_message_xml(plain)
    logger.info(
        "收到消息 type=%s msg_id=%s from=%s chat=%s", msg.msg_type, msg.msg_id,
        msg.from_user_name, msg.chat_id,
    )
    # 企业微信要求 5 秒内响应;LLM/下载等耗时操作放到后台线程
    threading.Thread(target=channel.dispatch, args=(msg,), daemon=True).start()
    return Response(content="success")
