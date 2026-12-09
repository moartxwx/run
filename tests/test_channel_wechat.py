"""个人微信适配器:消息映射、@ 过滤、白名单、图片、发送与名称缓存。"""

import pytest

from run_bot.channel.base import IMAGE, TEXT
from run_bot.channel.wechat import WechatChannel
from tests.conftest import make_image

ROOM = "12345@chatroom"
BOT = "wxid_bot"


class FakeWxMsg:
    def __init__(
        self,
        id: int = 1001,
        type: int = 1,
        sender: str = "wxid_a",
        roomid: str = "",
        content: str = "",
        extra: str = "",
        is_self: bool = False,
        at: bool = True,
    ) -> None:
        self.id = id
        self.type = type
        self.sender = sender
        self.roomid = roomid
        self.content = content
        self.extra = extra
        self.xml = ""
        self._is_self = is_self
        self._at = at

    def from_self(self) -> bool:
        return self._is_self

    def from_group(self) -> bool:
        return bool(self.roomid)

    def is_at(self, wxid: str) -> bool:
        return self._at and wxid == BOT


class FakeWcf:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.contacts = [{"wxid": "wxid_a", "name": "张三", "remark": ""}]
        self.members = {"wxid_a": "张三(群名片)"}
        self.downloaded: list[int] = []
        self.contacts_calls = 0

    def send_text(self, msg: str, receiver: str) -> int:
        self.sent.append((receiver, msg))
        return 0

    def get_contacts(self):
        self.contacts_calls += 1
        return self.contacts

    def get_chatroom_members(self, roomid: str):
        return self.members

    def download_image(self, msg_id: int, extra: str, dir: str, timeout: int = 30) -> str:
        self.downloaded.append(msg_id)
        return self._path


@pytest.fixture()
def channel() -> WechatChannel:
    return WechatChannel(
        wcf=FakeWcf(), self_wxid=BOT, at_only=True, room_ids=set(), allow_private=True
    )


def test_group_text_at_bot(channel):
    msg = FakeWxMsg(roomid=ROOM, sender="wxid_a", content="@小号 打卡 5公里 30分钟")
    incoming = channel.to_incoming(msg)
    assert incoming is not None
    assert incoming.msg_type == TEXT
    assert incoming.is_group is True
    assert incoming.chat_id == ROOM
    assert incoming.sender_id == "wxid_a"
    assert incoming.msg_id == "1001"
    assert incoming.text == "打卡 5公里 30分钟"


def test_quoted_message_detected(channel):
    msg = FakeWxMsg(roomid=ROOM, content="@小号 你这句不错")
    msg.xml = (
        "<msgsource><refermsg><content>原文</content></refermsg></msgsource>"
    )
    incoming = channel.to_incoming(msg)
    assert incoming is not None
    assert incoming.quoted is True


def test_group_text_without_at_ignored(channel):
    msg = FakeWxMsg(roomid=ROOM, content="大家早")
    msg._at = False
    assert channel.to_incoming(msg) is None


def test_unaddressed_text_forwarded_when_bot_listens(monkeypatch):
    """开了触发词/接话/复读后,未 @ 的群文字也要交给 Bot 判断。"""
    from run_bot.config import settings

    monkeypatch.setattr(settings, "trigger_words", "哈基米")
    ch = WechatChannel(wcf=FakeWcf(), self_wxid=BOT, at_only=True, room_ids=set())
    msg = FakeWxMsg(roomid=ROOM, content="哈基米 今天跑吗")
    msg._at = False
    incoming = ch.to_incoming(msg)
    assert incoming is not None
    assert incoming.mentioned is False
    assert incoming.text == "哈基米 今天跑吗"


def test_unaddressed_image_still_ignored_when_bot_listens(monkeypatch):
    """未 @ 的图片仍按旧行为忽略,避免把群里所有照片都当打卡。"""
    from run_bot.config import settings

    monkeypatch.setattr(settings, "trigger_words", "哈基米")
    ch = WechatChannel(wcf=FakeWcf(), self_wxid=BOT, at_only=True, room_ids=set())
    msg = FakeWxMsg(type=3, roomid=ROOM, extra="x")
    msg._at = False
    assert ch.to_incoming(msg) is None


def test_open_mode_marks_group_messages_mentioned():
    ch = WechatChannel(wcf=FakeWcf(), self_wxid=BOT, at_only=False, room_ids=set())
    msg = FakeWxMsg(roomid=ROOM, content="大家早")
    msg._at = False
    incoming = ch.to_incoming(msg)
    assert incoming is not None
    assert incoming.mentioned is True


def test_group_whitelist():
    msg = FakeWxMsg(roomid=ROOM, content="@小号 打卡 5公里")
    restricted = WechatChannel(
        wcf=FakeWcf(), self_wxid=BOT, at_only=True, room_ids={ROOM}
    )
    assert restricted.to_incoming(msg) is not None
    assert restricted.to_incoming(
        FakeWxMsg(roomid="other@chatroom", content="@小号 打卡")
    ) is None
    # 空白名单 = 所有群(@ 仍必需)
    open_channel = WechatChannel(
        wcf=FakeWcf(), self_wxid=BOT, at_only=True, room_ids=set()
    )
    assert open_channel.to_incoming(
        FakeWxMsg(roomid="other@chatroom", content="@小号 打卡")
    ) is not None


def test_self_message_ignored(channel):
    msg = FakeWxMsg(roomid=ROOM, content="@小号 打卡", is_self=True)
    assert channel.to_incoming(msg) is None


def test_private_text(channel):
    msg = FakeWxMsg(roomid="", sender="wxid_a", content="打卡 5公里")
    incoming = channel.to_incoming(msg)
    assert incoming is not None
    assert incoming.is_group is False
    assert incoming.chat_id == "wxid_a"
    assert incoming.text == "打卡 5公里"


def test_private_disabled():
    ch = WechatChannel(
        wcf=FakeWcf(), self_wxid=BOT, at_only=True, room_ids=set(), allow_private=False
    )
    assert ch.to_incoming(FakeWxMsg(roomid="", sender="wxid_a", content="打卡")) is None


def test_image_uses_local_path(channel, tmp_path):
    img_path = tmp_path / "shot.png"
    img_path.write_bytes(make_image(seed=1))
    msg = FakeWxMsg(type=3, roomid=ROOM, extra=str(img_path))
    incoming = channel.to_incoming(msg)
    assert incoming is not None
    assert incoming.msg_type == IMAGE
    assert incoming.image_ref == str(img_path)
    assert channel.download_image(incoming.image_ref) == img_path.read_bytes()


def test_image_without_path_downloads_by_msgid(channel, tmp_path):
    img_path = tmp_path / "dl.png"
    img_path.write_bytes(make_image(seed=2))
    channel._wcf._path = str(img_path)
    msg = FakeWxMsg(id=999, type=3, roomid=ROOM, extra="")
    incoming = channel.to_incoming(msg)
    assert incoming is not None
    assert incoming.image_ref == "msgid:999"
    assert channel.download_image(incoming.image_ref) == img_path.read_bytes()
    assert channel._wcf.downloaded == [999]


def test_unsupported_message_type_ignored(channel):
    assert channel.to_incoming(FakeWxMsg(type=49, roomid=ROOM)) is None


def test_send_text(channel):
    channel.send_text(ROOM, "你好", is_group=True)
    assert channel._wcf.sent == [(ROOM, "你好")]


def test_member_name_from_group_then_cache(channel):
    assert channel.get_member_name("wxid_a", ROOM) == "张三(群名片)"
    # 第二次走缓存
    channel.get_member_name("wxid_a", ROOM)
    assert channel.get_member_name("unknown", ROOM) is None
    # 群成员缓存不重复查询
    assert channel._wcf.members == {"wxid_a": "张三(群名片)"}


def test_member_name_fallback_to_contacts(channel):
    assert channel.get_member_name("wxid_a", None) == "张三"
    calls = channel._wcf.contacts_calls
    channel.get_member_name("wxid_a", None)
    assert channel._wcf.contacts_calls == calls  # 命中缓存


def test_real_wcferry_wxmsg_mapping():
    """用 wcferry 真实 WxMsg 类验证字段映射与 @ 解析(不连接微信)。"""
    pb_mod = pytest.importorskip("wcferry.wcf_pb2")
    wxmsg_mod = pytest.importorskip("wcferry.wxmsg")

    pb = pb_mod.WxMsg()
    pb.type = 1
    pb.id = 987654321
    pb.sender = "wxid_a"
    pb.roomid = "123@chatroom"
    pb.content = "@小号 打卡 5公里 30分钟"
    pb.xml = "<msgsource><atuserlist>wxid_bot</atuserlist></msgsource>"
    pb.is_group = True
    pb.is_self = False

    ch = WechatChannel(wcf=object(), self_wxid=BOT, at_only=True, room_ids=set())
    incoming = ch.to_incoming(wxmsg_mod.WxMsg(pb))
    assert incoming is not None
    assert incoming.text == "打卡 5公里 30分钟"
    assert incoming.msg_id == "987654321"
    assert incoming.chat_id == "123@chatroom"

    # @所有人 不视为 @ 机器人
    pb.content = "@所有人 打卡 5公里"
    assert ch.to_incoming(wxmsg_mod.WxMsg(pb)) is None
