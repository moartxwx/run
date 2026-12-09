"""LLM 客户端:OpenAI 兼容协议(智谱/通义/DeepSeek 等),文本 + 视觉。

换供应商只需改 .env 里的 LLM_BASE_URL / LLM_MODEL_*。
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from datetime import date
from typing import Optional

from openai import OpenAI
from PIL import Image

from run_bot.config import settings
from run_bot.llm import persona as persona_loader
from run_bot.llm import prompts

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """LLM 调用失败或输出不可解析。"""


class LLMClient:
    def __init__(
        self,
        api_key: str = "",
        base_url: str = "",
        model_text: str = "",
        model_vision: str = "",
        model_chat: str = "",
        timeout: float = 0,
    ) -> None:
        self.api_key = api_key or settings.llm_api_key
        self.base_url = base_url or settings.llm_base_url
        self.model_text = model_text or settings.llm_model_text
        self.model_chat = model_chat or settings.llm_model_chat or self.model_text
        self.model_vision = model_vision or settings.llm_model_vision
        self.timeout = timeout or settings.llm_timeout
        self._client: Optional[OpenAI] = None
        self._vision_client: Optional[OpenAI] = None

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _text_client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(
                api_key=self.api_key, base_url=self.base_url, timeout=self.timeout
            )
        return self._client

    def _image_client(self) -> OpenAI:
        """视觉模型可指向另一家兼容供应商(文本用 v4 flash、视觉用其他视觉模型)。"""
        if settings.llm_vision_base_url:
            if self._vision_client is None:
                self._vision_client = OpenAI(
                    api_key=settings.llm_vision_api_key or self.api_key,
                    base_url=settings.llm_vision_base_url,
                    timeout=self.timeout,
                )
            return self._vision_client
        return self._text_client()

    # ---------- 对外接口 ----------

    def parse_text(self, text: str, today: date) -> dict:
        """解析文本打卡,返回 LLM 原始 JSON(dict),异常抛 LLMError。"""
        messages = prompts.build_text_messages(
            today.isoformat(), _weekday_cn(today), text
        )
        return self._chat_json(self.model_text, messages, client=self._text_client())

    def parse_image(self, image_bytes: bytes, today: date) -> dict:
        """识别运动截图,返回 LLM 原始 JSON(dict),异常抛 LLMError。"""
        data_url = _image_to_data_url(image_bytes)
        messages = prompts.build_image_messages(
            today.isoformat(), _weekday_cn(today), data_url
        )
        return self._chat_json(self.model_vision, messages, client=self._image_client())

    def chat(
        self,
        text: str,
        user_name: str = "",
        profile: str = "",
        history: Optional[list[tuple[str, str]]] = None,
    ) -> str:
        """群聊里被 @ 时的简短对话/训练建议回复(不涉及打卡数据)。"""
        system_prompt = prompts.build_chat_system(
            user_name=user_name,
            persona=persona_loader.load_persona(),
            profile=profile,
        )
        messages = _chat_messages(system_prompt, history, text, user_name)
        try:
            resp = self._text_client().chat.completions.create(
                model=self.model_chat,
                messages=messages,
                temperature=0.5,
                max_tokens=600,
            )
        except Exception as e:  # noqa: BLE001
            raise LLMError(f"LLM 聊天回复失败: {e}") from e
        content = _plain_text((resp.choices[0].message.content or "").strip())
        if not content:
            raise LLMError("LLM 返回空聊天回复")
        return content

    def score_chime(self, context: list[tuple[str, str]], batch: list[tuple[str, str]]) -> dict:
        """接话评分:没人叫它时,判断要不要开口、回哪条。返回 LLM 原始 JSON(dict)。

        若配置了 CHIME_PROMPT_FILE,用文件里的「回应提问 / 主动闲聊」两段替换默认提示词。
        """
        question, proactive = prompts.load_chime_prompt_sections(
            settings.chime_prompt_file
        )
        messages = prompts.build_chime_messages(
            context, batch,
            question_prompt=question, proactive_prompt=proactive,
        )
        return self._chat_json(self.model_chat, messages, client=self._text_client())

    # ---------- 内部 ----------

    def _chat_json(self, model: str, messages: list[dict], client: OpenAI) -> dict:
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=0.0,
                max_tokens=1024,
                response_format={"type": "json_object"},
            )
        except Exception as first_err:  # 部分兼容接口不支持 response_format
            logger.warning("JSON 模式调用失败(%s),退化为普通模式重试", first_err)
            try:
                resp = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    temperature=0.0,
                    max_tokens=1024,
                )
            except Exception as e:  # noqa: BLE001
                raise LLMError(f"LLM 调用失败: {e}") from e
        content = (resp.choices[0].message.content or "").strip()
        return _extract_json(content)


def _chat_messages(
    system_prompt: str,
    history: Optional[list[tuple[str, str]]],
    text: str,
    user_name: str = "",
) -> list[dict]:
    """拼聊天消息;当前用户消息也带名字前缀,避免和群历史里的其他人串台。"""
    messages = [{"role": "system", "content": system_prompt}]
    for who, content in (history or [])[-8:]:
        messages.append({
            "role": "user" if who == "user" else "assistant",
            "content": content,
        })
    current = f"{user_name}:{text}" if user_name else text
    messages.append({"role": "user", "content": current})
    return messages


def _plain_text(text: str) -> str:
    """聊天回复去 Markdown:不出现星号/井号,保持纯文本。"""
    text = text.replace("**", "").replace("*", "")
    text = re.sub(r"(?m)^#{1,6}\s*", "", text)
    return text.strip()


def _image_to_data_url(image_bytes: bytes) -> str:
    """标准化图片(转 RGB、小图放大、限边长),输出 base64 data URL。"""
    try:
        img = Image.open(io.BytesIO(image_bytes))
        if img.mode != "RGB":
            img = img.convert("RGB")
        # 微信会把长截图缩得很小(常见 ~110px 宽),视觉模型读不清,先放大
        w, h = img.size
        min_side = min(w, h)
        if min_side > 0 and min_side < 600:
            scale = min(6.0, 600 / min_side)
            img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        img.thumbnail((settings.image_max_side, settings.image_max_side))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except Exception as e:  # noqa: BLE001
        raise LLMError(f"图片处理失败: {e}") from e


def _extract_json(content: str) -> dict:
    """从 LLM 输出中稳健提取 JSON 对象。"""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        # 兜底:取第一个 { 到最后一个 } 之间的内容
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            raise LLMError(f"LLM 输出不含 JSON: {content[:200]!r}")
        try:
            data = json.loads(m.group(0))
        except (json.JSONDecodeError, ValueError) as e:
            raise LLMError(f"LLM 输出 JSON 解析失败: {content[:200]!r}") from e
    if not isinstance(data, dict):
        raise LLMError(f"LLM 输出不是 JSON 对象: {content[:200]!r}")
    return data


def _weekday_cn(d: date) -> str:
    return "一二三四五六日"[d.weekday()]
