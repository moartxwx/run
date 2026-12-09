"""企业微信通道适配:WeComMessage → IncomingMessage、发送与媒体。"""

from run_bot.channel.base import IMAGE, TEXT
from run_bot.channel.wecom import WecomChannel
from run_bot.wecom.schemas import WeComMessage


class FakeClient:
    def __init__(self) -> None:
        self.group_sent: list[tuple[str, str]] = []
        self.user_sent: list[tuple[str, str]] = []

    def send_group_text(self, chat_id: str, content: str) -> None:
        self.group_sent.append((chat_id, content))

    def send_user_text(self, user_id: str, content: str) -> None:
        self.user_sent.append((user_id, content))

    def get_media(self, media_id: str) -> bytes:
        return b"img:" + media_id.encode()

    def get_user_name(self, user_id: str):
        return f"name-{user_id}"

    def get_chat_name(self, chat_id: str):
        return f"group-{chat_id}"


def test_group_text_conversion():
    msg = WeComMessage(
        from_user_name="zhangsan", msg_type="text", content="打卡 5公里",
        msg_id="42", chat_id="wrG", chat_type="group",
    )
    incoming = WecomChannel.to_incoming(msg)
    assert incoming is not None
    assert incoming.msg_type == TEXT
    assert incoming.is_group is True
    assert incoming.chat_id == "wrG"
    assert incoming.sender_id == "zhangsan"
    assert incoming.msg_id == "42"
    assert incoming.text == "打卡 5公里"


def test_private_text_conversion():
    msg = WeComMessage(from_user_name="zhangsan", msg_type="text", content="统计", msg_id="1")
    incoming = WecomChannel.to_incoming(msg)
    assert incoming is not None
    assert incoming.is_group is False
    assert incoming.chat_id == "zhangsan"


def test_image_conversion():
    msg = WeComMessage(
        from_user_name="zhangsan", msg_type="image", media_id="MEDIA_1",
        msg_id="2", chat_id="wrG", chat_type="group",
    )
    incoming = WecomChannel.to_incoming(msg)
    assert incoming is not None
    assert incoming.msg_type == IMAGE
    assert incoming.image_ref == "MEDIA_1"


def test_quote_message_flag():
    from run_bot.wecom.schemas import parse_message_xml

    xml = (
        "<xml><MsgType>text</MsgType><Content>+1</Content>"
        "<ChatId>wrG</ChatId><ChatType>group</ChatType>"
        "<Quote><MsgType>text</MsgType><Content>原文</Content></Quote></xml>"
    )
    incoming = WecomChannel.to_incoming(parse_message_xml(xml))
    assert incoming is not None
    assert incoming.quoted is True


def test_event_ignored():
    msg = WeComMessage(from_user_name="zhangsan", msg_type="event", event="enter_agent")
    assert WecomChannel.to_incoming(msg) is None


def test_dispatch_and_send():
    client = FakeClient()
    channel = WecomChannel(client)
    received = []
    channel.start(received.append)
    channel.dispatch(
        WeComMessage(
            from_user_name="u1", msg_type="text", content="帮助",
            msg_id="3", chat_id="wrG", chat_type="group",
        )
    )
    assert received and received[0].msg_id == "3"
    channel.send_text("wrG", "hi", is_group=True)
    channel.send_text("u1", "hi", is_group=False)
    assert client.group_sent == [("wrG", "hi")]
    assert client.user_sent == [("u1", "hi")]


def test_media_and_names():
    channel = WecomChannel(FakeClient())
    assert channel.download_image("M1") == b"img:M1"
    assert channel.get_member_name("u1") == "name-u1"
    assert channel.get_group_name("wrG") == "group-wrG"
