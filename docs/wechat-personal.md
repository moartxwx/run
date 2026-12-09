# 个人微信小号模式(WeChatFerry)

> ⚠️ 重要:个人微信没有官方机器人 API。本模式通过 WeChatFerry(wcferry)对 PC 微信客户端进行本地注入,属于非官方方案,违反微信使用条款,**存在账号被限制或封禁的风险**。请使用小号、只服务熟人小群、保持低频,不要群发或营销。风险自担。

适用场景:跑步打卡群是**普通个人微信群**(企业微信应用无法加入)。

## 1. 前置条件

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11(本模式仅支持 Windows) |
| 微信 | 安装 **wcferry 对应版本**的 PC 微信,并**关闭自动更新**。WeChatFerry 仅支持微信 3.9.12.x,**不支持微信 4.x**;已确认 wcferry 39.5.x 对应 3.9.12.51。若版本不匹配,wcf 启动日志会提示"支持版本/当前版本",按提示安装精确版本 |
| 账号 | 小号已在 PC 微信登录,且已加入跑步群;运行期间电脑不关机/不休眠。注意微信 PC 端同一时间只登录一个账号,该电脑需专用小号(主号可在手机使用) |
| Python | 3.12(与主项目一致) |
| 数据库/LLM | 与 README 相同(MySQL 或本地 SQLite;LLM 默认 deepseek-v4-flash) |

## 2. 安装

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-wechat.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

> `requirements-wechat.txt` = 基础依赖 + `wcferry`。若已装过基础依赖,只需:
> `pip install wcferry -i https://pypi.tuna.tsinghua.edu.cn/simple`

## 3. 配置 .env

```ini
CHANNEL=wechat
# 企业微信的 WECOM_* 可以留空(本模式不使用)
WECHAT_AT_ONLY=true
WECHAT_ROOM_IDS=
WECHAT_ALLOW_PRIVATE=true
WECHAT_IMAGE_DIR=data/wechat_images
WECHAT_DEBUG=false
```

`WECHAT_ROOM_IDS` 建议先用空值跑通,拿到群 roomid 后再填白名单(见 §5)。

## 4. 启动

```bash
set PYTHONPATH=src
python -m run_bot.main
```

或双击 `start.bat`(首次会安装基础依赖;个人微信依赖请先按 §2 安装)。

启动流程:

1. wcferry 注入 PC 微信(首次可能弹出登录/确认,按提示操作);
2. 日志出现 `个人微信监听已启动 self=wxid_xxx at_only=True rooms=全部`;
3. 常驻运行。掉线/微信退出后需重启本服务。

健康检查:`http://127.0.0.1:8000/health` 返回 `{"status":"ok","channel":"wechat"}`。

## 5. 在群里使用

1. 群里 **@小号** 发送消息(默认只有 @ 才响应);
2. 首次可发「帮助」确认链路;
3. 查看服务日志中 `chat=xxxxx@chatroom`,把它填入 `.env` 的 `WECHAT_ROOM_IDS`(逗号分隔多个群),重启生效——可避免小号在其他群被误触发。

> 若不填白名单,小号在所有群被 @ 都会响应;私聊是否响应由 `WECHAT_ALLOW_PRIVATE` 控制。

## 6. 命令

与企业微信模式完全一致:

- `打卡 5公里 30分钟`、`打卡 昨天 5公里`
- 直接发送运动 App 截图
- `统计` / `排行`(`本月`/`上周`/`总`)/ `连续` / `帮助`

业务数据、去重与统计逻辑不分通道:同一 msg_id 只处理一次;同一张截图只算一次(dHash)。

## 7. 常见问题

| 现象 | 排查 |
|---|---|
| `ModuleNotFoundError: No module named 'wcferry'` | 按 §2 安装 `requirements-wechat.txt` |
| 启动报"开启微信消息接收失败" | 微信未登录、版本与 wcferry 不匹配,或注入被拦截;装对应版本并关闭自动更新 |
| 群里 @ 小号没反应 | 确认 `WECHAT_AT_ONLY`、群是否在白名单、日志是否收到 `type=text`;部分版本需先打开群窗口 |
| 回复发送失败(status 非 0) | 小号被限制发言、群已解散/被移出;查看日志 |
| 成员显示成 wxid | 群名片/通讯录缓存未命中,稍后重试;可用 `WECHAT_NAME_CACHE_SECONDS` 调整缓存 |
| 截图识别失败 | 微信图片路径为空时自动按 msgid 下载;仍失败请重发清晰截图或改用文字 |
| 电脑重启后失效 | 本模式无常驻服务保障,需重新启动服务并确认微信登录 |
| 担心封号 | 用小号;不要群发/营销/高频;不要同时使用其他微信自动化工具 |

## 8. 切换回企业微信

把 `.env` 的 `CHANNEL=wecom`,填写 `WECOM_*`,然后按 [deploy.md](deploy.md) 配置回调即可。两套通道共用业务代码与数据库,历史打卡数据不丢。

## 9. 技术实现位置

| 文件 | 说明 |
|---|---|
| [src/run_bot/channel/base.py](../src/run_bot/channel/base.py) | `IncomingMessage` / `Channel` 接口 |
| [src/run_bot/channel/wechat.py](../src/run_bot/channel/wechat.py) | wcferry 适配器:轮询、@ 过滤、白名单、图片路径 |
| [src/run_bot/channel/wecom.py](../src/run_bot/channel/wecom.py) | 企业微信适配器 |
| [tests/test_channel_wechat.py](../tests/test_channel_wechat.py) | 用 FakeWcf/FakeWxMsg 做离线单测 |
