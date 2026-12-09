"""ORM 模型(设计文档 4.1)。"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from run_bot.core.db import Base


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="")
    # 私聊会创建以 userid 为 chat_id 的虚拟群;定时汇总只推真实群
    is_virtual: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Member(Base):
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), default="")
    avatar: Mapped[str] = mapped_column(String(512), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CheckIn(Base):
    __tablename__ = "checkins"
    __table_args__ = (
        Index("ix_checkins_member_date", "member_id", "checkin_date"),
        Index("ix_checkins_date", "checkin_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), nullable=False)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False)  # text / image
    msg_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    image_hash: Mapped[str | None] = mapped_column(String(32), nullable=True)
    app_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    distance_km: Mapped[float] = mapped_column(Numeric(7, 2), nullable=False)
    duration_min: Mapped[float] = mapped_column(Numeric(7, 1), nullable=False)
    pace_sec_per_km: Mapped[int] = mapped_column(Integer, nullable=False)
    checkin_date: Mapped[date] = mapped_column(Date, nullable=False)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ProcessedMsg(Base):
    """回调幂等闸口:所有已处理消息的 msg_id(设计文档 BR-3)。"""

    __tablename__ = "processed_msgs"

    msg_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class MessageEvent(Base):
    """记录员事件日志:每条消息为什么记了/没记。"""

    __tablename__ = "message_events"
    __table_args__ = (
        Index("ix_message_events_msg_id", "msg_id"),
        Index("ix_message_events_event", "event"),
        Index("ix_message_events_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    msg_id: Mapped[str] = mapped_column(String(64), default="")
    channel: Mapped[str] = mapped_column(String(16), default="")
    chat_id: Mapped[str] = mapped_column(String(64), default="")
    sender_id: Mapped[str] = mapped_column(String(64), default="")
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class CheckInAudit(Base):
    """修改/删除留痕:原始数据和操作人,不随记录删除而丢失。"""

    __tablename__ = "checkin_audits"
    __table_args__ = (
        Index("ix_checkin_audits_member", "member_id"),
        Index("ix_checkin_audits_checkin", "checkin_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    checkin_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), nullable=False)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(8), nullable=False)  # update / delete
    old_distance_km: Mapped[float] = mapped_column(Numeric(7, 2), nullable=False)
    old_duration_min: Mapped[float] = mapped_column(Numeric(7, 1), nullable=False)
    old_pace_sec_per_km: Mapped[int] = mapped_column(Integer, nullable=False)
    old_checkin_date: Mapped[date] = mapped_column(Date, nullable=False)
    new_distance_km: Mapped[float | None] = mapped_column(Numeric(7, 2), nullable=True)
    new_duration_min: Mapped[float | None] = mapped_column(Numeric(7, 1), nullable=True)
    new_pace_sec_per_km: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
