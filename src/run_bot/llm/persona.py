"""人设文件加载。

思路参考 Diana 的 SOUL.md:把「哈基米」的人格、语气和应对指南放在独立的
Markdown 文件里,运行时拼到聊天系统提示词最前面,改人设不用改代码。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from run_bot.config import settings

logger = logging.getLogger(__name__)

# src/run_bot/llm/persona.py -> 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# 路径 -> (mtime, 内容),文件改动后自动重新读取
_cache: dict[str, tuple[float, str]] = {}


def resolve_persona_path(path: Optional[str] = None) -> Optional[Path]:
    """把配置里的相对路径解析成存在的文件;先找当前目录,再找项目根目录。"""
    raw = (path if path is not None else settings.persona_file or "").strip()
    if not raw:
        return None
    p = Path(raw)
    candidates = [p] if p.is_absolute() else [Path.cwd() / p, PROJECT_ROOT / p]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_persona(path: Optional[str] = None) -> str:
    """读取人设正文;文件不存在或读取失败返回空字符串(调用方回退内置提示词)。"""
    p = resolve_persona_path(path)
    if p is None:
        return ""
    key = str(p)
    try:
        mtime = p.stat().st_mtime
        cached = _cache.get(key)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        text = p.read_text(encoding="utf-8").strip()
        _cache[key] = (mtime, text)
        if text:
            logger.info("已加载人设文件: %s (%d 字)", p, len(text))
        return text
    except OSError:
        logger.warning("读取人设文件失败: %s", p, exc_info=True)
        return ""
