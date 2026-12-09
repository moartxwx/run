"""查看记录员日志:事件日志 + 修改/删除留痕。

用法:
    python scripts/show_recorder_log.py
    python scripts/show_recorder_log.py --events 50 --audits 20
    python scripts/show_recorder_log.py --msg-id wx4:abcdef
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="查看记录员事件日志与修改留痕")
    parser.add_argument("--events", type=int, default=30, help="最近事件条数")
    parser.add_argument("--audits", type=int, default=20, help="最近修改/删除条数")
    parser.add_argument("--msg-id", default="", help="只看某条消息的事件")
    args = parser.parse_args()

    from sqlalchemy import select

    from run_bot.core.db import init_db, session_scope
    from run_bot.core.models import CheckInAudit, MessageEvent

    init_db()  # 老库自动补建新增的日志/留痕表
    with session_scope() as s:
        stmt = select(MessageEvent)
        if args.msg_id:
            stmt = stmt.where(MessageEvent.msg_id == args.msg_id)
        stmt = stmt.order_by(MessageEvent.id.desc()).limit(args.events)
        events = list(s.execute(stmt).scalars())
        audits = list(
            s.execute(
                select(CheckInAudit).order_by(CheckInAudit.id.desc()).limit(args.audits)
            ).scalars()
        )

    print("=" * 60)
    print(f"最近事件({len(events)} 条)")
    for e in events:
        detail = f" detail={e.detail}" if e.detail else ""
        print(
            f"  [{e.created_at}] {e.event} msg={e.msg_id} "
            f"sender={e.sender_id} reason={e.reason}{detail}"
        )

    print("=" * 60)
    print(f"最近修改/删除({len(audits)} 条)")
    for a in audits:
        if a.action == "update":
            change = (
                f"{float(a.old_distance_km):.2f}km/{float(a.old_duration_min):.0f}min"
                f" -> {float(a.new_distance_km):.2f}km/{float(a.new_duration_min):.0f}min"
            )
        else:
            change = f"{float(a.old_distance_km):.2f}km/{float(a.old_duration_min):.0f}min -> 删除"
        print(
            f"  [{a.created_at}] {a.action} member={a.member_id} "
            f"checkin={a.checkin_id} {change} raw={a.raw_text!r}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
