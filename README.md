# 🏃 跑步打卡机器人

在微信群里发送运动 App 截图,自动识别并**只记录距离**,支持个人统计、群排行榜、连续打卡、跑者档案、每日汇总与周报。企业微信/个人微信群里需要 @机器人;微信 4.x 截图通道可以直接发图。

- 技术栈:Python 3.12 · FastAPI · SQLAlchemy(MySQL / SQLite)· 通道可插拔 · OpenAI 兼容 LLM(默认 **deepseek-v4-flash**)
- 人设与训练知识:[docs/哈基米.md](docs/哈基米.md) | 设计文档:[docs/design.md](docs/design.md) | 企业微信部署:[docs/deploy.md](docs/deploy.md) | 个人微信小号:[docs/wechat-personal.md](docs/wechat-personal.md)

## 三种接入方式

| 通道 | 适用场景 | 说明 |
|---|---|---|
| **企业微信**(默认,`CHANNEL=wecom`) | 企业/组织内部的跑步群 | 官方 API、稳定合规,通过回调接入;群内需 @机器人 |
| **微信 4.x 截图**(`CHANNEL=wechat4`) | 普通个人微信群,PC 微信 4.x | 截图 + OCR + 模拟键鼠,实验性;无需注入客户端,但依赖窗口/布局/分辨率,属于非官方自动化 |
| **个人微信小号**(`CHANNEL=wechat`) | 普通个人微信群,PC 微信 3.9.12.x | WeChatFerry 本机注入,免费但**非官方、有封号风险**,仅限小号使用 |

业务逻辑、数据库、统计与去重完全共用,改 `.env` 的 `CHANNEL` 即可切换。

## 功能

| 命令/消息 | 说明 |
|---|---|
| 发送运动 App 截图 | 识别并**只记录距离**(不记时长/配速),附本周距离分析;`wechat4` 直接发图,`wecom`/`wechat` 群内需 @机器人 |
| `修改 6公里` | 修正当天最后一条的距离 |
| `删除` / `删除 昨天` | 删除当天/昨天最后一条 |
| `统计` | 个人累计 / 本周 / 本月距离 + 连续天数 |
| `排行` `排行 本月` `排行 上月` `排行 总` | 群距离排行榜 |
| `连续` | 当前连续打卡天数、历史最长 |
| `档案` | 跑者档案:累计/本周/本月、连续、近四周跑量、最长单次 |
| `月报` `月报 上月` | 月度小结:人次、总里程、出勤率、跑量榜、进步最大 |
| `帮助` | 命令说明 |
| `@机器人 随便聊/问训练` | 按 [docs/哈基米.md](docs/哈基米.md) 的人设回复,训练计划结合跑者档案 |
| 定时(默认 21:00 / 周一 09:00) | 每日汇总、周报、连续打卡中断提醒 |

规则:同一天可多次打卡(分别记录);同一张截图只算一次(dHash 感知去重);非运动截图不回复;企业微信回调重试自动幂等。

> 群聊里命令默认需要 @机器人;`wechat4` 可通过 `TRIGGER_WORDS` 增加触发词。私聊直接发命令即可。

### 记录员增强

- **只记距离**:打卡只记录距离,不记时长/配速;回执附本周距离、周增幅/休息日等简短分析。
- **跑者档案**:`档案` 自动汇总累计/本周/本月、连续天数、近四周跑量、最长单次;训练计划会带上这份档案。
- **非运动图忽略**:发来的图片不是运动记录截图时直接忽略,不回复。
- **去重**:发送人 + 文本在时间窗内只处理一次,与聊天滚动位置无关;`wechat4` 通道还会用**头像直方图**区分同名/OCR 读错的发送人(`6` 与 `671` 不会被合并)。
- **事件日志**:每条消息为什么记了/没记(低置信度、重复图、代打卡、解析失败、发送失败)都写入 `message_events`。
- **异常提醒**:低置信度会说明把握程度并提示重发;代打卡会明确指出这张图已被谁记录。
- **修改留痕**:`修改`/`删除` 会写 `checkin_audits`,保留原值、新值和原始指令,删记录也不丢。
- **代打卡检测**:同一张截图换个发送人再发,只认第一个记录的人并明确拦下。
- **月度小结**:`月报` / `月报 上月`。

查看日志:

```bash
python scripts/show_recorder_log.py
python scripts/show_recorder_log.py --events 50 --audits 20
```

### 回复发送管线(可选)

参考 [docs/reference-diana-behavior.md](docs/reference-diana-behavior.md)「回复怎么发」实现,默认行为不变(合并成一条发送),在 `.env` 中按需开启:

| 变量 | 默认 | 作用 |
|---|---|---|
| `REPLY_ALLOW_MULTI` | false | 允许多条发送;开启后回复可拆成几条消息 |
| `REPLY_SPLIT_BY_NEWLINE` | false | 换行分条:普通文本每行一条,列表/表格/代码块不拆,超过 3 条时整条不拆 |
| `REPLY_KEEP_PARAGRAPH_BREAKS` | true | 关闭后普通文字换行合成一段 |
| `REPLY_SINGLE_MAX_CHARS` | 3500 | 单条回复上限,超长截断/切块 |
| `REPLY_FILTER_REGEXES` | 空 | 回复过滤正则,每行一条,整条删光就不发 |
| `REPLY_SPLIT_REGEXES` | 空 | 分条正则,匹配位置另起一条 |
| `REPLY_SEGMENT_INTERVAL_MS` | 1200 | 多条之间的最小发送间隔 |
| `REPLY_SIMULATE_TYPING` | false | 模拟打字延时(按字数停顿) |
| `SEND_MAX_ATTEMPTS` | 3 | 发送失败自动重试次数(含第一次) |
| `MESSAGE_MAX_ATTEMPTS` / `MESSAGE_RETRY_BACKOFF_MS` | 3 / 1000 | 消息处理失败整轮重试;用尽后释放幂等标记并回复兜底提示 |

> 发送重试对 `wecom` / `wechat` 通道生效;`wechat4` 为截图 RPA 通道,发送是排队异步执行的,重试只能覆盖入队失败。

### 群聊触发 / 接话 / 随机复读(可选)

参考 [docs/reference-diana-behavior.md](docs/reference-diana-behavior.md) 第 1~3 节实现,默认全关,在 `.env` 中按需开启:

| 变量 | 默认 | 作用 |
|---|---|---|
| `TRIGGER_WORDS` | 空 | 触发词,空格/顿号/逗号/分号分隔;含空格的短语用双引号包住 |
| `TRIGGER_MATCH` | smart | smart 智能(排除「这名字」类引述)/ strict 句首或句尾 / loose 出现即回 |
| `CHIME_ANSWER_QUESTIONS` | false | 回应提问:没 @ 时判断别人是不是在跟它说话 |
| `CHIME_PROACTIVE_LEVEL` | off | 主动闲聊档位 off ~ eager(阈值 0.90~0.18),也可直接填 0~1 |
| `CHIME_COOLDOWN_SECONDS` | 0 | 主动闲聊最短间隔(秒) |
| `CHIME_MERGE_WAIT_SECONDS` / `CHIME_MERGE_MAX` | 3 / 20 | 合并判断:从最早一条起等 3 秒或攒满 20 条后一次评分 |
| `CHIME_TRIGGER_MODE` | smart | smart 语义判断 / rule 只回应 @ 或触发词 / normal 群里所有文字都直接回复 |
| `CHIME_PROMPT_FILE` | 空 | 两段可编辑提示词文件(`## 回应提问` / `## 主动闲聊`),留空用内置 |
| `OTHER_BOT_IDS` | 空 | 手动标记的其他机器人账号/群昵称,它们的消息不触发命令/复读/接话 |
| `REPEAT_ENABLED` | false | 随机复读:不同群友连发相同纯文字时随机原样跟一句 |
| `REPEAT_MIN_PARTICIPANTS` / `REPEAT_PROBABILITY_PERCENT` | 3 / 30 | 参与人数 / 复读概率(%) |
| `REPEAT_COOLDOWN_SECONDS` | -1 | -1 同一轮只跟一次;0 不冷却;正数=最短间隔(秒) |

接话提示词可导出/预览:

```bash
python scripts/show_chime_prompt.py --write-default docs/chime-prompt.md   # 导出可编辑模板
python scripts/show_chime_prompt.py                                        # 预览实际发给模型的内容
```

> 开启任一项后,`wechat4` 截图通道会同时解析群里未 @ 的文字消息(OCR 负载略增);
> `wecom` 回调只能收到 @ 消息,触发词/接话/复读在该通道基本不生效。
> 引用消息:`wechat`(wcferry)与带 `Quote` 字段的企业微信回调可识别,`wechat4` 截图通道无法可靠识别。

### 人设与训练知识库

- 所有用户可见回复(聊天、帮助、统计、排行、报错、定时汇总)统一使用哈基米的口吻。
- 人设、说话方式和训练知识在 [docs/哈基米.md](docs/哈基米.md):包含 800/1500 能量供应、
  速度与力量、法特莱克、挪威双阈值、高原与水中跑等队里 paper 文献要点。
- 文献整理与出处见 [docs/training-references.md](docs/training-references.md);专业队方案只作上限参考。

### 微信 4.x 人类化回复(可选)

`CHANNEL=wechat4` 时默认开启 `WECHAT4_HUMAN_OPS=true`:回复不再直接粘贴「@名字」,
而是全屏识别微信窗口 → 定位发送人头像 → 右击头像 → 选「@」→ 输入正文 → 回车。
发送前会用**昵称 + 头像直方图**核对目标:同名或 OCR 读错时不会 @ 错人;认不出头像/菜单才回退纯文本。

> 如果觉得回复慢,在 `.env` 设 `WECHAT4_HUMAN_OPS=false`:改为直接发送「@名字 内容」纯文本,
> 省掉头像定位、右键菜单、输入框等多轮 OCR,通常快 3~5 秒;代价是对方收不到真正的 @ 通知。

### 微信 4.x 截图通道配置

```ini
CHANNEL=wechat4
WECHAT4_GROUP=你的跑步群
WECHAT4_SELF_NAME=助教哈基米
WECHAT4_AT_ONLY=true
WECHAT4_HUMAN_OPS=true
# 同一图片气泡两次裁剪的 dHash 容忍度(1~64);太小会把一张图回两次
WECHAT4_IMAGE_DEDUP_HAMMING=8
# 窗口最小化/隐藏时是否强制恢复;默认 false,避免抢焦点导致微信卡顿
WECHAT4_AUTO_RESTORE=false
```

```bash
pip install -r requirements-wechat4.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

运行期间保持 PC 微信登录、目标群聊天窗口打开。截图通道使用常驻的 Windows Graphics Capture,
窗口被其他窗口遮挡也可以;但**不要最小化或隐藏到托盘**——默认不会强行拉起窗口(抢焦点会让微信卡顿),
只在日志里提示。确实需要自动恢复时设 `WECHAT4_AUTO_RESTORE=true`。群消息默认必须 @机器人(或 `TRIGGER_WORDS`),
图片打卡不需要 @。

先用演示脚本在**自己的终端**里验证(默认干跑,不发送):

```bash
python scripts/human_ops_demo.py --group 江财田径队 --probe
python scripts/human_ops_demo.py --group 江财田径队 --sender 张三 --text "收到啦"
# 确认输入框内容无误后,加 --send 真正发送
```

## 快速开始(本地)

> 以下按默认的企业微信通道说明。微信 4.x 截图通道见上方的配置;WeChatFerry 小号模式见 [docs/wechat-personal.md](docs/wechat-personal.md)。

### 1. 环境准备

- Python 3.12+
- MySQL 8.x(仅用于本地跑通可换 SQLite,见下方说明)

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 仅 WeChatFerry 小号模式需要:
# pip install -r requirements-wechat.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
# 仅微信 4.x 截图通道需要:
# pip install -r requirements-wechat4.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 2. 配置

```bash
copy .env.example .env
```

编辑 `.env`,至少填写:

| 变量 | 获取位置 |
|---|---|
| `CHANNEL` | `wecom`(企业微信,默认)、`wechat4`(微信 4.x 截图)或 `wechat`(个人微信小号) |
| `WECOM_CORP_ID` | 企业微信管理后台 → 我的企业 → 企业信息(底部) |
| `WECOM_AGENT_ID` / `WECOM_SECRET` | 应用管理 → 自建应用 → 应用详情 |
| `WECOM_TOKEN` / `WECOM_ENCODING_AES_KEY` | 应用详情 → 接收消息 → API 接收消息(自己随机生成) |
| `LLM_API_KEY` | DeepSeek 开放平台,或任意 OpenAI 兼容供应商 |
| `PERSONA_FILE` | 聊天人设文件,默认 `docs/哈基米.md`(留空则用内置提示词) |
| `DATABASE_URL` | MySQL 连接串 |

创建数据库:

```sql
CREATE DATABASE run_checkin DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'runbot'@'localhost' IDENTIFIED BY '你的密码';
GRANT ALL PRIVILEGES ON run_checkin.* TO 'runbot'@'localhost';
FLUSH PRIVILEGES;
```

> 没有 MySQL 想先跑通?把 `DATABASE_URL=sqlite+pysqlite:///./data/run.db` 即可(代码会自动创建 `data` 目录、库文件和 WAL)。生产仍建议 MySQL。

### 3. 加密自检(可选但推荐)

```bash
python scripts/crypto_selftest.py
```

输出 `[OK]` 说明加解密实现正确、`.env` 的 Token/AESKey 与后台一致。此项不依赖公网。

### 4. 启动

```bash
set PYTHONPATH=src
python -m run_bot.main
```

或双击 `start.bat`(自动建 venv、装依赖、启动)。

服务默认监听 `http://127.0.0.1:8000`,健康检查 `GET /health`,回调地址 `/wecom/callback`。

### 5. 本地模拟回调(不需要公网)

```bash
# GET 握手验证
python scripts/simulate_wecom.py --verify

# 模拟一条群消息(截图打卡需要真实图片,这里用「统计」验证链路;
# 企业微信发送回复需要真实应用凭据)
python scripts/simulate_wecom.py --text "统计" --user zhangsan --chat wrTESTGROUP
```

### 6. 接入真实企业微信

公网回调、可信 IP、应用入群等步骤见 **[docs/deploy.md](docs/deploy.md)**。

## 项目结构

```
src/run_bot/
├── config.py              # 配置(.env)
├── main.py                # 应用入口(按 CHANNEL 组装通道、日志落盘)
├── channel/               # base 协议 + wecom + wechat(WeChatFerry)
│                          # + wechat4(截图 OCR) + wechat4_human(拟人 @)
├── wecom/                 # 企业微信:加解密、消息模型、API 客户端、回调路由
├── llm/                   # LLM:客户端、提示词(含接话评分)、结果校验(防幻觉)
├── core/                  # 数据库、模型、打卡业务、统计、截图/头像哈希
└── bot/                   # 命令路由、幂等、回复文案、发送管线、触发/接话/复读、定时任务
tests/                     # pytest 单测(SQLite 内存库,不依赖网络/微信)
scripts/                   # 自检、模拟回调、截图/解析诊断、提示词预览
docs/                      # 设计、部署、人设与训练知识、Diana 行为参考、个人微信手册
```

## 测试

```bash
.venv\Scripts\python -m pytest -q
```

覆盖:加解密双向往返、**与独立实现 wechatpy 的互操作**、回调协议、LLM 结果校验、dHash/头像直方图、多次打卡/幂等、命令路由、**三种通道的消息映射与 @/白名单过滤**、发送管线、触发/接话/随机复读、SQLite 连接池与轻量迁移、消息重试兜底、定时任务跳过私聊虚拟群、统计与 streak 算法(当前 **209 个用例**,SQLite 内存库,不依赖网络/MySQL/微信客户端)。

互操作测试需要额外装开发依赖(可选):

```bash
pip install -r requirements-dev.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

## 日志与操作记录

- 运行日志:控制台 + `data/bot.log`(5MB 轮转,保留 3 份),记录收消息、发送、超时、异常等。
- 消息事件:数据库 `message_events`(为什么记/没记、发送失败原因等)与 `processed_msgs`(幂等)。
- 查看事件与修改留痕:

```bash
python scripts/show_recorder_log.py
python scripts/show_recorder_log.py --events 50 --audits 20
```

## 常见问题

| 问题 | 处理 |
|---|---|
| 后台保存回调配置提示校验失败 | 先跑 `python scripts/crypto_selftest.py`;确认 Token/AESKey/CorpId 三项与后台完全一致,回调 URL 可公网访问 |
| 群里 @机器人 没反应 | 查看服务日志是否收到消息;确认应用已加入该群、成员在应用可见范围内 |
| 回复发送失败(errmsg 含 ip) | 将出口 IP 加入应用「企业可信 IP」 |
| 截图识别失败 | 若默认模型不支持图片输入,在 `.env` 配置 `LLM_MODEL_VISION` + `LLM_VISION_BASE_URL` + `LLM_VISION_API_KEY` 指向视觉模型 |
| 打卡数据识别错了 | 用 `修改 6公里` 改当天最后一条,或用 `删除` / `删除 昨天` 删除;截图尽量只截带里程的那一屏 |
| 想用普通个人微信群 | 微信 4.x 用 `CHANNEL=wechat4`(截图 OCR,见上方配置);微信 3.9.12.x 可用 `CHANNEL=wechat`,按 [docs/wechat-personal.md](docs/wechat-personal.md) 配置 WeChatFerry(小号、有封号风险) |
| 微信 4.x 没反应/回复慢 | 看 `data/bot.log`;保持微信登录、目标群窗口打开;群内需 @机器人或配置 `TRIGGER_WORDS`;想更快可设 `WECHAT4_HUMAN_OPS=false` |

## 安全说明

- 密钥只放在 `.env`(已在 `.gitignore` 排除),不要提交仓库;
- 企业微信回调强制验签 + AES 解密 + corp_id 校验,伪造请求返回 403;
- 所有消息按 msg_id 幂等,平台重投不会重复打卡;
- 个人微信模式(WeChatFerry)与微信 4.x 截图通道都是非官方自动化,存在账号被限制/封禁的风险,仅建议小号使用,并保持低频、只服务熟人小群。
