"""加解密:自往返 + 与 wechatpy(独立实现)双向互操作。

开发环境安装 wechatpy 后互操作测试才运行:pip install -r requirements-dev.txt
"""

import xml.etree.ElementTree as ET

import pytest

from run_bot.wecom.crypto import CryptoError, WeComCrypto, sha1_signature
from tests import vectors as V


@pytest.fixture()
def crypto() -> WeComCrypto:
    return WeComCrypto(V.TOKEN, V.ENCODING_AES_KEY, V.CORP_ID)


def test_signature_verify(crypto):
    sig = sha1_signature(V.TOKEN, V.TIMESTAMP, V.NONCE, "some_ciphertext")
    assert crypto.verify_signature(sig, V.TIMESTAMP, V.NONCE, "some_ciphertext")
    assert not crypto.verify_signature("bad_signature", V.TIMESTAMP, V.NONCE, "some_ciphertext")


def test_roundtrip_encrypt_decrypt(crypto):
    msg = "<xml><Content><![CDATA[测试 5公里 30分钟]]></Content></xml>"
    cipher_text = crypto.encrypt(msg)
    assert cipher_text != msg
    assert crypto.decrypt(cipher_text) == msg


def test_echostr_roundtrip(crypto):
    assert crypto.decrypt(crypto.encrypt(V.ECHOSTR_PLAIN)) == V.ECHOSTR_PLAIN


def test_wrong_corp_id_rejected(crypto):
    other = WeComCrypto(V.TOKEN, V.ENCODING_AES_KEY, "wx_other_corp")
    with pytest.raises(CryptoError):
        other.decrypt(crypto.encrypt("<xml>hi</xml>"))


def test_interop_with_wechatpy(crypto):
    """与 wechatpy 双向互操作,证明回调协议兼容。"""
    ref_crypto = pytest.importorskip("wechatpy.enterprise.crypto")
    ref = ref_crypto.WeChatCrypto(V.TOKEN, V.ENCODING_AES_KEY, V.CORP_ID)

    # 1) wechatpy 加密(模拟企业微信下发) → 本实现解密
    enc_xml = ref.encrypt_message(V.ECHOSTR_PLAIN, V.NONCE, V.TIMESTAMP)
    root = ET.fromstring(enc_xml)
    cipher_text = root.findtext("Encrypt")
    assert root.findtext("MsgSignature") == sha1_signature(
        V.TOKEN, root.findtext("TimeStamp"), root.findtext("Nonce"), cipher_text
    )
    assert crypto.decrypt(cipher_text) == V.ECHOSTR_PLAIN

    # 2) 本实现加密(模拟回复) → wechatpy 解密
    msg = "<xml><Content><![CDATA[测试 5公里 30分钟]]></Content></xml>"
    my_cipher = crypto.encrypt(msg)
    my_sig = sha1_signature(V.TOKEN, V.TIMESTAMP, V.NONCE, my_cipher)
    wrapper = f"<xml><Encrypt><![CDATA[{my_cipher}]]></Encrypt></xml>"
    assert ref.decrypt_message(wrapper, my_sig, V.TIMESTAMP, V.NONCE) == msg
