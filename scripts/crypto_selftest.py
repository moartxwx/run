"""加解密自检:不需要公网和企业微信后台,验证回调加解密实现是否正确。

用法(项目根目录):
    python scripts/crypto_selftest.py

检查内容:
1. 用 .env 中的 WECOM_* 配置做加密→解密往返;
2. 若安装了 wechatpy(requirements-dev.txt),与其做双向互操作校验。
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 控制台中文输出

from run_bot.config import settings  # noqa: E402
from run_bot.wecom.crypto import WeComCrypto, sha1_signature  # noqa: E402


def main() -> int:
    if not (settings.wecom_token and settings.wecom_encoding_aes_key and settings.wecom_corp_id):
        print("[FAIL] .env 未配置 WECOM_TOKEN / WECOM_ENCODING_AES_KEY / WECOM_CORP_ID")
        return 1

    ok = True
    try:
        mine = WeComCrypto(
            settings.wecom_token, settings.wecom_encoding_aes_key, settings.wecom_corp_id
        )
    except ValueError as e:
        print(f"[FAIL] EncodingAESKey 不合法(应为后台生成的 43 位): {e}")
        return 1

    # 1. 自往返
    msg = "<xml><Content><![CDATA[自检消息 5公里 30分钟]]></Content></xml>"
    try:
        cipher = mine.encrypt(msg)
        assert mine.decrypt(cipher) == msg
        echostr = "1616140317555161061"
        assert mine.decrypt(mine.encrypt(echostr)) == echostr
        print("[OK] 自加密/自解密往返测试通过")
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] 往返测试失败: {e}")
        ok = False

    # 2. 与独立实现 wechatpy 互操作
    try:
        from wechatpy.enterprise.crypto import WeChatCrypto as RefCrypto  # noqa: F401
    except ImportError:
        print("[SKIP] 未安装 wechatpy,跳过互操作校验(pip install -r requirements-dev.txt)")
    else:
        try:
            ref = RefCrypto(
                settings.wecom_token,
                settings.wecom_encoding_aes_key,
                settings.wecom_corp_id,
            )
            # wechatpy 加密 → 本实现解密
            enc_xml = ref.encrypt_message("interop-test", "nonce123", "1409659813")
            root = ET.fromstring(enc_xml)
            cipher_text = root.findtext("Encrypt")
            assert mine.decrypt(cipher_text) == "interop-test"
            # 本实现加密 → wechatpy 解密
            my_cipher = mine.encrypt(msg)
            my_sig = sha1_signature(settings.wecom_token, "1409659813", "nonce123", my_cipher)
            wrapper = f"<xml><Encrypt><![CDATA[{my_cipher}]]></Encrypt></xml>"
            assert ref.decrypt_message(wrapper, my_sig, "1409659813", "nonce123") == msg
            print("[OK] 与 wechatpy 双向互操作通过")
        except Exception as e:  # noqa: BLE001
            print(f"[FAIL] wechatpy 互操作失败: {e}")
            ok = False

    print("\n结论:", "加解密实现与配置正确" if ok else "存在问题,请检查上面的输出")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
