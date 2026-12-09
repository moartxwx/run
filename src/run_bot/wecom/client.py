"""企业微信 API 客户端:token 管理、发消息、下载素材、查用户/群信息。"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import httpx

from run_bot.config import settings

logger = logging.getLogger(__name__)


class WeComAPIError(Exception):
    """企业微信 API 返回错误码。"""

    def __init__(self, errcode: int, errmsg: str) -> None:
        self.errcode = errcode
        self.errmsg = errmsg
        super().__init__(f"企业微信 API 错误 {errcode}: {errmsg}")


class WeComClient:
    """线程安全的 API 客户端,access_token 内存缓存(提前 5 分钟过期)。"""

    def __init__(
        self,
        corpid: str = "",
        secret: str = "",
        agent_id: str = "",
        api_base: str = "",
    ) -> None:
        self.corpid = corpid or settings.wecom_corp_id
        self.secret = secret or settings.wecom_secret
        self.agent_id = agent_id or settings.wecom_agent_id
        self.api_base = (api_base or settings.wecom_api_base).rstrip("/")
        self._token: Optional[str] = None
        self._token_expire_at: float = 0.0
        self._lock = threading.Lock()

    # ---------- token ----------

    def get_access_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._token_expire_at:
                return self._token
            resp = httpx.get(
                f"{self.api_base}/cgi-bin/gettoken",
                params={"corpid": self.corpid, "corpsecret": self.secret},
                timeout=10,
            )
            data = self._check(resp)
            self._token = data["access_token"]
            self._token_expire_at = time.time() + data.get("expires_in", 7200) - 300
            return self._token

    # ---------- 发消息 ----------

    def send_group_text(self, chat_id: str, content: str) -> None:
        self._send(
            {"msgtype": "text", "text": {"content": content}}, chat_id=chat_id
        )

    def send_group_markdown(self, chat_id: str, content: str) -> None:
        self._send(
            {"msgtype": "markdown", "markdown": {"content": content}}, chat_id=chat_id
        )

    def send_user_text(self, user_id: str, content: str) -> None:
        self._send(
            {"msgtype": "text", "text": {"content": content}}, user_id=user_id
        )

    def _send(
        self, body: dict, chat_id: str = "", user_id: str = ""
    ) -> None:
        body = {"agentid": int(self.agent_id), **body}
        if chat_id:
            body["chatid"] = chat_id
        elif user_id:
            body["touser"] = user_id
        else:
            raise ValueError("必须指定 chat_id 或 user_id")
        resp = httpx.post(
            f"{self.api_base}/cgi-bin/message/send",
            params={"access_token": self.get_access_token()},
            json=body,
            timeout=10,
        )
        self._check(resp)

    # ---------- 素材与信息 ----------

    def get_media(self, media_id: str) -> bytes:
        """下载回调图片(临时素材,3 天有效)。"""
        resp = httpx.get(
            f"{self.api_base}/cgi-bin/media/get",
            params={"access_token": self.get_access_token(), "media_id": media_id},
            timeout=30,
            follow_redirects=True,
        )
        if resp.status_code == 200 and resp.content and not resp.headers.get(
            "content-type", ""
        ).startswith("application/json"):
            return resp.content
        # 出错时返回 JSON 错误体
        self._check(resp)
        raise WeComAPIError(-1, "素材下载失败")

    def get_user_name(self, user_id: str) -> Optional[str]:
        """查询成员姓名(需要通讯录权限);失败返回 None。"""
        try:
            resp = httpx.get(
                f"{self.api_base}/cgi-bin/user/get",
                params={"access_token": self.get_access_token(), "userid": user_id},
                timeout=10,
            )
            return self._check(resp).get("name")
        except (WeComAPIError, httpx.HTTPError) as e:
            logger.warning("查询成员 %s 姓名失败: %s", user_id, e)
            return None

    def get_chat_name(self, chat_id: str) -> Optional[str]:
        """查询群名(需要群会话权限);失败返回 None。"""
        try:
            resp = httpx.post(
                f"{self.api_base}/cgi-bin/appchat/get",
                params={"access_token": self.get_access_token()},
                json={"chatid": chat_id},
                timeout=10,
            )
            return self._check(resp).get("chat_info", {}).get("name")
        except (WeComAPIError, httpx.HTTPError) as e:
            logger.warning("查询群 %s 名称失败: %s", chat_id, e)
            return None

    # ---------- 工具 ----------

    @staticmethod
    def _check(resp: httpx.Response) -> dict:
        try:
            data = resp.json()
        except ValueError as e:
            raise WeComAPIError(-1, f"响应非 JSON: {resp.text[:200]}") from e
        errcode = data.get("errcode", 0)
        if errcode != 0:
            raise WeComAPIError(errcode, data.get("errmsg", ""))
        return data
