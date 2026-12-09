"""应用入口:组装通道与依赖,启动 HTTP 服务 + 消息监听 + 定时任务。

运行:python -m run_bot.main
通道由 .env 的 CHANNEL 决定:wecom(默认)/ wechat(个人微信 WeChatFerry)
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from contextlib import asynccontextmanager

# Windows 高 DPI:必须在导入 pyautogui 等库之前设置,否则截图坐标与点击坐标会错位。
if sys.platform == "win32":
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

from fastapi import FastAPI

from run_bot.bot.commands import Bot
from run_bot.bot.scheduler import ReportScheduler
from run_bot.channel.base import Channel
from run_bot.channel.wechat import WechatChannel
from run_bot.channel.wechat4 import Wechat4Channel
from run_bot.channel.wecom import WecomChannel
from run_bot.config import settings
from run_bot.core.db import init_db
from run_bot.core.service import CheckInService
from run_bot.llm.client import LLMClient
from run_bot.wecom import callback
from run_bot.wecom.client import WeComClient

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("run_bot")


def _log_uncaught(exc_type, exc, tb) -> None:
    logger.critical("未捕获异常", exc_info=(exc_type, exc, tb))


def _log_thread_uncaught(args) -> None:
    thread = getattr(args, "thread", None)
    logger.critical(
        "线程未捕获异常 %s", getattr(thread, "name", "?"),
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


sys.excepthook = _log_uncaught
threading.excepthook = _log_thread_uncaught

# 控制台之外再写一份轮转日志,便于事后查看机器人操作记录
if settings.log_file:
    from logging.handlers import RotatingFileHandler
    from pathlib import Path

    log_path = Path(settings.log_file)
    if not log_path.is_absolute():
        log_path = Path(__file__).resolve().parents[2] / log_path
    log_path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    root = logging.getLogger()
    target = str(log_path.resolve())
    # `python -m run_bot.main` 会被导入两次(__main__ 与 run_bot.main),避免重复 print
    if not any(
        isinstance(h, RotatingFileHandler)
        and getattr(h, "baseFilename", "") == target
        for h in root.handlers
    ):
        root.addHandler(file_handler)

_scheduler: ReportScheduler | None = None


def _build_channel() -> Channel:
    mode = (settings.channel or "wecom").strip().lower()
    if mode in ("wechat4", "weixin4"):
        return Wechat4Channel()
    if mode == "wechat":
        return WechatChannel()
    if mode != "wecom":
        raise ValueError(f"未知 CHANNEL={mode!r},可选 wecom / wechat / wechat4")
    return WecomChannel(WeComClient())


def _start_wechat(channel: WechatChannel, handler) -> None:
    try:
        channel.start(handler)
    except Exception:  # noqa: BLE001
        logger.exception("后台通道启动失败(检查微信登录/依赖/窗口状态)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _scheduler
    logger.info("跑步打卡机器人 v1.0 启动中...")
    init_db()
    channel = _build_channel()
    llm = LLMClient()
    if llm.configured:
        logger.info("LLM 已配置: text=%s vision=%s", llm.model_text, llm.model_vision)
    else:
        logger.warning("LLM 未配置(LLM_API_KEY 为空),打卡功能不可用")

    service = CheckInService(channel=channel, llm=llm)
    bot = Bot(channel, service)

    if isinstance(channel, WecomChannel):
        callback.setup(channel, bot.handle)
        logger.info(
            "通道: 企业微信,回调 %s://%s:%s%s",
            "http", settings.host, settings.port, settings.callback_path,
        )
    else:
        # 启动可能阻塞到微信扫码登录/OCR 初始化,放后台线程,不阻塞 HTTP 健康检查
        threading.Thread(
            target=_start_wechat, args=(channel, bot.handle),
            name="wechat-start", daemon=True,
        ).start()
        logger.info("通道: %s,后台线程启动中", channel.name)

    _scheduler = ReportScheduler(channel)
    _scheduler.start()
    yield
    if _scheduler:
        _scheduler.shutdown()
    channel.stop()


app = FastAPI(title="跑步打卡机器人", lifespan=lifespan)
app.include_router(callback.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "channel": settings.channel}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("run_bot.main:app", host=settings.host, port=settings.port, log_level=settings.log_level)
