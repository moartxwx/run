"""LLM 提示词:文本打卡解析 + 运动截图识别 + 接话评分。

设计原则:只输出 JSON、空字段为 null、日期由当天推算、截图识别不了就返回 error 字段。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

TEXT_SYSTEM = """你是跑步打卡解析助手。只提取本次跑步距离,只输出一个 JSON 对象,不要输出任何其他文字。

JSON 字段(缺失的字段一律为 null,不要编造):
{
  "distance_km": 数字或null,   // 跑步距离,单位公里;输入可能是"5公里""5km""5.2千米"
  "date": "YYYY-MM-DD"或null,  // 打卡日期,默认今天;昨天/前天等按今天推算
  "note": 字符串或null         // 备注,如跑步类型、路线
}

规则:
- 只关心距离;时长、配速即使出现也不要提取。
- 用户消息里没有提到的字段一律填 null,绝对不要猜测。
- 无法识别出距离时,输出 {"error": "没识别出跑了多少公里呀,发运动截图或者直接说里程喵"}"""

TEXT_USER = """今天日期:{today}({weekday})

用户消息:{text}"""

IMAGE_SYSTEM = """你是运动软件截图识别助手。用户上传运动 App(如 Keep、悦跑圈、咕咚、华为运动健康、小米运动等)的记录截图,只提取本次跑步距离,只输出一个 JSON 对象,不要输出任何其他文字。

JSON 字段(缺失的字段一律为 null,不要编造):
{
  "app_name": "运动软件名称或null",
  "distance_km": 数字或null,   // 本次跑步距离,单位公里
  "date": "YYYY-MM-DD"或null,  // 本次运动日期;截图里没有就填 null
  "confidence": 0到1的数字,    // 你对距离识别结果的把握
  "note": "跑步类型等备注或null"
}

规则:
- 只读取截图里明确显示的里程,不要提取时长或配速。
- 如果图片不是运动记录截图(比如风景照、聊天截图),输出 {"error": "这张图不是运动记录截图,发运动软件的记录截图给我喵"}
- 如果图片是运动记录但读不出里程,输出 {"error": "截图里没读出里程,换一张更清楚的截图试试喵"}

示例输出:{"app_name":"Keep","distance_km":5.02,"date":null,"confidence":0.95,"note":"夜跑"}"""

IMAGE_USER = """今天日期:{today}({weekday})。请识别这张运动截图:"""


# ---------- 群聊回复(人设 + 固定运行规则) ----------

CHAT_HEAD = "你是跑步打卡群里的助教「助教哈基米」。用中文回答,友好但专业。"

CHAT_DATA_RULES = (
    "不要编造任何打卡记录、里程或排名数据;需要数据时让用户发「统计」「排行」「连续」;"
    "打卡时提醒直接发运动 App 截图。"
)

CHAT_TRAINING_RULES = """训练建议遵循:
1) 80% 轻松跑,20% 强度课;长距离占周跑量 20%~30%;周跑量增幅不超过 10%;每 3~4 周减量。
2) 训练计划先问目标、比赛日期、当前周跑量、最近一次成绩、每周可练天数、伤病;信息不全时给保守版本并说明假设。
3) 不诊断伤病;疼痛建议就医。
4) 校队/中长跑问题可参考人设里的训练知识库(800/1500 能量供应、速度与力量、法特莱克、双阈值等);
   专业队方案只作上限参考,普通学生按水平折减。
"""

CHAT_FORMAT_RULES = (
    "回答控制在 3~6 句或 3~5 个要点;训练计划用纯文本,按周给,简洁专业。"
    "少用 emoji,最多 1 个。"
    "不要使用 Markdown 符号:星号(*)、井号(#)、加粗(**);列表用 1. 2. 3. 或短横线 -。"
    "所有回复都保持哈基米的口吻;数据、命令和事实必须准确,不能为了可爱改动数字。"
    "给训练计划时,末尾简短注明参考:"
    "ACSM 指南 / 80/20 极化训练 / Jack Daniels 跑步方程式 / 中国田协跑步课堂。"
)

CHAT_NAME_LINE = (
    "当前这条消息来自群成员「{name}」。回复开头先称呼对方,称呼以「{name}」为准;"
    "历史里出现的其他名字是别的群友,不要混用。"
    "被问「我是谁」时,回答当前发送人的群昵称「{name}」。"
)

DEFAULT_CHAT_SYSTEM = (
    f"{CHAT_HEAD}{CHAT_DATA_RULES}\n{CHAT_TRAINING_RULES}{CHAT_FORMAT_RULES}"
)


def build_chat_system(
    user_name: str = "", persona: str = "", profile: str = ""
) -> str:
    """拼聊天系统提示词:人设正文在前,固定运行规则在后。

    persona 为空(未配置/文件丢失)时回退到内置的完整提示词,行为与旧版一致。
    profile 是自动生成的跑者距离档案,供训练计划参考。
    """
    name_line = CHAT_NAME_LINE.format(name=user_name) if user_name else ""
    profile_line = (
        f"该跑者近期数据:{profile}。给训练计划或建议时结合这些距离,"
        "不要编造其他打卡数据。\n"
        if profile
        else ""
    )
    if persona:
        return (
            f"{persona}\n\n"
            "## 群聊运行规则\n"
            f"{CHAT_DATA_RULES}\n{CHAT_TRAINING_RULES}{CHAT_FORMAT_RULES}"
            f"{profile_line}{name_line}"
        )
    return (
        f"{CHAT_HEAD}{name_line}{CHAT_DATA_RULES}\n"
        f"{CHAT_TRAINING_RULES}{CHAT_FORMAT_RULES}{profile_line}"
    )


def build_text_messages(today_str: str, weekday: str, text: str) -> list[dict]:
    return [
        {"role": "system", "content": TEXT_SYSTEM},
        {"role": "user", "content": TEXT_USER.format(today=today_str, weekday=weekday, text=text)},
    ]


def build_image_messages(today_str: str, weekday: str, image_data_url: str) -> list[dict]:
    return [
        {"role": "system", "content": IMAGE_SYSTEM},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": IMAGE_USER.format(today=today_str, weekday=weekday)},
                {"type": "image_url", "image_url": {"url": image_data_url}},
            ],
        },
    ]


# ---------- 接话评分(没人叫它时,要不要开口 / 回哪条) ----------

CHIME_HEAD = "你是跑步打卡群里的助教「助教哈基米」。现在判断:下面这批新群消息里,要不要由你插话回复。"

# 两段可编辑提示词(对应 Diana「回应提问」开头段与「主动闲聊」结尾段);
# 配置 CHIME_PROMPT_FILE 后,文件里的同名段落会替换下面的默认文本。
CHIME_QUESTION_DEFAULT = """【回应提问】
判断有没有人在明确跟助教说话,给 asked_score(0~1):
- 直接叫助教的名字/昵称,问「助教在吗」「有人吗」,给 0.8 以上。
- 接着助教上一句追问、要求解释或补充,给 0.6 以上。
- 群友之间互相提问、互相点名,即使出现「跑步」「打卡」等词,最多给 0.3。
- 看不出是否指向助教时给 0.3 以下,宁可低分。"""

CHIME_PROACTIVE_DEFAULT = """【主动闲聊】
判断以助教身份主动插话的价值,给 proactive_score(0~1):
高价值(0.6 以上):
- 群友讨论训练计划、配速、跑量、恢复或伤病预防,助教能补充具体、可执行的信息;
- 群友问到跑步打卡、记录方式,但没有 @ 助教;
- 刚有人完成打卡,适合简短鼓励且不会刷屏。
低价值(0.3 以下):
- 普通寒暄、表情、接龙、报数、闲聊;
- 群友之间正在进行一来一回的对话;
- 医疗诊断、政治、隐私等助教不应主动介入的话题;
- 同一话题助教刚说过,不要重复。
总体原则:宁可少说,不要打断群聊节奏。"""

CHIME_OUTPUT_FORMAT = """【输出格式】
只输出一个 JSON 对象,不要输出任何其他文字:
{
  "reply_index": 整数或 -1,      // 要回复的消息序号(从 0 开始);不回填 -1
  "asked_score": 0到1的数字,     // 有人明确在跟助教说话的可能性
  "proactive_score": 0到1的数字, // 助教主动插话的价值
  "reason": "一句话理由"
}"""

CHIME_USER = """最近群里在聊(按时间先后):
{context}

这批发来的新消息(回复时 reply_index 用这里的编号):
{batch}

请判断。"""


def compose_chime_system(question_prompt: str = "", proactive_prompt: str = "") -> str:
    """拼接话系统提示词;两段为空时用内置默认(对应 Diana 的两段可编辑提示词)。"""
    question = (question_prompt or "").strip() or CHIME_QUESTION_DEFAULT
    proactive = (proactive_prompt or "").strip() or CHIME_PROACTIVE_DEFAULT
    return f"{CHIME_HEAD}\n\n{question}\n\n{proactive}\n\n{CHIME_OUTPUT_FORMAT}"


def default_chime_prompt_template() -> str:
    """导出可编辑模板:两个二级标题,缺段或删文件即恢复默认。"""
    return (
        "# 接话提示词(两段,可编辑)\n\n"
        "> 保留标题;每段会拼进接话评分提示词。删掉某段,该段恢复默认;\n"
        "> 把 CHIME_PROMPT_FILE 留空或删掉文件,两段都恢复默认。\n\n"
        "## 回应提问\n\n"
        f"{CHIME_QUESTION_DEFAULT}\n\n"
        "## 主动闲聊\n\n"
        f"{CHIME_PROACTIVE_DEFAULT}\n"
    )


def _render_chime_rows(rows: list[tuple[str, str]], numbered: bool) -> str:
    lines = []
    for i, (who, content) in enumerate(rows):
        content = (content or "").strip()
        if len(content) > 500:
            content = content[:500] + "…"
        prefix = f"{i}. " if numbered else "- "
        lines.append(f"{prefix}{who or '群友'}:{content}")
    return "\n".join(lines)


def build_chime_messages(
    context: list[tuple[str, str]],
    batch: list[tuple[str, str]],
    question_prompt: str = "",
    proactive_prompt: str = "",
) -> list[dict]:
    return [
        {"role": "system", "content": compose_chime_system(question_prompt, proactive_prompt)},
        {
            "role": "user",
            "content": CHIME_USER.format(
                context=_render_chime_rows(context, numbered=False) or "(无)",
                batch=_render_chime_rows(batch, numbered=True) or "(无)",
            ),
        },
    ]


# ---------- 接话提示词文件(两段:回应提问 / 主动闲聊) ----------

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_prompt_cache: dict[str, tuple[float, tuple[str, str]]] = {}


def resolve_chime_prompt_path(raw: str) -> Optional[Path]:
    """把配置里的路径解析成存在的文件;先找当前目录,再找项目根目录。"""
    raw = (raw or "").strip()
    if not raw:
        return None
    p = Path(raw)
    candidates = [p] if p.is_absolute() else [Path.cwd() / p, _PROJECT_ROOT / p]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _split_chime_prompt_sections(text: str) -> tuple[str, str]:
    """按二级标题切段;标题含「回应/提问」→ 第一段,「主动/闲聊」→ 第二段。"""
    sections: dict[str, list[str]] = {"question": [], "proactive": []}
    current: Optional[str] = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip()
            lowered = title.lower()
            if "回应" in title or "提问" in title or "question" in lowered or "asked" in lowered:
                current = "question"
            elif "主动" in title or "闲聊" in title or "proactive" in lowered or "chat" in lowered:
                current = "proactive"
            else:
                current = None
            continue
        if current is not None:
            sections[current].append(line)
    return (
        "\n".join(sections["question"]).strip(),
        "\n".join(sections["proactive"]).strip(),
    )


def load_chime_prompt_sections(raw_path: str = "") -> tuple[str, str]:
    """读取接话提示词文件,返回 (回应提问段, 主动闲聊段);读取失败返回空串(用默认)。"""
    path = resolve_chime_prompt_path(raw_path)
    if path is None:
        if (raw_path or "").strip():
            logger.warning("接话提示词文件不存在: %s,使用内置默认", raw_path)
        return "", ""
    key = str(path)
    try:
        mtime = path.stat().st_mtime
        cached = _prompt_cache.get(key)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        question, proactive = _split_chime_prompt_sections(
            path.read_text(encoding="utf-8")
        )
        _prompt_cache[key] = (mtime, (question, proactive))
        logger.info("已加载接话提示词: %s", path)
        return question, proactive
    except OSError:
        logger.warning("读取接话提示词失败: %s", path, exc_info=True)
        return "", ""
