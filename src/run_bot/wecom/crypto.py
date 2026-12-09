"""企业微信回调加解密(官方《加解密方案说明》实现)。

- 签名:sha1(sorted(token, timestamp, nonce, encrypt))
- 密文:AES-256-CBC,key = base64_decode(EncodingAESKey + "="),IV = key 前 16 字节
- 明文:random(16B) + msg_len(4B 网络序) + msg + receiveid(corp_id),PKCS#7 填充
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
from typing import List

from Crypto.Cipher import AES


class CryptoError(Exception):
    """加解密/验签异常。"""


def sha1_signature(token: str, timestamp: str, nonce: str, encrypt: str) -> str:
    """按官方规则计算签名:sorted([token, timestamp, nonce, encrypt]) 拼接后 sha1。"""
    items: List[str] = sorted([token, timestamp, nonce, encrypt])
    raw = "".join(items).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()  # noqa: S324 - 官方协议要求 sha1


class WeComCrypto:
    """企业微信消息加解密器(WXBizMsgCrypt 等价实现)。"""

    def __init__(self, token: str, encoding_aes_key: str, corp_id: str) -> None:
        self.token = token
        self.corp_id = corp_id
        # EncodingAESKey 是 43 位 base64(去掉了末尾的 "=")
        self.aes_key: bytes = base64.b64decode(encoding_aes_key + "=")
        if len(self.aes_key) != 32:
            raise ValueError(f"EncodingAESKey 解码后必须为 32 字节,实际 {len(self.aes_key)}")

    # ---------- 签名 ----------

    def verify_signature(
        self, msg_signature: str, timestamp: str, nonce: str, encrypt: str
    ) -> bool:
        expect = sha1_signature(self.token, timestamp, nonce, encrypt)
        return expect == msg_signature

    # ---------- 解密 ----------

    def decrypt(self, encrypt: str) -> str:
        """解密回调密文,校验 receiveid 后返回明文消息。"""
        try:
            cipher = AES.new(self.aes_key, AES.MODE_CBC, self.aes_key[:16])
            plain = cipher.decrypt(base64.b64decode(encrypt))
        except Exception as e:  # noqa: BLE001
            raise CryptoError(f"AES 解密失败: {e}") from e
        plain = self._pkcs7_unpad(plain)
        try:
            # random(16) + msg_len(4) + msg + receiveid
            msg_len = struct.unpack(">I", plain[16:20])[0]
            msg = plain[20 : 20 + msg_len].decode("utf-8")
            receiveid = plain[20 + msg_len :].decode("utf-8")
        except (struct.error, UnicodeDecodeError) as e:
            raise CryptoError("密文格式不合法") from e
        if receiveid != self.corp_id:
            raise CryptoError(f"receiveid 校验失败: 期望 {self.corp_id!r}, 实际 {receiveid!r}")
        return msg

    # ---------- 加密 ----------

    def encrypt(self, msg: str) -> str:
        """加密回复消息(明文 XML),返回 base64 密文。"""
        data = msg.encode("utf-8")
        payload = os.urandom(16) + struct.pack(">I", len(data)) + data + self.corp_id.encode("utf-8")
        payload = self._pkcs7_pad(payload)
        cipher = AES.new(self.aes_key, AES.MODE_CBC, self.aes_key[:16])
        return base64.b64encode(cipher.encrypt(payload)).decode("utf-8")

    # ---------- 填充 ----------

    @staticmethod
    def _pkcs7_pad(data: bytes, block_size: int = 32) -> bytes:
        pad = block_size - len(data) % block_size
        return data + bytes([pad]) * pad

    @staticmethod
    def _pkcs7_unpad(data: bytes) -> bytes:
        if not data:
            raise CryptoError("明文为空")
        pad = data[-1]
        if pad < 1 or pad > 32 or data[-pad:] != bytes([pad]) * pad:
            raise CryptoError("PKCS#7 填充不合法")
        return data[:-pad]
