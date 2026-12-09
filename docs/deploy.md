# 部署手册

本手册覆盖:企业微信后台配置、MySQL 安装、本地开发、内网穿透、云服务器上线。

## 1. 企业微信后台配置

> 全部操作在 [企业微信管理后台](https://work.weixin.qq.com/) 完成,你需有管理员权限。

### 1.1 创建自建应用

1. 「应用管理」→「应用」→「自建」→「创建应用」;
2. 填写名称(如"跑步打卡机器人")、logo、可见范围(选择跑步群成员);
3. 创建后进入应用详情,记录 **AgentId** 与 **Secret**(Secret 需点击"查看"发送到企业微信里);
4. 「我的企业」→「企业信息」最底部记录 **企业 ID(CorpID)**。

对应 `.env` 的 `WECOM_AGENT_ID`、`WECOM_SECRET`、`WECOM_CORP_ID`。

### 1.2 配置接收消息(回调)

应用详情 →「接收消息」→「设置 API 接收」:

| 字段 | 填写 |
|---|---|
| URL | `https://你的域名/wecom/callback`(本地开发见 §3) |
| Token | 随机生成,如 32 位字母数字 |
| EncodingAESKey | 点击"随机获取"(43 位) |
| 消息加解密方式 | **安全模式** |

Token 与 EncodingAESKey 填入 `.env` 的 `WECOM_TOKEN`、`WECOM_ENCODING_AES_KEY`。

> 保存时企业微信会立刻发起 GET 验证:服务必须已在运行且 URL 公网可达。验证原理:机器人解密 `echostr` 后原样返回。
> 保存前可先本地自检:`python scripts/crypto_selftest.py`。

### 1.3 企业可信 IP

应用详情 →「企业可信 IP」→ 添加服务器**出口公网 IP**。

> 不配置的话,调用发消息/查成员等 API 会报 60020(not allow to access from your ip)。
> 内网穿透方案填穿透服务的出口 IP 或按提示处理。

### 1.4 权限

- 「通讯录」→ 成员信息读取(用于把 userid 显示成姓名,可选,失败时退回显示 userid);
- 发送消息为自建应用默认权限,无需额外申请;
- 应用详情 →「功能设置」中开启**可被添加到群聊 / 允许成员在群里使用应用**(不同版本名称略有差异)。此项必须开启,否则机器人无法进群、也收不到群消息回调。

### 1.5 把应用加入群

在企业微信客户端打开跑步群 → 群设置 → 群机器人/应用 → 添加"跑步打卡机器人"。
之后群里 **@机器人** 即可对话。

> 群消息回调需要应用在群里且消息中 **@应用**;首次收到群消息后,机器人会记录群 chatid,定时汇总才能推送。
> 群内回复使用回调中的 chatid + 应用消息接口(message/send),需要应用在该群中。

## 2. MySQL 安装(Windows 本地)

1. 下载 [MySQL Community Server](https://dev.mysql.com/downloads/mysql/) 8.x 的 ZIP 或 MSI 安装;
2. 安装时设置 root 密码,字符集选 utf8mb4;
3. 命令行初始化数据库:

```sql
CREATE DATABASE run_checkin DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'runbot'@'localhost' IDENTIFIED BY '强密码';
GRANT ALL PRIVILEGES ON run_checkin.* TO 'runbot'@'localhost';
FLUSH PRIVILEGES;
```

4. `.env`:

```
DATABASE_URL=mysql+pymysql://runbot:强密码@127.0.0.1:3306/run_checkin?charset=utf8mb4
```

应用启动时自动建表(`AUTO_CREATE_TABLES=true`),无需手动执行 DDL。

> 快速试跑可用 SQLite:`DATABASE_URL=sqlite+pysqlite:///./data/run.db`,并先 `mkdir data`。

## 3. 本地开发运行

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
copy .env.example .env    # 填写 WECOM_*/LLM_API_KEY/DATABASE_URL
python scripts/crypto_selftest.py
set PYTHONPATH=src
python -m run_bot.main
```

本地无公网时,**不需要**企业微信能访问回调,也能验证大部分链路:

- `scripts/crypto_selftest.py`:加密实现正确性;
- `scripts/simulate_wecom.py`:自己加密构造回调打本机,覆盖 验签→解密→路由→LLM→入库;
- 唯一无法本地模拟的是"真实发消息"和"真实下载图片素材"(需要应用凭据与 media_id)。

## 4. 个人微信小号模式(普通个人微信群)

若打卡群是普通个人微信群(企业微信应用无法加入),使用 WeChatFerry 通道:

1. `.env` 设置 `CHANNEL=wechat`,并配置 `WECHAT_*`(详见 [wechat-personal.md](wechat-personal.md));
2. 本机安装 `requirements-wechat.txt`,并安装与 wcferry 匹配的 PC 微信版本(关闭自动更新);
3. 小号登录 PC 微信并加入跑步群,启动服务;群内 **@小号** 使用。

> 该模式仅支持 Windows,非官方方案,存在封号风险,务必使用小号并保持低频。
> 本节的公网回调/可信 IP 配置仅适用于企业微信模式。

## 5. 内网穿透(零成本上线)

适合家里常开的 Windows 电脑。

1. 启动服务(`python -m run_bot.main`,监听 127.0.0.1:8000);
2. 用 [cpolar](https://www.cpolar.com/) 或 ngrok:

```bash
cpolar http 8000
# 或 ngrok http 8000
```

3. 把分配的公网 URL + `/wecom/callback` 填到企业微信「接收消息」URL,保存验证;
4. 免费版注意:
   - 每次重启地址会变 → 需重新填回调 URL;
   - 请求超时较长 → 不影响(回调已做 5 秒内 ack);
   - 可信 IP 按穿透服务要求配置。

## 6. 云服务器上线(推荐)

### 6.1 准备

- 轻量云服务器(Linux,1C2G 足够)+ 域名(可选,备案要求取决于服务商)+ HTTPS 证书(企业微信回调建议 https);
- 安装 Python 3.12、MySQL,创建库(同 §2);
- 将代码上传服务器,建立 venv 并安装依赖。

### 6.2 常驻运行(Linux systemd)

`/etc/systemd/system/runbot.service`:

```ini
[Unit]
Description=Run Check-in Bot
After=network.target mysql.service

[Service]
Type=simple
User=runbot
WorkingDirectory=/opt/runbot
Environment=PYTHONPATH=src
ExecStart=/opt/runbot/.venv/bin/python -m run_bot.main
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now runbot
sudo journalctl -u runbot -f    # 看日志
```

### 6.3 Windows 服务器(NSSM)

```bat
nssm install RunBot "D:\run\.venv\Scripts\python.exe" "-m run_bot.main"
nssm set RunBot AppDirectory D:\run
nssm set RunBot AppEnvironmentExtra PYTHONPATH=src
nssm start RunBot
```

### 6.4 反向代理(nginx + HTTPS)

```nginx
server {
    listen 443 ssl;
    server_name bot.example.com;

    ssl_certificate     /etc/nginx/cert/bot.pem;
    ssl_certificate_key /etc/nginx/cert/bot.key;

    location /wecom/callback {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

回调 URL 填 `https://bot.example.com/wecom/callback`。

### 6.5 上线检查清单

- [ ] `scripts/crypto_selftest.py` 通过
- [ ] 企业微信后台保存回调 URL 成功(✅ 验证通过)
- [ ] 服务器出口 IP 已加入「企业可信 IP」
- [ ] 应用已加入跑步群,群内 @机器人 打卡成功
- [ ] `统计`/`排行`/`连续` 命令回复正常
- [ ] 发送一张运动截图,识别并入库成功
- [ ] 次日检查 21:00 汇总是否推送(或临时调早 `DAILY_REPORT_TIME` 测试)
- [ ] 日志中无连续报错;journalctl / 日志文件已定期清理

## 7. 升级与回滚

1. 备份数据库:`mysqldump -u runbot -p run_checkin > backup_$(date +%F).sql`;
2. 拉取新代码 → `pip install -r requirements.txt` → 重启服务;
3. 表结构变更由 SQLAlchemy `create_all` 处理(仅新增表/索引,不删列);涉及改列时需手工迁移;
4. 回滚:切回旧代码 + 恢复备份。

## 8. 运维要点

| 项 | 建议 |
|---|---|
| 日志 | 默认输出 stdout,由 systemd/NSSM 收集;关注 `WARNING` 以上 |
| 备份 | 每日 mysqldump,保留 7 天 |
| 磁盘 | 本服务不落盘保存截图(仅存 dHash),占用极小 |
| 限流 | 若 LLM 供应商限流,错误会以友好提示返回并记日志,不影响服务 |
| 密钥轮换 | 企业微信后台重置 Secret 后同步更新 .env 并重启 |
