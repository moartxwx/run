"""全局配置:从 .env / 环境变量加载,类型校验。"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # ---- 消息通道:wecom(企业微信)/ wechat(个人微信 WeChatFerry) ----
    channel: str = "wecom"

    # ---- 企业微信 ----
    wecom_corp_id: str = ""
    wecom_agent_id: str = ""
    wecom_secret: str = ""
    wecom_token: str = ""
    wecom_encoding_aes_key: str = ""
    wecom_api_base: str = "https://qyapi.weixin.qq.com"
    callback_path: str = "/wecom/callback"

    # ---- 个人微信(WeChatFerry) ----
    wechat_at_only: bool = True          # 群消息必须 @ 小号才响应
    wechat_room_ids: str = ""            # 群白名单,逗号分隔;空=所有群(仍需 @)
    wechat_allow_private: bool = True    # 是否响应单聊
    wechat_image_dir: str = "data/wechat_images"
    wechat_debug: bool = False
    wechat_name_cache_seconds: int = 600

    # ---- 微信 4.x 截图 OCR 通道(实验性 RPA) ----
    wechat4_group: str = ""              # 目标群名(需保持该群聊天窗口打开)
    wechat4_self_name: str = ""          # 机器人群昵称,用于识别 @
    wechat4_poll_seconds: float = 1.5    # 截图/OCR 轮询间隔
    wechat4_at_only: bool = True         # 群里文字命令必须 @机器人;图片不需要
    wechat4_dedup_seconds: int = 300     # 相同命令去重时间窗
    wechat4_image_dir: str = "data/wechat4_images"  # 截取的图片气泡保存目录
    wechat4_image_min_w: int = 100       # 图片气泡最小宽度(过滤头像 36px/表情 50px)
    wechat4_image_min_h: int = 100       # 图片气泡最小高度
    # 截图通道的图片气泡去重阈值:同一气泡两次裁剪可能差 5~8 位,过严会重复回复
    wechat4_image_dedup_hamming: int = 8
    # 窗口被最小化/隐藏时是否强制恢复。默认关:强行拉起窗口会抢焦点、导致微信卡顿;
    # 截图通道只需要窗口保持打开,可以被其他窗口遮挡(WGC 仍能截到)。
    wechat4_auto_restore: bool = False
    # 人类化操作:右击发送人头像 -> 选「@」 -> 输入 -> 发送;失败自动回退纯文本
    wechat4_human_ops: bool = True
    wechat4_menu_delay: float = 0.5      # 右击头像后等菜单弹出(过短会点到动画中的菜单)
    wechat4_chat_delay: float = 0.6      # 点会话后等聊天加载
    wechat4_mention_delay: float = 0.3   # 点「@」后等输入框插入
    wechat4_group_check_seconds: float = 15.0  # 当前聊天不是目标群时,多久重试切回

    # ---- 数据库 ----
    database_url: str = (
        "mysql+pymysql://root:password@127.0.0.1:3306/run_checkin?charset=utf8mb4"
    )
    auto_create_tables: bool = True

    # ---- LLM(OpenAI 兼容协议,默认 DeepSeek v4 flash) ----
    persona_file: str = "docs/哈基米.md"   # 聊天人设(相对项目根目录或绝对路径;为空则用内置提示词)
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model_text: str = "deepseek-v4-flash"
    llm_model_chat: str = ""  # 聊天模型;留空复用 LLM_MODEL_TEXT,理解力不够可换更强模型
    # 视觉模型可独立配置供应商(留空则复用上面的 LLM_API_KEY / LLM_BASE_URL)
    llm_model_vision: str = "deepseek-v4-flash"
    llm_vision_api_key: str = ""
    llm_vision_base_url: str = ""
    llm_timeout: float = 60.0

    # ---- 业务规则 ----
    timezone: str = "Asia/Shanghai"
    min_distance_km: float = 0.05
    max_distance_km: float = 200.0
    min_duration_min: float = 1.0
    max_duration_min: float = 2880.0
    min_pace_min_per_km: float = 0.5
    max_pace_min_per_km: float = 60.0
    walk_pace_min_per_km: float = 15.0
    llm_min_confidence: float = 0.5
    image_dedup_hamming: int = 5
    image_max_side: int = 1568
    image_dedup_lookback_days: int = 90
    backfill_max_days: int = 365

    # ---- 回复发送管线(参考 Diana「回复怎么发」,详见 docs/reference-diana-behavior.md) ----
    reply_allow_multi: bool = False          # 允许多条发送;关闭时所有回复合并成一条
    reply_split_by_newline: bool = False     # 换行分条:每行/每块单独发一条(需开启多条)
    reply_keep_paragraph_breaks: bool = True # 保留普通段落换行;关闭后普通文字换行合成一段
    reply_single_max_chars: int = 3500       # 单条回复上限(字符),<=0 不限
    # 每行一条正则;.env 里可用引号包裹多行。空行和 # 开头的行忽略
    reply_filter_regexes: str = ""           # 回复过滤:匹配到的内容发送前删掉
    reply_split_regexes: str = ""            # 分条规则:匹配位置另起一条(需开启多条)
    reply_segment_interval_ms: int = 1200    # 多条之间的最小发送间隔(毫秒)
    reply_typing_ms_per_char: int = 100      # 模拟打字速度(毫秒/字),约一秒十字
    reply_simulate_typing: bool = False      # 连发多条时按下一条的字数停顿
    send_max_attempts: int = 3               # 发送失败自动重试上限(含第一次)
    send_retry_backoff_ms: int = 500         # 两次发送尝试之间的间隔(毫秒)
    # 消息处理失败(LLM/数据库异常):整轮重试与兜底提示
    message_max_attempts: int = 3            # 处理重试上限(含第一次)
    message_retry_backoff_ms: int = 1000     # 两次处理尝试之间的间隔(毫秒)

    # ---- 群聊行为:触发 / 接话 / 随机复读(参考 Diana 第 1~3 节,默认全关) ----
    # 触发词:多个用空格、顿号、逗号、分号分隔;含空格的短语用双引号包住
    trigger_words: str = ""
    trigger_match: str = "smart"             # smart 智能 / strict 句首或句尾 / loose 出现即回
    # 接话:没被 @/触发词叫到时,是否主动插话(两条通道,任一达标就开口)
    chime_answer_questions: bool = False     # 回应提问:判断别人是不是在跟它说话
    chime_proactive_level: str = "off"       # 主动闲聊档位:off/rare/occasional/normal/active/eager 或 0~1
    chime_cooldown_seconds: int = 0          # 主动闲聊最短间隔(秒),0=不限
    chime_merge_wait_seconds: float = 3.0    # 合并判断:从这批最早一条起最多等多久
    chime_merge_max: int = 20                # 攒满这么多条立即判断
    chime_question_threshold: float = 0.6    # 回应提问通道的分数阈值
    chime_trigger_mode: str = "smart"        # smart 语义判断 / rule 只回应被叫消息 / normal 所有群文字直接回复
    chime_prompt_file: str = ""              # 两段可编辑提示词(## 回应提问 / ## 主动闲聊),留空用内置
    other_bot_ids: str = ""                  # 手动标记的机器人账号/群昵称,逗号分隔;它们的消息不处理
    # 随机复读:不同群友连续发送相同纯文字时,随机原样跟一句(不调用模型)
    repeat_enabled: bool = False
    repeat_min_participants: int = 3         # 参与人数
    repeat_probability_percent: int = 30     # 达到人数后每条新消息的复读概率
    repeat_cooldown_seconds: int = -1        # -1 同一轮只跟一次;0 不冷却;正数=最短间隔
    repeat_max_chars: int = 500              # 复读内容上限

    @property
    def chime_enabled(self) -> bool:
        """接话是否开启(语义判断模式下有通道开启;普通模式恒开;规则触发模式关)。"""
        mode = (self.chime_trigger_mode or "smart").strip().lower()
        if mode in ("rule", "规则触发", "规则"):
            return False
        if mode in ("normal", "普通模式", "普通"):
            return True
        level = (self.chime_proactive_level or "").strip().lower()
        if level in ("", "off", "false", "关", "关闭"):
            return self.chime_answer_questions
        try:
            float(level)  # 直接填 0~1 的阈值也算开启
            return True
        except ValueError:
            return self.chime_answer_questions or level in (
                "rare", "occasional", "normal", "active", "eager",
                "很少插话", "偶尔接话", "一般", "积极", "极积极参与",
            )

    @property
    def bot_needs_unaddressed(self) -> bool:
        """机器人是否需要看到未 @ 它的群消息(触发词/接话/复读任一开启)。"""
        return (
            bool((self.trigger_words or "").strip())
            or self.chime_enabled
            or self.repeat_enabled
        )

    # ---- 定时任务 ----
    scheduler_enabled: bool = True
    daily_report_time: str = "21:00"
    weekly_report_time: str = "09:00"
    report_group_chat_id: str = ""

    # ---- 服务 ----
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    log_file: str = "data/bot.log"  # 运行日志文件(相对项目根目录;留空只输出控制台)


settings = Settings()
