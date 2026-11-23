# 手机控电脑：A（飞书机器人）+ B（Tailscale 开工作台）

> 分工：**A 用来处理简单事**（发指令、跑分析、看状态）；**B 用来处理问题**（不想走到电脑前，要翻图表、看复盘、点按钮、改代码）。
> 两者都不需要公网 IP、不需要买域名。

---

## A. 飞书应用机器人（Stream 长连接）

### A0. 现状（本机已完成的）

| 项 | 状态 |
| --- | --- |
| 代码支持 | ✅ `bot/platforms/feishu_stream.py`（官方 `lark-oapi` WebSocket，回卡片消息） |
| 依赖 | ✅ 已装 `lark-oapi 1.8.0`（`requirements.txt` 已登记） |
| 常驻入口 | ✅ `scripts/run_feishu_bot.py`（只跑机器人，不起 Web） |
| systemd 服务 | ✅ `dsa-feishu-bot.service`（`scripts/install_feishu_bot_service.sh` 安装，重启自动拉起） |
| 凭据 | ❌ **待填**：`.env` 里 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 还是空 |

### A1. 在飞书开放平台建应用（一次，约 5 分钟）

1. 打开 <https://open.feishu.cn/app> → **创建企业自建应用**（名字随意，如 `股票助手`）。
2. **凭证与基础信息** → 复制 `App ID`（`cli_...`）和 `App Secret`。
3. **添加应用能力** → 勾选 **机器人**。
4. **权限管理** → 添加以下权限并申请：
   - `im:message`（接收/发送消息）
   - `im:message:send_as_bot`（以机器人身份回复）
   - `im:chat:readonly`（读群信息，可选）
5. **事件与回调 → 事件配置**：
   - 订阅方式选 **使用长连接接收事件**（关键：这样本机不需要公网地址）；
   - 添加事件 `im.message.receive_v1`（接收消息）。
6. **版本管理与发布** → 创建版本 → 申请发布（企业自建应用通常管理员直接通过）。

### A2. 填凭据并启动（本机）

```bash
cd /home/wen/myfile/code/daily_stock_analysis
# 编辑 .env，填两行（App Secret 是机密，别贴群里/别提交 git）
#   FEISHU_APP_ID=cli_xxxxxxxx
#   FEISHU_APP_SECRET=xxxxxxxx
# FEISHU_STREAM_ENABLED=true 已有，不要动

# 前台先试跑，确认能连上（Ctrl-C 退出）
./.venv-linux/bin/python scripts/run_feishu_bot.py

# 没问题就交给 systemd 常驻
bash scripts/install_feishu_bot_service.sh
journalctl --user -u dsa-feishu-bot -f     # 看日志
```

开机自启（不登录也起，需要一次授权）：

```bash
loginctl enable-linger "$USER"
```

### A3. 在手机飞书里用

搜索刚建的应用 → 单聊里发：

| 指令 | 作用 |
| --- | --- |
| `/help` | 命令列表 |
| `/analyze 600519` | 单票分析 |
| `/analyze 600519,000001` | 多票 |
| `/market` | 大盘 / 复盘 |
| `/ask 这只票现在能不能追` | 让 LLM 结合上下文回答 |
| `/history` | 历史记录 |
| `/status` | 服务与配置状态 |
| `/research`、`/strategies`、`/batch`、`/chat` | 研究、策略列表、批量、闲聊 |

### A3.1 为什么默认「只能命令」，怎么开启自由聊天

机器人默认是**命令型**：非命令消息不回复（这是为了避免噪音与误触发）。要直接用普通文字聊，有两条路：

| 方式 | 配置 | 影响面 |
| --- | --- | --- |
| **只让机器人能聊天（推荐）** | `BOT_FREE_CHAT=true` | 仅机器人的非命令消息（私聊 / 群里 @）走轻量单轮 LLM，**不影响每日分析链路** |
| 让机器人具备 Agent 能力 | `AGENT_MODE=true` +（可选）`AGENT_NL_ROUTING=true` | 能用工具与多步推理，但**每日分析也会走 Agent 管线，更慢更贵** |

实现细节（`BOT_FREE_CHAT`）：
- 只在**私聊**或**群里 @机器人**时生效，群里不 @ 不回复；
- 文字超过 500 字忽略；带 `/` 前缀的照旧走命令；
- 回复走 `src/services/bot_chat_service.py` 的轻量问答（单轮、不给买卖点位、不编数据）；
- LLM 不可用时回一句明确提示，不抛堆栈。

排障：

| 现象 | 原因 / 处理 |
| --- | --- |
| `缺少飞书应用凭据` | `.env` 没填 App ID/Secret |
| 启动后没反应 | 应用版本没发布；或事件订阅没选「长连接」；或没加 `im.message.receive_v1` |
| 发消息机器人不回 | 机器人不在会话里（单聊要先「添加机器人」）；权限 `im:message:send_as_bot` 没批 |
| 服务反复重启 | 凭据错（日志会写 401/99991663）→ 改 `.env` 后 `systemctl --user restart dsa-feishu-bot` |

---

### A3.2 发了消息却没回复？先确认你发给了哪个机器人

飞书里**允许存在多个同名机器人**。2026-11-21 实战踩坑：本机有两个应用都叫「wen」——

| 应用 | App ID | 机器人 open_id | 谁在回你 |
| --- | --- | --- | --- |
| 一直在用的 | `cli_aa4add…`（OpenClaw/龙虾） | `ou_387e30cf…` | OpenClaw |
| 本项目配的 | `cli_ab8be2…` | `ou_0c009c11f…` | 本仓库的 Stream bot |

> 2026-11-21 18:30 已把本应用改名为「**栀子花**」（描述：股票分析助手，版本 1.0.2），同名问题从根上消除；上面那张对照表保留改名前的样子，方便对照历史排查记录。

症状：后台配置全对、长连接 ping/pong 正常、权限和版本都发布过，但本机日志里
`Incoming message` 一直是 **0**；而你在飞书里明明收到了回复。原因就是**消息发给了另一个应用**。

**另一种原因：应用「可用范围」里没有你**

`版本管理与发布 → 版本详情 → 可用范围`。如果是「部分成员」但只勾了应用所有者，其他人在飞书里**根本看不到这个机器人**，点 applink 也进不去，只能退回旧会话乱发。

修复：`版本管理与发布 → 创建版本 → 可用范围「编辑」` 勾上需要的人（所有者 + 5 名以内成员免审核）→ 保存 → 确认发布；发布后**可用成员会收到使用邀请**，等于自动把正确的会话推到他们面前。
2026-11-21 实例：1.0.0 只勾了「周杰伦」一人 → 其他人发了也没反应；改成企业内 4 人后发布 1.0.1，问题消除。

**一条命令自检（打印本机 bot 的真实身份）**

```bash
./.venv-linux/bin/python scripts/run_feishu_bot.py --whoami
# app_id      : cli_ab8bexxxxxxxxxxxxxxxxxxx
# bot_name    : 栀子花
# bot_open_id : ou_0c009c11f2392be3b2eb26e672dbc148
# 直达链接    : https://applink.feishu.cn/client/bot/open?appId=cli_ab8be...
```

**怎么确认会话是哪一个（按成本从低到高）**

1. 点上面的**直达链接**（或扫 `data/cache/bot/feishu_bot_qr.png` 这张二维码）打开会话，发一句「你好」；
2. 在会话里点头像 → 详情，能看到应用名/开发者，与 `--whoami` 的 `bot_open_id` 对上就对了；
3. 本机可以直接看谁处理了消息：`grep -rl "你刚发的那句话" ~/.openclaw`，命中说明是 OpenClaw 接的。

**三种收口方式（选一个）**

- **A. 改名区分（推荐，互不影响）**：开发者后台 → 应用信息/机器人 → 把本应用名改成「股票助手」→ 版本管理与发布 → 创建版本并发布。之后飞书里就是两个独立机器人。
- **B. 只用本项目 bot**：把 OpenClaw 的飞书通道关掉（`~/.openclaw/openclaw.json` 里 `channels.feishu.enabled=false`，改前先备份）并重启 `openclaw-gateway`，`.env` 换成那个应用的 `FEISHU_APP_ID/SECRET`，本 bot 就接管你现有的会话。
- **C. 保持现状**：两个都留着，但**只往「股票助手」/直达链接那个会话发指令**。

> 澄清一个常见误解：飞书长连接「多客户端抢事件」只会发生在**同一个 appId** 上。
> 不同 appId 的两个机器人互不干扰，不会互相抢消息。

---

### A3.3 三分钟自检清单（消息到底进没进这个应用）

按顺序看，停在哪一步就知道卡在哪：

| 步骤 | 命令 / 位置 | 正常结果 | 不正常说明 |
| --- | --- | --- | --- |
| 1. 本机客户端活着 | `systemctl --user is-active dsa-feishu-bot` | `active` | 先 `systemctl --user start` |
| 2. 长连接真的连上 | `journalctl --user -u dsa-feishu-bot -n 50 \| grep -i "connected to wss"` | 有 `connected to wss://msg-frontier...` | 检查 App ID/Secret、出网 443 |
| 3. 飞书有没有推事件 | 开发者后台 → **日志检索 → 事件日志检索** → 查当天 | 你发过消息就该有记录 | **查不到记录=消息根本没进这个应用**（不是本机的问题） |
| 4. 本机收没收到 | `journalctl --user -u dsa-feishu-bot \| grep -c "Incoming message"` | ≥1 | 与第 3 步一起看 |
| 5. 身份对不对 | `./.venv-linux/bin/python scripts/run_feishu_bot.py --whoami` | `bot_name` 与你在聊的应用一致 | 对不上就是发给了别的机器人 |

> 2026-11-21 实测：第 1/2/5 全绿、第 3 步当天查询结果「暂无查询结果」、第 4 步 0 ——
> 结论是**消息从未进入「栀子花」这个应用**，服务端配置和本机接入都是通的。
> 这种情况只有三种可能：①你打开的不是这个应用的会话（同名/旧会话）②你的飞书账号
> 不在该企业或不在可用范围 ③发消息时应用版本还没发布生效。

**怎么确认自己打开的是这个应用**：会话标题应显示 **栀子花**，点头像 → 详情里能看到
「股票分析助手」；或直接用 `https://applink.feishu.cn/client/bot/open?appId=cli_ab8be26a13789ccc`。

---

## B. Tailscale + 手机浏览器开工作台

> 适用：要**看图、翻复盘、点选股、长文本**的时候。手机上就是一个网页，和电脑上一样。
>
> ⚠️ 注意区分两种「远程控制」：
> - **B 组（本节及以下）**：手机浏览器打开本项目工作台 —— 只是**同一个 Web 应用**，
>   看不到电脑桌面，也操作不了桌面上的其它程序。
> - **真正要「远程桌面」**（看到电脑屏幕、点任何程序、跑脚本）请看 **§B5**：
>   ToDesk / RustDesk / VNC+Tailscale。
> 原理：手机和电脑加入同一个 Tailscale 虚拟内网，手机直接用内网 IP 访问，**不暴露公网**。

### B1. 电脑端安装（需要一次 sudo，你来执行）

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up            # 会打印一个 URL，浏览器登录（可用飞书/Google/GitHub 账号）
tailscale ip -4              # 记下 100.x.y.z，手机要用
tailscale status             # 看设备列表
```

### B2. 手机端

1. App Store / 应用商店装 **Tailscale**，用**同一个账号**登录。
2. 打开开关，确认设备列表里能看到电脑。
3. 手机浏览器访问 `http://100.x.y.z:8000`（就是上一步的 IP）。

### B3. 服务现状与三种开放方式（2026-11-21 实测口径）

本机 `dsa-web.service` 跑的是 `main.py --webui-only`，**只监听 `127.0.0.1:8000`**
（绑定地址由 `WEBUI_HOST` 决定，未配置时就是本机回环）。所以手机直接访问 `100.x.y.z:8000`
是连不上的，必须显式挑一种开放方式：

| 方式 | 命令 | 安全性 | 适用 |
| --- | --- | --- | --- |
| **① tailscale serve（推荐）** | `sudo tailscale serve --bg 8000` | 高：仍是 127.0.0.1，只有 tailnet 能进，自带 HTTPS 证书 | 手机浏览器 |
| ② 绑到 tailnet IP | `WEBUI_HOST=0.0.0.0` 写进 unit 后 `systemctl --user restart dsa-web` | 中：同一局域网也能访问，且无 TLS | 临时调试 |
| ③ 前台起服务 | `WEBUI_HOST=0.0.0.0 ./.venv-linux/bin/python main.py --serve-only` | 中 | 不想改 unit |

方式①完成后地址是 `https://<主机名>.<tailnet名>.ts.net`，用 `tailscale serve status` 查看。

### B3.1 开放前必须先设管理员密码（当前是无密码状态）

`GET /api/v1/auth/status` 现在返回 `authEnabled=false, passwordSet=false` —— 也就是说
**任何能访问到 8000 端口的人都能直接操作工作台**（跑分析、改配置、花 LLM 额度）。
开放给手机前必须先设密码：

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/settings \
  -H 'Content-Type: application/json' \
  -d '{"authEnabled":true,"password":"<你的密码>","passwordConfirm":"<同一密码>"}'
curl -s http://127.0.0.1:8000/api/v1/auth/status     # 期望 authEnabled=true, passwordSet=true
```

设置后手机首次打开会看到登录页（`/api/v1/auth/login`）。想改密码用同接口带
`currentPassword`（见 `api/v1/endpoints/auth.py` 的 `/settings` 语义）。
⚠️ 桌面端（`apps/dsa-desktop`）加载的是同一个前端，开了认证后也会要求登录。

### B4. 安全清单（照做就够）

- ✅ 只用 Tailscale 内网 IP 访问，**不要**在路由器上做 8000 端口映射。
- ✅ Tailscale 后台可设 **ACL / 设备审批**，只允许自己手机访问这台机器。
- ✅ `.env` 里的 `FEISHU_APP_SECRET`、LLM Key 都不要出现在任何网页或日志截图里。
- ⚠️ 工作台有登录端点，但没有 TLS；**公网绝对不要直连**。如果确有公网需求，用 Cloudflare Tunnel + Access（比开端口安全）。

---

## B5. 真正的远程桌面（手机看电脑屏幕）

本机实测环境：**Ubuntu 22.04.5 + GNOME + X11 会话**（X11 兼容性最好，Wayland 会
限制录屏类工具）。已安装 **ToDesk 4.8.6.2**（`/opt/todesk`，当前未运行、无开机自启）。

| 方案 | 电脑端 | 手机端 | 需要 sudo | 隐私 | 评价 |
| --- | --- | --- | --- | --- | --- |
| **ToDesk（已装，最快）** | `sudo /opt/todesk/bin/ToDesk_Service` 起服务，图形界面里设固定密码 | ToDesk App，输设备代码 + 密码 | 是 | 走厂商服务器 | 5 分钟可用，免费版有画质/并发限制 |
| **RustDesk（推荐长期）** | 下载 deb 安装，可自建中继 | RustDesk App | 是 | 开源，可全自控 | 画质好，支持文件传输 |
| **x11vnc + Tailscale** | `sudo apt install x11vnc` + tailnet | VNC Viewer / bVNC | 是 | 只走自己的 tailnet，最私密 | 配置稍多，无声音 |
| GNOME 内置「远程桌面」(RDP) | 设置 → 共享 → 远程桌面 | 微软 Remote Desktop | 取决 | 高 | **GNOME 42 的 RDP 只在 Wayland 会话可用**，X11 下不可用 → 本机不适用 |

### ToDesk 三步（本机已装，只差启动和设密码）

```bash
# 1) 起后台服务（需要 root；想开机自启再加 enable）
sudo /opt/todesk/bin/ToDesk_Service &
# 2) 打开图形界面，看「本设备」里的设备代码，并设置「安全设置 → 固定密码」
todesk &
# 3) 手机装 ToDesk App → 输入设备代码 → 输入固定密码 → 连上桌面
```

可选：把服务做成开机自启

```bash
sudo tee /etc/systemd/system/todeskd.service >/dev/null <<'EOF'
[Unit]
Description=ToDesk Service
After=network-online.target
[Service]
ExecStart=/opt/todesk/bin/ToDesk_Service
Restart=always
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload && sudo systemctl enable --now todeskd
```

### 人不在电脑前也能连上的前提（否则连不上/连上就睡）

```bash
# 关掉交流电下的自动挂起 + 关闭息屏（当前用户即可，无需 sudo）
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing'
gsettings set org.gnome.desktop.session idle-delay 0
# 是否关锁屏看你自己：关了更方便，但物理安全变弱
gsettings set org.gnome.desktop.screensaver lock-enabled false
```

### 安全清单

- 用**固定密码**但别外泄；ToDesk 里开「仅允许白名单设备」最好。
- 不要把「设备代码 + 密码」发到群里 / 截图里。
- 只在自己 tailnet / 厂商中继内使用，**不要在路由器上给 5900/3389 做端口映射**。
- 用完可以 `sudo pkill ToDesk_Service` 临时关闭服务。

---

### B5.1 远程桌面里打不出中文？（本机实测口径 2026-11-21）

本机现状：**fcitx4 + 搜狗拼音**（`~/.config/fcitx/profile` 里 `sogoupinyin:True`），
会话变量 `XMODIFIERS=@im=fcitx / GTK_IM_MODULE=fcitx / QT_IM_MODULE=fcitx` 都正确，
fcitx 进程在跑。**但 GNOME 输入源里还留着一条无效条目** `('ibus','libpinyin')`
（ibus-libpinyin 并未安装、ibus 也没在跑）——这条会让人以为"切了输入法"，实际什么
都没切，是"输入法时好时坏"的常见来源。清理（无需 sudo，可逆）：

```bash
gsettings get org.gnome.desktop.input-sources sources    # 先看
gsettings set org.gnome.desktop.input-sources sources "[('xkb','cn')]"   # 只留键盘布局，输入全交给 fcitx
```

远程桌面下中文输入的两种机制，决定了"能不能打"：

| 机制 | 谁在组词 | 表现 | 支持它的客户端 |
| --- | --- | --- | --- |
| **客户端输入法（提交文本）** | 手机输入法 | 中文能上屏，但**候选框不在电脑屏幕上**，某些程序/快捷键会丢字 | ToDesk 手机端默认、RustDesk「使用本地输入法」 |
| **服务端输入法（原始按键）** | 电脑上的 fcitx | 和坐在电脑前一样：Ctrl+Space 切搜狗，候选框显示在电脑桌面 | **VNC（x11vnc 附着 :0）**、RustDesk「远端输入法/直通按键」、RDP |

结论与做法：

1. **要"像本地一样打中文"→ 用 VNC**：`x11vnc -display :0 -auth guess -forever -shared`
   附着到当前桌面（不要用 `vncserver :1` 新建会话，新会话没有 `GTK_IM_MODULE` 等变量，
   中文必然打不出来），手机端 bVNC / VNC Viewer 直接敲 `Ctrl+Space`。
2. **要用 ToDesk**：优先用它的"文本输入/发送文字"入口发中文（走机制一，最不容易丢字）；
   若它把按键吞成快捷键导致候选框不出现，就在客户端设置里切换输入法模式。
3. **要求最省心**：RustDesk 的输入法切换做得最好，且可自建中继。
4. 大段中文（写说明、发指令）建议仍走 A（飞书/网页输入框），远程桌面只用来点按和看图。

## 两条路怎么分工

| 场景 | 用哪个 | 为什么 |
| --- | --- | --- |
| 出门在外，想「跑一下今天的分析」 | **A** | 一句话就走，不用等网页加载 |
| 收日报/告警 | **A** | 推送本来就在飞书里 |
| 想翻本周板块资金、看周总结图 | **B（网页工作台）** | 图表和长表格只有网页能看 |
| 想点选股结果、对比历史 | **B（网页工作台）** | 交互式页面 |
| 想在手机上操作**电脑桌面上的任何程序**（股票客户端、多标签浏览器、GUI 设置） | **B5 远程桌面** | 网页工作台只管本项目，碰不到桌面 |
| 想改代码 / 跑命令 / 看日志 | **B5 远程桌面** 或 VS Code Remote Tunnels | 需要终端 / 编辑器 |
| 电脑卡死、程序崩了要救 | **B5 远程桌面**（ToDesk） | 兜底，网页工作台救不了 |

---

## 日常自检命令

```bash
systemctl --user status dsa-feishu-bot      # A 是否在跑
journalctl --user -u dsa-feishu-bot -n 50   # A 最近日志
tailscale status                            # B 的连通性
curl -s localhost:8000/api/v1/health        # Web 是否活着（本机）
./.venv-linux/bin/python scripts/run_feishu_bot.py --whoami   # 我在跟哪个机器人说话
```
