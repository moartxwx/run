"""数据库引擎与会话。"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from run_bot.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


_engine = None
_session_factory = None


def get_engine():
    global _engine
    if _engine is None:
        if settings.database_url.startswith("sqlite"):
            # 内存库用 StaticPool 让所有连接共享同一份数据(测试场景)
            _engine = create_engine(
                settings.database_url,
                connect_args={"check_same_thread": False},
                poolclass=StaticPool,
            )
        else:
            _engine = create_engine(
                settings.database_url,
                pool_pre_ping=True,
                pool_recycle=3600,
            )
    return _engine


def get_session_factory() -> sessionmaker:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    return _session_factory


@contextmanager
def session_scope() -> Iterator[Session]:
    """事务会话:正常提交,异常回滚。"""
    session: Session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    """建表(幂等)。MySQL 库需预先创建,见 README。"""
    if not settings.auto_create_tables:
        return
    from run_bot.core import models  # noqa: F401  确保模型注册

    url = settings.database_url
    if url.startswith("sqlite") and ":memory:" not in url:
        # 本地 SQLite 文件:自动创建所在目录
        import os

        path = url.split("///", 1)[-1].split("?", 1)[0]
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    Base.metadata.create_all(get_engine())
    logger.info("数据库表结构已就绪")
