# 91Token 自动签到

给 [91token.com](https://91token.com) AI API 中转站用的自动签到脚本，**自动过登录与签到验证码**，支持青龙面板、1Panel 计划任务与系统 crontab。

> 仓库地址：GitHub <https://github.com/fadetube/91token-checkin> ｜ Gitee <https://gitee.com/FadeTube/91token-checkin>

## 验证码自适应

站点于 2026-12 下旬将验证码从自研「拼图缺口」切换为**阿里云验证码**（条形滑块 + 设备指纹）。脚本从 `/api/status` 读取 `captcha_provider` 自动选择方案：

| 站点配置 | 方案 | 依赖 |
|---|---|---|
| `aliyun`（当前） | Playwright 驱动浏览器执行阿里云 SDK，模拟人类轨迹拖动条形滑块，通过回调钩子捕获服务端签发的 `captchaToken` | `playwright` + Chrome/Chromium |
| `slider`（旧版） | 纯 HTTP 取题 + 图像差分求缺口 x 坐标，无需浏览器 | `Pillow` |
| `turnstile` | 需人工验证，脚本明确报错 | — |

可通过 `TOKEN91_CAPTCHA_PROVIDER` 强制指定 `aliyun` / `slider`。

## 特性

- **无需打码平台、无需人工干预**：阿里云模式用真实浏览器执行官方 SDK，轨迹模拟已实测通过
- **HTTP 层零第三方依赖**：标准库 `urllib` + `cookiejar`，不装 `requests` 也能跑
- **会话自动续期**：access token 过期时优先用刷新令牌续期，并在会话数接近上限（50）时自动清理旧会话，避免反复登录触发 `AUTH_SESSION_LIMIT`
- **429 限流退避**：指数退避 10s/20s/30s，不空转
- **多账号**：环境变量每行一个，支持任意数量
- **推送通知**：PushPlus / Server酱 / Bark / Telegram / Gotify / 自定义 Webhook
- **隐私安全**：账号密码只从环境变量读取，脚本内无任何凭据；token 缓存已加入 `.gitignore`

## 效果

```
[91token] 阿里云滑块通过（login，第 1 次，token 252 字符）
[91token] 登录成功：yourname（ID 12345）
[91token] 阿里云滑块通过（checkin，第 1 次，token 252 字符）
[91token] 签到成功，获得额度 106228
[91token] 完成：成功/跳过 1，IP受限 0，失败 0，耗时 114.8s
```

## 文件说明

| 文件 | 作用 |
|---|---|
| `checkin.py` | 主脚本 |
| `selftest.py` | 旧版自研拼图滑块自检工具（不需要账号） |
| `run.sh` | 1Panel / crontab 启动包装（自动定位 python3、装依赖、装浏览器） |
| `requirements.txt` | 依赖清单 |
| `.gitignore.example` | 忽略规则示例（token 缓存、日志等） |

## 快速开始

### 1. 安装依赖

当前站点使用阿里云验证码，需要 Python 依赖 + 浏览器：

```bash
pip install -r requirements.txt
playwright install chromium --with-deps
```

如果服务器已有 Chrome / Edge，可以直接复用，省去下载浏览器：

```bash
export TOKEN91_CHROME_PATH="/usr/bin/google-chrome"
```

> 青龙面板：脚本第 3 行 `#依赖项:Pillow playwright` 会自动安装两个 Python 包；浏览器仍需执行一次 `playwright install chromium --with-deps`（青龙容器终端里执行）。

### 2. 设置账号

账号密码通过环境变量传入，**不要写进脚本**。

单账号：

```bash
export TOKEN91_USERNAME="你的邮箱"
export TOKEN91_PASSWORD="你的密码"
```

多账号（换行分隔，格式 `账号----密码`）：

```bash
export TOKEN91_ACCOUNTS="user1@example.com----pass1
user2@example.com----pass2"
```

> 如果账号是 GitHub / LinuxDO 等第三方注册、从没设过密码，先去站点「个人资料」里设一个密码，否则密码登录会失败。

### 3. 运行

```bash
python checkin.py
```

或用包装脚本（推荐在服务器上用）：

```bash
chmod +x run.sh
./run.sh
```

### 4. 自检（可选，仅旧版 slider 模式）

```bash
python selftest.py
```

连续取 5 道匿名拼图题求解并提交，输出 `5/5` 就说明旧版求解器正常。

## 部署到面板

### 青龙面板

1. 依赖管理 → Python3 → 新建依赖 `Pillow`、`playwright`（脚本第 3 行的依赖声明也会自动装）
2. 容器终端执行 `playwright install chromium --with-deps`（只需一次）
3. 脚本管理 → 新建空文件 `checkin.py` → 粘贴脚本内容（或上传本仓库的 `checkin.py`）
4. 环境变量 → 新建 `TOKEN91_ACCOUNTS`，值为 `你的邮箱----你的密码`
5. 定时任务 → 新建：
   - 名称：`91Token 签到`
   - 命令：`task checkin.py`（脚本在 `myscript` 子目录就写 `task myscript/checkin.py`）
   - 定时规则：`0 */8 * * *`（每 8 小时一次防漏签；已签到时脚本会直接跳过）

更多命令格式见 [青龙文档](https://qinglong.online/)。

### 1Panel

1. 主机 → 文件 → 建目录 `/opt/scripts/91token/`，上传 `checkin.py` 和 `run.sh`
2. 终端执行：

```bash
python3 -m pip install Pillow playwright
python3 -m playwright install chromium --with-deps
```

> Debian 12 若报 `externally-managed-environment`，加 `--break-system-packages`；或 `apt install -y python3-pil`。

3. `chmod +x /opt/scripts/91token/run.sh`
4. 计划任务 → 创建 → Shell 脚本：
   - 类型：`Shell 脚本`，解释器选 `bash`
   - 周期：每天 `08:30`
   - 脚本内容：

```bash
export TOKEN91_ACCOUNTS="你的邮箱----你的密码"
/opt/scripts/91token/run.sh
```

1Panel 的 cron 环境 `PATH` 很窄，`run.sh` 会自动定位 python3、自动装依赖与浏览器，比直接写 `python3 checkin.py` 稳。

### 系统 crontab

```bash
30 8 * * * TOKEN91_ACCOUNTS="你的邮箱----你的密码" /opt/scripts/91token/run.sh >> /var/log/91token.log 2>&1
```

## 环境变量

| 变量 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `TOKEN91_ACCOUNTS` | 二选一 | — | 多账号，每行 `账号----密码`，也支持 `账号:密码` |
| `TOKEN91_USERNAME` | 二选一 | — | 单账号：登录邮箱 |
| `TOKEN91_PASSWORD` | 二选一 | — | 单账号：登录密码 |
| `TOKEN91_ACCESS_TOKEN` | 否 | — | 直接用已有 access token 跳过登录（仅单账号生效） |
| `TOKEN91_API_BASE` | 否 | `https://91token.com` | 站点地址 |
| `TOKEN91_CAPTCHA_PROVIDER` | 否 | `auto` | `auto` / `aliyun` / `slider` |
| `TOKEN91_CHROME_PATH` | 否 | 自动探测 | Chrome / Chromium / Edge 可执行文件绝对路径 |
| `TOKEN91_BROWSER_HEADLESS` | 否 | `1` | `1` 无头；`0` 有头（桌面调试用） |
| `TOKEN91_MAX_RETRY` | 否 | `8` | 滑块/请求重试次数 |
| `TOKEN91_DELAY` | 否 | `1.5` | 旧版滑块提交前随机延迟上限（秒），设 `0` 关闭 |
| `TOKEN91_STATE_FILE` | 否 | 脚本同目录 | token 缓存文件路径 |
| `TOKEN91_NO_CACHE` | 否 | — | 设 `1` 禁用缓存，每次强制登录 |
| `TOKEN91_PYTHON` | 否 | 自动查找 | 仅 `run.sh` 用，指定解释器绝对路径 |

## 推送通知

不配也能正常签到，只是不推送。

| 渠道 | 需要的环境变量 |
|---|---|
| PushPlus | `PUSH_PLUS_TOKEN` |
| Server酱 | `SERVERCHAN_KEY` 或 `SCKEY` |
| Bark | `BARK_URL` 或 `BARK_KEY` |
| Telegram | `TG_BOT_TOKEN` + `TG_CHAT_ID` |
| Gotify | `GOTIFY_URL` + `GOTIFY_TOKEN` |
| 自定义 Webhook | `NOTIFY_WEBHOOK`，POST `{"title","content"}` |

## 实现原理

### 阿里云验证码（当前）

```
GET  /api/status                          读取 captcha_provider 与场景 ID
GET  /api/captcha/aliyun/scene?purpose=   获取 encrypted_scene_id
浏览器执行 initAliyunCaptcha(...)          加载官方 SDK（阿里云下发题目）
模拟人类轨迹拖动 #aliyunCaptcha-sliding-slider
success 回调 -> captchaToken（base64 JSON，含 certifyId/securityToken）
POST /api/user/login                      Header: X-Captcha-Token
POST /api/user/daily-reward               Header: X-Captcha-Token + Bearer
```

轨迹采用余弦缓动（约 1.05~1.40 秒、60 步、微抖动），钩子拦截 `initAliyunCaptcha` 的 `success` 回调捕获 token。实测无头模式（headless）同样可用，服务器无需桌面环境。

### 旧版自研拼图（兼容保留）

```
POST /api/captcha/login                      取登录滑块题（匿名）
POST /api/captcha/login/verify   {id,x}      → captcha token
POST /api/user/login             Header: X-Captcha-Token
GET  /api/user/daily-reward?month=YYYY-MM    查当月状态
POST /api/user/daily-reward/captcha           取签到滑块题（需 Bearer）
POST .../captcha/verify          {id,x}       → captcha token
POST /api/user/daily-reward      Header: X-Captcha-Token  → 完成签到
```

背景图上有一块拼图缺口，缺口区域比紧邻外围明显更暗：

1. 从拼图块的 alpha 通道生成形状 mask，向外扩 5~7px 得到外环 ring
2. 在 `x ∈ [0, width - piece_size]` 逐像素滑动
3. 取「mask 内平均暗度 − ring 平均暗度」最大者作为答案

`x` 是拼图块左边缘的绝对像素坐标。服务端容差实测约 ±3px。

### 踩过的坑

| 问题 | 表现 / 原因 | 解决 |
|---|---|---|
| 滑块过了但登录报 captcha failed | 站点切换到阿里云验证码，旧自研 token 已不被接受 | 自动检测 `captcha_provider`，走浏览器后端 |
| `AUTH_SESSION_LIMIT` | 每 8 小时重新登录累积会话，达到 50 上限 | 优先刷新令牌续期；会话 ≥45 自动清理旧会话 |
| 签到滑块要鉴权 | `Unauthorized, invalid access token` | `/api/user/*` 的滑块请求自动带 `Authorization: Bearer` |
| 同一题只能验一次 | 失败后原题重试永远失败 | 每次重试都重新取题 |
| 429 限流 | 连续取题被拦 | 指数退避 10s / 20s / 30s… |
| 密码加密 | 站点开启 `password_login_encryption_enabled` | 脚本自带 RSA-OAEP(SHA-256) 实现，无需额外依赖 |

### IP 限制

**站点按 IP 每日限签一次**，不只按账号。如果出口 IP 当天被别人签过，返回：

```
This IP address has already checked in today
```

此时账号本身 `checked_in_today` 仍是 `False`。脚本标记为 `[受限]` 并退出码 1。

解决办法：换出口 IP。机房 IP（云服务器、代理池）被大量用户共用，容易撞；家宽 IP 最稳。多跑几次救不了 IP 限制，只能换 IP。

## 常见问题

**Q：日志里 `x=192` 是什么？**
旧版拼图求解器算出的滑块位置。正常范围 `0 ~ 268`（320 − 52）。

**Q：`Puzzle verification failed or expired`？**
旧版滑块算错或超时。脚本自动换题重试 8 次。

**Q：首次运行报「需要 playwright」？**
执行 `pip install playwright && playwright install chromium --with-deps`，或用系统 Chrome 并设 `TOKEN91_CHROME_PATH`。

**Q：青龙容器里 `playwright install chromium` 失败？**
先执行 `apt update && apt install -y libnss3 libatk-bridge2.0-0 libdrm2 libgbm1 libasound2`（或用 `--with-deps`），也可挂载宿主机 Chrome 并指定 `TOKEN91_CHROME_PATH`。

**Q：`AUTH_SESSION_LIMIT` 怎么办？**
在浏览器登录该账号 → Login sessions → Sign out other sessions 清理一次即可。新版本已会自动清理，正常情况下不会再出现。

**Q：`Username or password is incorrect`？**
账号密码不对，或第三方注册没设密码。脚本不重试这类错误，直接退出。

**Q：`ModuleNotFoundError: No module named 'PIL'`？**
执行 `pip install Pillow`。

**Q：token 缓存有什么用？**
登录也要过滑块。缓存未过期的 access token 能跳过登录，少一次滑块、少一次限流风险；过期时优先用刷新令牌续期，避免反复创建新会话。缓存文件 `.91token_state.json` 含敏感信息，已加入 `.gitignore`，**不要提交到仓库**。

**Q：一账号一天会签几次？**
一次。签到前查 `checked_in_today`，已签就跳过。设每 8 小时跑一次防漏签也可以，后两次会自动跳过。

## 退出码

| 码 | 含义 |
|---|---|
| `0` | 全部成功或今日已签 |
| `1` | 有账号失败 / IP 受限 |
| `2` | 配置错误（缺账号 / 缺依赖 / 找不到脚本） |

## 免责声明

本工具仅用于个人在自己账号上完成站点官方提供的每日签到，请遵守站点服务条款。作者不对使用后果负责。

## License

MIT © 2026
