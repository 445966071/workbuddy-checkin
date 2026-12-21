# WorkBuddy 每日签到（腾讯云函数版）

部署到腾讯云函数后，不用开着电脑，每天到点自动签到，结果推到微信。

签到时间随时改，在 `config.json` 里改 `checkin_time` 就行。

- 纯 Python 标准库，函数代码零依赖
- 无状态设计：每次运行现换 accessToken，不落盘
- 签到幂等：先查状态，没签才领
- 推送标题自带结论，微信通知栏不点开就能看

---

## 快速开始

### 0. 准备

- 一个腾讯云账号（已完成**实名认证**，否则建不了函数）
- 一个 WorkBuddy 账号
- 一个 Server 酱 SendKey（[sct.ftqq.com](https://sct.ftqq.com) 微信扫码，免费 5 条/天）

### 1. 克隆并安装依赖

```bash
# fork 之后 clone 你自己的仓库
git clone https://github.com/你的用户名/workbuddy-checkin.git
cd workbuddy-checkin
pip3 install -r requirements.txt
```

> 只需要腾讯云 SDK，函数代码本身零依赖。

### 2. 登录 WorkBuddy（设备码授权）

```bash
python3 login.py --save
```

运行后会打印一个授权链接，用微信打开，登录授权，refreshToken 会自动写进 `env.txt`。

> 注意：必须用微信打开链接。手机浏览器会被跳去小程序，授权走不完。
>
> 国际版加 `--intl`。

### 3. 部署到腾讯云

```bash
python3 deploy_scf.py --invoke
```

按提示输入腾讯云 SecretId / SecretKey（建议用子账号只给 `QcloudSCFFullAccess` 权限），脚本会自动：

| 步骤 | 说明 |
|---|---|
| 判断函数是否已存在 | 存在就更新，不存在就新建 |
| 上传代码 | 自动打包 `index.py` |
| 配环境变量 | 从 `env.txt` 读取 |
| 设定内存 / 超时 | 128MB / 30 秒 |
| 关闭日志投递 | 清空 CLS 日志集和主题，避免日志服务计费 |
| 建定时触发器 | 按 `config.json` 的签到时间 |
| 立即调用一次 | `--invoke` 参数 |

---

## 自定义签到时间

改 `config.json` 的 `checkin_time`，重跑一次 `deploy_scf.py` 即可（会删掉旧触发器重建，幂等安全）：

```json
{
  "checkin_time": "07:30",
  "region": "ap-beijing",
  "function_name": "workbuddy-checkin",
  "trigger_name": "daily-checkin",
  "memory_mb": 128,
  "timeout_s": 30
}
```

| 字段 | 说明 |
|---|---|
| `checkin_time` | 任意时间，`HH:MM` 格式，**北京时间** |
| `region` | 腾讯云地域，如 `ap-beijing` / `ap-shanghai` / `ap-guangzhou` |
| `function_name` | 函数名，可自定义 |
| `trigger_name` | 触发器名 |
| `memory_mb` | 内存，默认 128 |
| `timeout_s` | 超时秒数，默认 30 |

也可以临时指定，不用改文件：

```bash
python3 deploy_scf.py --time 07:30 --region ap-shanghai --invoke
```

> 腾讯云 SCF 定时触发器统一按 **UTC+8 北京时间** 运行，不用换算时区。

验证的话，看 `--invoke` 返回里的 `"push"` 字段：

- `ok: pushid=...` → 推送送达
- `skipped: 未配置 SERVERCHAN_KEY` → 没配推送
- `serverchan failed: ...` → 看原因（额度用完 / key 失效）

---

## 环境变量

`deploy_scf.py` 从环境变量读，没有的从 `env.txt` 补。适合 CI 或脚本化部署：

| Key | 必填 | 说明 |
|---|---|---|
| `WB_REFRESH_TOKEN` | ✅ | `login.py` 拿到的 refreshToken，30 天有效 |
| `WB_USER_ID` | 建议 | uid，`login.py --save` 会自动写入 |
| `WB_ACCESS_TOKEN` | 可选 | 仅当 refreshToken 换不出令牌时用作兜底 |
| `SERVERCHAN_KEY` | 推送用 | Server 酱 SendKey，`SCT` 开头 |
| `PUSH_LEVEL` | 可选 | `action`（默认）/ `off` |
| `WB_INTL` | 可选 | 填 `1` 表示国际版 WorkBuddy AI |
| `TENCENT_SECRET_ID` | 脚本用 | 腾讯云 SecretId |
| `TENCENT_SECRET_KEY` | 脚本用 | 腾讯云 SecretKey |

`WB_INTL` 和 `PUSH_LEVEL` 只影响函数运行；前两个腾讯云密钥影响部署脚本。

---

## 日常维护

### refreshToken 每 30 天过期

到期后函数返回「拿不到 accessToken」，微信收到 `WB ❌ 签到失败`。

重新拿一次，再部署：

```bash
python3 login.py --save
python3 deploy_scf.py
```

`login.py --save` 会更新 `env.txt` 里的 token，`deploy_scf.py` 会把它推到函数环境变量。

### 函数超时

默认 30 秒。正常一次运行约 2 秒，够用。

### 费用

云函数 SCF 每月免费 100 万次调用 + 40 万 GBs，每天 1 次完全在额度内，不产生费用。

日志服务 CLS 是独立计费产品，不在上面的免费额度里。SCF 默认会把函数里 `print` 的内容投递到 CLS，按写流量和存储量收费，新用户只有 10U × 3 个月的体验包。`deploy_scf.py` 会关掉日志投递（清空 `ClsLogsetId` / `ClsTopicId`，置 `IgnoreSysLog=True`），这部分不会产生费用。

不开日志就没有运行记录可查。签到本身不依赖日志，返回值里的 `status` / `action` / `msg` / `push` 已经够判断成败和原因。真要查的时候，在函数配置里临时打开日志投递，查完关掉，顺便把 CLS 里遗留的日志主题删掉。

---

## 常见问题

**能多账号吗？**
当前是单账号版。多账号可以复制一份函数、换一套环境变量和 `function_name`。

**为什么必须实名认证？**
腾讯云创建函数强制要求。个人认证即可（身份证 + 人脸）。

**部署脚本报 SDK 缺失？**
`pip3 install -r requirements.txt`，版本不低于 3.0.1064（更低的版本没有 `IgnoreSysLog`，关不掉日志投递）。

**创建函数时报 `CLS service is unregistered`？**
云端还在尝试自动建日志主题。用主账号打开一次日志服务控制台激活服务即可（激活不收费，不写日志就不产生费用），再重跑部署。

**日志服务会扣钱吗？**
默认不会，脚本关了日志投递。如果在控制台手动开过，记得关掉，并把已生成的日志主题一起删掉。只关投递的话，历史日志仍会按存储周期计费。

**登录链接点开后一直卡住？**
用微信打开，不要用浏览器。浏览器会被跳到小程序卡住。

**签到时间改了没生效？**
`deploy_scf.py` 会自动删旧触发器重建。在腾讯云控制台 → 触发器管理确认 cron 表达式是否更新。

**不想用了？**
腾讯云控制台删掉函数即可，或调 `DeleteFunction`。

---

## 项目结构

| 文件 | 说明 |
|---|---|
| `index.py` | 函数代码，入口 `main_handler`，零依赖 |
| `login.py` | 设备码授权登录，拿 refreshToken |
| `deploy_scf.py` | 一键部署到腾讯云 SCF |
| `config.json` | 签到时间、地域、函数名等配置 |
| `requirements.txt` | 部署脚本的依赖（腾讯云 SDK） |
| `env.txt` | **本地凭据，不入库**，`login.py --save` 授权成功时生成 |

---

## 免责

仅供个人学习与自用。签到活动规则由 WorkBuddy 官方决定并可能随时变更，使用风险自负。
