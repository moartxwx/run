"""统计、排行榜、streak、群汇总(纯 SQL 计算,便于单测)。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from sqlalchemy import func, select

from run_bot.core.models import CheckIn, Group, Member

LEADERBOARD_LIMIT = 10


def _agg(s, member_id: Optional[int], group_id: Optional[int], since: Optional[date]) -> tuple[int, float, float]:
    stmt = select(
        func.count(CheckIn.id),
        func.coalesce(func.sum(CheckIn.distance_km), 0),
        func.coalesce(func.sum(CheckIn.duration_min), 0),
    )
    if member_id is not None:
        stmt = stmt.where(CheckIn.member_id == member_id)
    if group_id is not None:
        stmt = stmt.where(CheckIn.group_id == group_id)
    if since is not None:
        stmt = stmt.where(CheckIn.checkin_date >= since)
    count, dist, dur = s.execute(stmt).one()
    return int(count), float(dist), float(dur)


def personal_stats(s, member_id: int, today: date) -> dict:
    """个人统计:累计 / 本周 / 本月。"""
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    out = {}
    for label, since in (("累计", None), ("本周", week_start), ("本月", month_start)):
        count, dist, dur = _agg(s, member_id, None, since)
        pace = round(dur * 60 / dist, 1) if dist > 0 else None
        out[label] = {"count": count, "distance_km": round(dist, 2), "duration_min": round(dur, 1), "pace_sec_per_km": round(pace * 60) if pace else None}
    return out


def week_distance(s, member_id: int, today: date) -> tuple[int, float]:
    """本周(周一起)打卡次数和总距离。"""
    week_start = today - timedelta(days=today.weekday())
    count, dist, _ = _agg(s, member_id, None, week_start)
    return count, round(dist, 2)


def previous_week_same_period(s, member_id: int, today: date) -> float:
    """上周同一时段(周一 ~ 上周今天)的总距离,用于周增幅分析。"""
    week_start = today - timedelta(days=today.weekday())
    prev_start = week_start - timedelta(days=7)
    prev_until = prev_start + timedelta(days=today.weekday() + 1)
    stmt = select(func.coalesce(func.sum(CheckIn.distance_km), 0)).where(
        CheckIn.member_id == member_id,
        CheckIn.checkin_date >= prev_start,
        CheckIn.checkin_date < prev_until,
    )
    return round(float(s.execute(stmt).scalar_one() or 0), 2)


def _range_totals(
    s, member_id: int, since: date, until: date
) -> tuple[int, float]:
    stmt = select(
        func.count(CheckIn.id),
        func.coalesce(func.sum(CheckIn.distance_km), 0),
    ).where(
        CheckIn.member_id == member_id,
        CheckIn.checkin_date >= since,
        CheckIn.checkin_date < until,
    )
    count, dist = s.execute(stmt).one()
    return int(count), float(dist)


def runner_profile(s, member_id: int, today: date) -> dict:
    """跑者档案(全部由距离记录自动生成)。"""
    total_count, total_dist, _ = _agg(s, member_id, None, None)
    week_count, week_dist = week_distance(s, member_id, today)
    month_count, month_dist, _ = _agg(s, member_id, None, today.replace(day=1))
    current, longest = streak(s, member_id, today)
    week_start = today - timedelta(days=today.weekday())
    weeks = []
    for i in range(3, -1, -1):
        start = week_start - timedelta(days=7 * i)
        count, dist = _range_totals(s, member_id, start, start + timedelta(days=7))
        weeks.append({
            "start": start.isoformat(),
            "count": count,
            "distance_km": round(dist, 2),
        })
    longest_run = s.execute(
        select(func.coalesce(func.max(CheckIn.distance_km), 0)).where(
            CheckIn.member_id == member_id
        )
    ).scalar_one()
    return {
        "total_count": int(total_count),
        "total_distance_km": round(total_dist, 2),
        "week_count": int(week_count),
        "week_distance_km": round(week_dist, 2),
        "month_count": int(month_count),
        "month_distance_km": round(month_dist, 2),
        "streak_current": current,
        "streak_longest": longest,
        "longest_run_km": round(float(longest_run or 0), 2),
        "weeks": weeks,
    }


def profile_summary(profile: dict) -> str:
    """给聊天模型看的紧凑档案(不展示给用户)。"""
    weeks = " / ".join(f"{w['distance_km']:.1f}" for w in profile["weeks"])
    return (
        f"累计 {profile['total_count']} 次 {profile['total_distance_km']:.1f} km;"
        f"本周 {profile['week_count']} 次 {profile['week_distance_km']:.1f} km;"
        f"本月 {profile['month_count']} 次 {profile['month_distance_km']:.1f} km;"
        f"连续 {profile['streak_current']} 天(最长 {profile['streak_longest']} 天);"
        f"近四周每周 {weeks} km(旧到新);"
        f"最长单次 {profile['longest_run_km']:.1f} km"
    )


def leaderboard(
    s, group_id: Optional[int], since: Optional[date], until: Optional[date] = None,
    limit: int = LEADERBOARD_LIMIT,
) -> list[dict]:
    """按时间段里程排序的排行榜。"""
    stmt = (
        select(
            Member.id,
            Member.name,
            Member.user_id,
            func.count(CheckIn.id).label("cnt"),
            func.sum(CheckIn.distance_km).label("dist"),
        )
        .join(CheckIn, CheckIn.member_id == Member.id)
    )
    if group_id is not None:
        stmt = stmt.where(CheckIn.group_id == group_id)
    if since is not None:
        stmt = stmt.where(CheckIn.checkin_date >= since)
    if until is not None:
        stmt = stmt.where(CheckIn.checkin_date < until)
    stmt = stmt.group_by(Member.id).order_by(func.sum(CheckIn.distance_km).desc()).limit(limit)
    rows = s.execute(stmt).all()
    return [
        {
            "member_id": r.id,
            "name": r.name or r.user_id,
            "count": int(r.cnt),
            "distance_km": round(float(r.dist), 2),
        }
        for r in rows
    ]


def streak(s, member_id: int, today: date) -> tuple[int, int]:
    """返回 (当前连续天数, 历史最长连续天数)。当天未打卡但昨天打了,当前 streak 不断。"""
    dates = set(
        s.execute(select(CheckIn.checkin_date).where(CheckIn.member_id == member_id)).scalars()
    )

    def count_back(start: date) -> int:
        n, d = 0, start
        while d in dates:
            n += 1
            d -= timedelta(days=1)
        return n

    current = count_back(today)
    if current == 0:
        current = count_back(today - timedelta(days=1))

    # 最长连续:从每个连续段的第一天向后数
    longest = 0
    for d in sorted(dates):
        if d - timedelta(days=1) in dates:
            continue  # 不是段起点
        n, cur = 0, d
        while cur in dates:
            n += 1
            cur += timedelta(days=1)
        longest = max(longest, n)
    return current, longest


def group_today_summary(s, group_id: int, today: date) -> dict:
    """当日群汇总:人数、总里程、今日之星。"""
    count, dist, _ = _agg(s, None, group_id, today)
    top = leaderboard(s, group_id, today, limit=1)
    return {
        "count": count,
        "distance_km": round(dist, 2),
        "star": top[0] if top else None,
    }


def members_breaking_streak(s, group_id: Optional[int], today: date, min_days: int = 3) -> list[dict]:
    """连续 ≥min_days 但今天还没打卡的成员(定时提醒用)。"""
    member_ids = select(Member.id)
    if group_id is not None:
        member_ids = select(CheckIn.member_id).where(CheckIn.group_id == group_id).distinct()
    out = []
    for (mid,) in s.execute(member_ids).all():
        current, _ = streak(s, mid, today)
        if current >= min_days:
            has_today = s.execute(
                select(CheckIn.id).where(
                    CheckIn.member_id == mid, CheckIn.checkin_date == today
                ).limit(1)
            ).first()
            if not has_today:
                m = s.get(Member, mid)
                out.append({"name": (m.name if m else "") or str(mid), "streak": current})
    return out


def _member_totals(
    s, group_id: Optional[int], since: date, until: date
) -> dict[int, float]:
    stmt = (
        select(CheckIn.member_id, func.sum(CheckIn.distance_km))
        .where(CheckIn.checkin_date >= since, CheckIn.checkin_date < until)
    )
    if group_id is not None:
        stmt = stmt.where(CheckIn.group_id == group_id)
    return {
        int(mid): float(dist or 0)
        for mid, dist in s.execute(stmt.group_by(CheckIn.member_id)).all()
    }


def monthly_summary(
    s, group_id: Optional[int], month_start: date, until: Optional[date] = None
) -> dict:
    """月度小结:人次、总里程、出勤率、跑量榜、进步最大。"""
    if until is None:
        until = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    stmt = select(
        func.count(CheckIn.id),
        func.coalesce(func.sum(CheckIn.distance_km), 0),
        func.count(func.distinct(CheckIn.member_id)),
    ).where(CheckIn.checkin_date >= month_start, CheckIn.checkin_date < until)
    total_stmt = select(func.count(func.distinct(CheckIn.member_id)))
    if group_id is not None:
        stmt = stmt.where(CheckIn.group_id == group_id)
        total_stmt = total_stmt.where(CheckIn.group_id == group_id)
    count, dist, active = s.execute(stmt).one()
    total_members = int(s.execute(total_stmt).scalar_one() or 0)

    cur = _member_totals(s, group_id, month_start, until)
    prev_start = (month_start - timedelta(days=1)).replace(day=1)
    prev = _member_totals(s, group_id, prev_start, month_start)
    improved: list[dict] = []
    for member_id, distance in cur.items():
        last = prev.get(member_id, 0.0)
        delta = distance - last
        if delta <= 0:
            continue
        member = s.get(Member, member_id)
        improved.append({
            "member_id": member_id,
            "name": (member.name if member else "") or str(member_id),
            "distance_km": round(distance, 2),
            "last_distance_km": round(last, 2),
            "delta_km": round(delta, 2),
        })
    improved.sort(key=lambda x: x["delta_km"], reverse=True)

    return {
        "count": int(count),
        "distance_km": round(float(dist), 2),
        "active_members": int(active),
        "total_members": total_members,
        "attendance_rate": round(active / total_members * 100, 1) if total_members else 0.0,
        "top": leaderboard(s, group_id, month_start, until, limit=3),
        "improved": improved[:3],
    }


def weekly_report(s, group_id: Optional[int], week_start: date) -> dict:
    """上周汇总:总里程、人次、周冠军、最长 streak 保持者。"""
    week_end = week_start + timedelta(days=7)
    stmt = (
        select(func.count(CheckIn.id), func.coalesce(func.sum(CheckIn.distance_km), 0))
        .where(CheckIn.checkin_date >= week_start, CheckIn.checkin_date < week_end)
    )
    if group_id is not None:
        stmt = stmt.where(CheckIn.group_id == group_id)
    count, dist = s.execute(stmt).one()
    board = leaderboard(s, group_id, week_start, limit=1)
    return {
        "count": int(count),
        "distance_km": round(float(dist), 2),
        "champion": board[0] if board else None,
    }


def known_group_chat_ids(s) -> list[tuple[int, str]]:
    """所有已知群(定时推送目标)。"""
    return [(g.id, g.chat_id) for g in s.execute(select(Group)).scalars()]
