"""数据库引擎:SQLite 连接池、WAL 与轻量迁移。"""

from sqlalchemy import inspect, text
from sqlalchemy.pool import StaticPool

from run_bot.config import settings
from run_bot.core import db


def _reset_db(monkeypatch, url: str) -> None:
    monkeypatch.setattr(settings, "database_url", url)
    if db._engine is not None:
        db._engine.dispose()
    db._engine = None
    db._session_factory = None


def _cleanup() -> None:
    if db._engine is not None:
        db._engine.dispose()
    db._engine = None
    db._session_factory = None


def test_memory_sqlite_uses_static_pool(monkeypatch):
    _reset_db(monkeypatch, "sqlite+pysqlite:///:memory:")
    try:
        db.init_db()
        assert isinstance(db.get_engine().pool, StaticPool)
    finally:
        _cleanup()


def test_file_sqlite_uses_pool_and_wal(monkeypatch, tmp_path):
    path = tmp_path / "run.db"
    _reset_db(monkeypatch, f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        db.init_db()
        engine = db.get_engine()
        assert not isinstance(engine.pool, StaticPool)
        with engine.connect() as conn:
            mode = conn.execute(text("PRAGMA journal_mode")).scalar()
        assert str(mode).lower() == "wal"
    finally:
        _cleanup()


def test_init_db_adds_is_virtual_to_existing_groups(monkeypatch):
    """老库升级:create_all 不会加列,init_db 需要补 is_virtual。"""
    _reset_db(monkeypatch, "sqlite+pysqlite:///:memory:")
    try:
        engine = db.get_engine()
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE groups ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "chat_id VARCHAR(64) NOT NULL UNIQUE, "
                    "name VARCHAR(128), "
                    "created_at DATETIME)"
                )
            )
        db.init_db()
        columns = {c["name"] for c in inspect(engine).get_columns("groups")}
        assert "is_virtual" in columns
    finally:
        _cleanup()
