"""回复文案与报告模板:统一使用哈基米的口吻(纯文本,不使用 emoji / Markdown)。"""

HELP_TEXT = """哈基米使用说明,收好啦喵

- 打卡:直接发运动 App 截图,不用 @我
- 修改:「修改 6公里」改当天最后一条
- 删除:「删除」删当天最后一条;「删除 昨天」删昨天的
- 统计:「统计」看个人累计/本周/本月
- 排行:「排行」「排行 本月」「排行 总」
- 连续:「连续」看连续打卡天数
- 档案:「档案」看你的跑者档案
- 月报:「月报」看本月小结;「月报 上月」看上个月
- 同一天可以多次打卡,同一张截图只算一次"""

UNKNOWN_TEXT = """这条我没接住喵
可以直接发运动 App 截图打卡,或者试试:
- 「修改 6公里」修正数据
- 「删除」/「删除 昨天」删记录
- 「统计」「排行」「连续」「档案」查数据
- 「帮助」看完整说明"""

ERROR_TEXT = "这条我处理到一半卡住了,可能没处理完整。稍后再发一次,或者直接发张运动截图试试喵"


def render_personal_stats(name: str, stats: dict, streak_now: int, streak_longest: int) -> str:
    lines = [f"{name} 的跑步统计来啦"]
    for label, v in stats.items():
        if v["count"] == 0:
            lines.append(f"- {label}:还没有打卡记录")
            continue
        lines.append(f"- {label}:{v['count']} 次 / {v['distance_km']:.2f} km")
    lines.append(f"当前连续 {streak_now} 天,最长 {streak_longest} 天。稳住这个节奏喵")
    return "\n".join(lines)


def render_leaderboard(period_label: str, rows: list[dict], my_name: str = "") -> str:
    if not rows:
        return f"{period_label}排行:还没有人打卡,来当第一个喵"
    lines = [f"{period_label}排行榜"]
    for i, r in enumerate(rows, 1):
        suffix = " ← 我" if r["name"] == my_name else ""
        lines.append(f"{i}. {r['name']}:{r['distance_km']:.2f} km({r['count']} 次){suffix}")
    lines.append("想上榜就发运动截图,我给你们记着")
    return "\n".join(lines)


def render_streak(name: str, current: int, longest: int) -> str:
    if current == 0 and longest == 0:
        return f"{name} 还没有连续打卡记录,今天跑起来就是第 1 天喵"
    return f"{name}:当前连续 {current} 天,历史最长 {longest} 天。稳住,别让这段断掉"


def render_daily_summary(today_str: str, summary: dict, breaking: list[dict]) -> str:
    lines = [f"{today_str} 打卡汇总"]
    if summary["count"] == 0:
        lines.append("今天还没有人打卡,还有时间,发张运动截图就行喵")
    else:
        lines.append(f"已打卡 {summary['count']} 人 | 总里程 {summary['distance_km']:.2f} km")
        if summary["star"]:
            lines.append(
                f"今日之星:{summary['star']['name']}"
                f"({summary['star']['distance_km']:.2f} km),这脚感可以啊"
            )
    if breaking:
        names = "、".join(f"{b['name']}({b['streak']}天)" for b in breaking[:8])
        lines.append(f"连续打卡中、今天还没打卡:{names}——别在最后一步断档喵")
    return "\n".join(lines)


def render_monthly_summary(month_label: str, report: dict) -> str:
    lines = [f"{month_label} 月度小结"]
    if report["count"] == 0:
        lines.append("这个月还没有打卡记录,下个月从第一跑开始补上喵")
        return "\n".join(lines)
    lines.append(
        f"打卡 {report['count']} 人次 | 总里程 {report['distance_km']:.2f} km"
        f" | 参与 {report['active_members']} 人"
        f"(出勤率 {report['attendance_rate']:.0f}%)"
    )
    if report["top"]:
        lines.append("跑量榜:")
        for i, row in enumerate(report["top"], 1):
            lines.append(f"{i}. {row['name']}:{row['distance_km']:.2f} km({row['count']} 次)")
    if report["improved"]:
        lines.append("进步最大:")
        for i, row in enumerate(report["improved"], 1):
            if row["last_distance_km"] > 0:
                detail = (
                    f"上月 {row['last_distance_km']:.2f} → "
                    f"本月 {row['distance_km']:.2f} km"
                    f"(+{row['delta_km']:.2f})"
                )
            else:
                detail = f"本月首次参与,{row['distance_km']:.2f} km"
            lines.append(f"{i}. {row['name']}:{detail}")
    return "\n".join(lines)


def render_weekly_report(week_label: str, report: dict) -> str:
    lines = [f"{week_label} 周报"]
    if report["count"] == 0:
        lines.append("上周没有打卡记录,这周一起把节奏找回来喵")
    else:
        lines.append(f"总里程 {report['distance_km']:.2f} km | 打卡 {report['count']} 人次")
        if report["champion"]:
            lines.append(
                f"周冠军:{report['champion']['name']}"
                f"({report['champion']['distance_km']:.2f} km),这一周是你的"
            )
    return "\n".join(lines)


def render_runner_profile(name: str, profile: dict) -> str:
    lines = [f"{name} 的跑者档案"]
    lines.append(f"累计 {profile['total_count']} 次 / {profile['total_distance_km']:.2f} km")
    lines.append(f"本周 {profile['week_count']} 次 / {profile['week_distance_km']:.2f} km")
    lines.append(f"本月 {profile['month_count']} 次 / {profile['month_distance_km']:.2f} km")
    lines.append(f"连续 {profile['streak_current']} 天,最长 {profile['streak_longest']} 天")
    weeks = " / ".join(f"{w['distance_km']:.1f}" for w in profile["weeks"])
    lines.append(f"近四周每周:{weeks} km(旧到新)")
    lines.append(f"最长单次:{profile['longest_run_km']:.2f} km")
    lines.append("接下来想练什么,跟我说目标就行喵")
    return "\n".join(lines)
