"""统计、排行榜、streak 算法。"""

from datetime import date, timedelta

from run_bot.core import stats
from run_bot.core.models import CheckIn, Group, Member

TODAY = date(2026, 11, 26)  # 周四


def _seed(db, rows: list[tuple[str, str, date, float, float]]):
    """rows: (group_chat, user_id, date, distance_km, duration_min)"""
    with db.session_scope() as s:
        for chat, uid, d, dist, dur in rows:
            g = s.query(Group).filter_by(chat_id=chat).first() or Group(chat_id=chat)
            s.add(g)
            s.flush()
            m = s.query(Member).filter_by(user_id=uid).first() or Member(user_id=uid, name=uid)
            s.add(m)
            s.flush()
            s.add(
                CheckIn(
                    member_id=m.id,
                    group_id=g.id,
                    source="text",
                    msg_id=f"m-{uid}-{d}-{dist}",
                    distance_km=dist,
                    duration_min=dur,
                    pace_sec_per_km=int(dur * 60 / dist),
                    checkin_date=d,
                )
            )


def test_personal_stats_periods(db_env):
    db = db_env
    _seed(db, [
        ("wrG", "a", TODAY, 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=1), 3.0, 20.0),
        ("wrG", "a", TODAY - timedelta(days=20), 10.0, 60.0),
    ])
    with db.session_scope() as s:
        member_id = s.query(Member).filter_by(user_id="a").one().id
        data = stats.personal_stats(s, member_id, TODAY)

    assert data["累计"]["count"] == 3
    assert data["累计"]["distance_km"] == 18.0
    # TODAY 是周四,本周从周一起 → 只含 TODAY 与昨天
    assert data["本周"]["count"] == 2
    assert data["本周"]["distance_km"] == 8.0
    assert data["本月"]["count"] == 3


def test_leaderboard_ordering_and_until(db_env):
    db = db_env
    _seed(db, [
        ("wrG", "a", TODAY, 5.0, 30.0),
        ("wrG", "b", TODAY, 8.0, 40.0),
        ("wrG", "c", TODAY, 3.0, 20.0),
        ("wrH", "a", TODAY, 100.0, 400.0),  # 其他群,不应计入 wrG
    ])
    with db.session_scope() as s:
        gid = s.query(Group).filter_by(chat_id="wrG").one().id
        rows = stats.leaderboard(s, gid, TODAY)
        assert [r["name"] for r in rows] == ["b", "a", "c"]
        assert rows[0]["distance_km"] == 8.0

        # until 边界:不含今天
        rows2 = stats.leaderboard(s, gid, None, until=TODAY)
        assert rows2 == []


def test_streak_current_and_longest(db_env):
    db = db_env
    _seed(db, [
        ("wrG", "a", TODAY, 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=1), 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=2), 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=10), 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=11), 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=12), 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=13), 5.0, 30.0),
    ])
    with db.session_scope() as s:
        member_id = s.query(Member).filter_by(user_id="a").one().id
        current, longest = stats.streak(s, member_id, TODAY)
    assert current == 3
    assert longest == 4


def test_streak_not_broken_before_today_ends(db_env):
    """BR-5:今天还没打卡但昨天打了,streak 不断。"""
    db = db_env
    _seed(db, [
        ("wrG", "a", TODAY - timedelta(days=1), 5.0, 30.0),
        ("wrG", "a", TODAY - timedelta(days=2), 5.0, 30.0),
    ])
    with db.session_scope() as s:
        member_id = s.query(Member).filter_by(user_id="a").one().id
        current, _ = stats.streak(s, member_id, TODAY)
    assert current == 2


def test_streak_zero_when_broken(db_env):
    db = db_env
    _seed(db, [("wrG", "a", TODAY - timedelta(days=3), 5.0, 30.0)])
    with db.session_scope() as s:
        member_id = s.query(Member).filter_by(user_id="a").one().id
        current, longest = stats.streak(s, member_id, TODAY)
    assert current == 0
    assert longest == 1


def test_group_today_summary_and_breaking(db_env):
    db = db_env
    _seed(db, [
        ("wrG", "a", TODAY, 5.0, 30.0),
        ("wrG", "b", TODAY - timedelta(days=1), 5.0, 30.0),
        ("wrG", "b", TODAY - timedelta(days=2), 5.0, 30.0),
        ("wrG", "b", TODAY - timedelta(days=3), 5.0, 30.0),
    ])
    with db.session_scope() as s:
        gid = s.query(Group).filter_by(chat_id="wrG").one().id
        summary = stats.group_today_summary(s, gid, TODAY)
        breaking = stats.members_breaking_streak(s, gid, TODAY)
    assert summary["count"] == 1
    assert summary["distance_km"] == 5.0
    assert summary["star"]["name"] == "a"
    assert len(breaking) == 1
    assert breaking[0]["name"] == "b"
    assert breaking[0]["streak"] == 3
