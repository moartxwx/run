"""数据库引擎与会话。"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from run_bot.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


_engine = None
_session_factory = None


def _create_sqlite_engine(url: str):
    """SQLite 引擎:内存库共享连接,文件库用连接池 + WAL。

    StaticPool 会让所有线程共用同一条连接,只适合测试用的内存库;
    文件库如果也用它,多线程并发写会事务交错。文件库改用默认连接池,
    并开启 WAL 与 busy_timeout,允许读写并发、写锁等待。
    """
    if ":memory:" in url:
        return create_engine(
            url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 15},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _record) -> None:  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=15000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

    return engine


def get_engine():
    global _engine
    if _engine is None:
        if settings.database_url.startswith("sqlite"):
            _engine = _create_sqlite_engine(settings.database_url)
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
    _ensure_columns(get_engine())
    logger.info("数据库表结构已就绪")


def _ensure_columns(engine) -> None:
    """轻量迁移:create_all 不会给已有表加列,这里补齐新增列。"""
    inspector = inspect(engine)
    if "groups" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("groups")}
    if "is_virtual" not in columns:
        with engine.begin() as conn:
            conn.execute(
                text("ALTER TABLE groups ADD COLUMN is_virtual BOOLEAN NOT NULL DEFAULT 0")
            )
        logger.info("groups 表已补充 is_virtual 列")
