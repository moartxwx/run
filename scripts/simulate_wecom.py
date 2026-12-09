"""本地端到端联调:模拟企业微信服务器加密回调,无需公网即可测试机器人。

前置:服务已启动(python -m run_bot.main),.env 已配置 WECOM_* 三项。

用法:
    # 1) 验证回调 URL 的 GET 握手(应返回解密后的 echostr)
    python scripts/simulate_wecom.py --verify

    # 2) 模拟群聊文本打卡
    python scripts/simulate_wecom.py --text "打卡 5公里 30分钟" --user zhangsan --chat wrTESTGROUP

    # 3) 模拟发送截图(先用真实截图路径)
    python scripts/simulate_wecom.py --image ./screenshot.png --user zhangsan

    # 4) 模拟统计/排行命令
    python scripts/simulate_wecom.py --text "统计" --user zhangsan
"""

from __future__ import annotations

import argparse
import random
import string
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 控制台中文输出

from run_bot.config import settings  # noqa: E402
from run_bot.wecom.crypto import WeComCrypto, sha1_signature  # noqa: E402


def _rand(n: int = 12) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def build_text_xml(user: str, chat: str, text: str, msg_id: str) -> str:
    return (
        "<xml>"
        f"<ToUserName><![CDATA[{settings.wecom_corp_id}]]></ToUserName>"
        f"<FromUserName><![CDATA[{user}]]></FromUserName>"
        f"<CreateTime>{int(time.time())}</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{text}]]></Content>"
        f"<MsgId>{msg_id}</MsgId>"
        f"<AgentID>{settings.wecom_agent_id}</AgentID>"
        f"<ChatId><![CDATA[{chat}]]></ChatId>"
        "<ChatType><![CDATA[group]]></ChatType>"
        "</xml>"
    )


def build_image_xml(user: str, chat: str, media_id: str, msg_id: str) -> str:
    return (
        "<xml>"
        f"<ToUserName><![CDATA[{settings.wecom_corp_id}]]></ToUserName>"
        f"<FromUserName><![CDATA[{user}]]></FromUserName>"
        f"<CreateTime>{int(time.time())}</CreateTime>"
        "<MsgType><![CDATA[image]]></MsgType>"
        f"<MediaId><![CDATA[{media_id}]]></MediaId>"
        f"<MsgId>{msg_id}</MsgId>"
        f"<AgentID>{settings.wecom_agent_id}</AgentID>"
        f"<ChatId><![CDATA[{chat}]]></ChatId>"
        "<ChatType><![CDATA[group]]></ChatType>"
        "</xml>"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="模拟企业微信回调")
    parser.add_argument("--text", help="文本消息内容")
    parser.add_argument("--image", help="本地截图路径(模拟图片消息)")
    parser.add_argument("--user", default="zhangsan", help="发送者 userid")
    parser.add_argument("--chat", default="wrTESTGROUP", help="群 chatid")
    parser.add_argument("--media-id", default="MEDIA_TEST", help="图片 media_id")
    parser.add_argument("--url", default=f"http://127.0.0.1:{settings.port}{settings.callback_path}")
    parser.add_argument("--verify", action="store_true", help="只做 GET 回调验证握手")
    args = parser.parse_args()

    if not (settings.wecom_token and settings.wecom_encoding_aes_key and settings.wecom_corp_id):
        print("请先在 .env 配置 WECOM_TOKEN / WECOM_ENCODING_AES_KEY / WECOM_CORP_ID")
        return 1

    crypto = WeComCrypto(
        settings.wecom_token, settings.wecom_encoding_aes_key, settings.wecom_corp_id
    )
    timestamp = str(int(time.time()))
    nonce = _rand(10)

    if args.verify:
        echostr = crypto.encrypt(_rand(11))  # 任意随机串,模拟企业微信下发的 echostr
        sig = sha1_signature(settings.wecom_token, timestamp, nonce, echostr)
        resp = httpx.get(
            args.url,
            params={
                "msg_signature": sig, "timestamp": timestamp,
                "nonce": nonce, "echostr": echostr,
            },
            timeout=10,
        )
        print(f"HTTP {resp.status_code}: {resp.text!r}")
        print("通过" if resp.status_code == 200 and resp.text else "失败:检查 .env 与后台配置是否一致")
        return 0 if resp.status_code == 200 else 1

    if args.image:
        if args.media_id == "MEDIA_TEST":
            print("提示: 本地无企业微信 media,图片消息会走真实 media_id 下载。")
            print("     若只想验证图片识别链路,请把 --media-id 指向真实临时素材,或改用 --text。")
        xml = build_image_xml(args.user, args.chat, args.media_id, str(random.getrandbits(60)))
    else:
        xml = build_text_xml(args.user, args.chat, args.text or "打卡 5公里 30分钟", str(random.getrandbits(60)))

    encrypt = crypto.encrypt(xml)
    sig = sha1_signature(settings.wecom_token, timestamp, nonce, encrypt)
    body = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
    resp = httpx.post(
        args.url,
        params={"msg_signature": sig, "timestamp": timestamp, "nonce": nonce},
        content=body.encode("utf-8"),
        headers={"Content-Type": "text/xml"},
        timeout=15,
    )
    print(f"已发送 {len(xml)} 字节明文 → HTTP {resp.status_code}: {resp.text!r}")
    print("机器人回复与处理结果见服务端日志(LLM/企业微信未配置时会记录失败原因)")
    return 0 if resp.status_code == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
