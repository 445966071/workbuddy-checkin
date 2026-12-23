# WorkBuddy 每日签到 + 派喵喵旅行（腾讯云函数版）

部署到腾讯云函数后，不用开着电脑，每天到点自动签到，还会定时巡检「派喵喵旅行」领积分，结果推到微信。

签到时间、旅行巡检时间随时改，在 `config.json` 里改就行。

- 纯 Python 标准库，函数代码零依赖
- 无状态设计：每次运行现换 accessToken，不落盘
- 签到幂等：先查状态，没签才领
- 旅行幂等：完全按服务端状态驱动，到达领奖、空闲才派出，重复跑不重复领
- 推送标题自带结论，微信通知栏不点开就能看
- 旅行只在「领到奖励 / 成功派出 / 出错」时推送，巡检无事发生保持静默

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
| 设定内存 / 超时 | 128MB / 60 秒 |
| 关闭日志投递 | 清空 CLS 日志集和主题，避免日志服务计费 |
| 建定时触发器 | 按 `config.json` 的签到时间和旅行巡检时间，自动对齐触发器 |
| 立即调用一次 | `--invoke` 参数 |

---

## 自定义签到时间与旅行任务

改 `config.json` 的 `checkin_time` / `travel_times`，重跑一次 `deploy_scf.py` 即可（触发器会自动对齐、重建，幂等安全）：

```json
{
  "checkin_time": "09:00",
  "travel_times": ["08:00", "12:30", "16:45", "21:00"],
  "travel_location_id": 0,
  "travel_trigger_prefix": "travel",
  "region": "ap-beijing",
  "function_name": "workbuddy-checkin",
  "trigger_name": "daily-checkin",
  "memory_mb": 128,
  "timeout_s": 60
}
```

| 字段 | 说明 |
|---|---|
| `checkin_time` | 签到时间，`HH:MM` 格式，**北京时间** |
| `travel_times` | 旅行巡检时间数组，`HH:MM`，**北京时间**；默认 4 个时段，填 `[]` 关闭旅行任务 |
| `travel_location_id` | 旅行地点：`0` 随机，`1` 咖啡馆、`2` 商场店铺、`3` 健身房、`4` 古镇客栈（服务端地点配置优先） |
| `travel_trigger_prefix` | 旅行触发器名前缀，默认 `travel`，实际触发器为 `travel-1`、`travel-2`… |
| `region` | 腾讯云地域，如 `ap-beijing` / `ap-shanghai` / `ap-guangzhou` |
| `function_name` | 函数名，可自定义 |
| `trigger_name` | 签到触发器名 |
| `memory_mb` | 内存，默认 128 |
| `timeout_s` | 超时秒数，默认 60（旅行一次最多 6～8 个串行请求，30 秒偏紧） |

也可以临时指定签到时间，不用改文件：

```bash
python3 deploy_scf.py --time 07:30 --region ap-shanghai --invoke
```

> 腾讯云 SCF 定时触发器统一按 **UTC+8 北京时间** 运行，不用换算时区。

验证的话，看 `--invoke` 返回里的 `"push"` 字段：

- `ok: pushid=...` → 推送送达
- `skipped: 未配置 SERVERCHAN_KEY` → 没配推送
- `serverchan failed: ...` → 看原因（额度用完 / key 失效）

---

## 派喵喵旅行云上任务

和签到共用同一个函数、同一套凭据，不需要单独建函数。函数入口按触发器名称分发：签到触发器（`daily-checkin`）只走签到，旅行触发器（`travel-1` 等，名称等于前缀或以「前缀-」开头）只走旅行巡检。改了 `travel_trigger_prefix` 重新部署时，脚本会读取线上旧前缀并自动清理旧前缀的定时触发器。

旅行接口在 `www.workbuddy.cn`（路径不带 `/v2`），同样用 `WB_REFRESH_TOKEN` 现换的 accessToken 做 Bearer 鉴权：

| 接口 | 作用 |
|---|---|
| `GET /activity/growth/buddy/travel/status` | 查当前状态：`idle` / `traveling` / `arrived`、`daily_limit_reached`、`arrive_at` 等 |
| `GET /activity/growth/buddy/travel/config` | 查可去地点列表（失败时用内置四个地点兜底） |
| `POST /activity/growth/buddy/travel/claim` | 到达后领奖励（必要时自动带 `record_id` 重试） |
| `POST /activity/growth/buddy/travel/depart` | 派出旅行，body `{"location_id": 1}` |

每次巡检按服务端状态走同一个状态机，脚本本身无状态：

1. `state == arrived` → 先领奖；领完重新查状态。
2. 今日未达上限（`daily_limit_reached == false`）且状态为 `idle` → 随机/指定地点派出。
3. `traveling` → 跳过，不重复派；已领满 → 跳过。

因为旅行时长约 1~4 小时，单次定时无法覆盖「派出 → 到达 → 领回」，所以默认 4 个巡检时段：`08:00` 派出，`12:30` / `16:45` 领奖或补派，`21:00` 兜底。重复执行由服务端状态保证幂等，不会重复领奖或重复占名额。

推送策略：旅行只在 `claimed`（领到奖励）、`departed`（成功派出）或异常时推送；`traveling` / 已领满等无动作巡检静默。4 次旅行巡检 + 1 次签到最多产生 5 条推送，正好在 Server 酱免费额度（5 条/天）内，没有余量；如果增加巡检时段，可能超出免费额度，建议开启 `PUSH_LEVEL=off` 或减少时段。

部署脚本会按 `config.json` 自动创建/更新 `travel-1`…`travel-N` 触发器，并清理多余的旧旅行触发器（只删 `travel_trigger_prefix` 前缀的定时触发器，不动其他触发器）。

本地手动测试旅行分支（需先设置环境变量，例如 `export $(grep -v '^#' env.txt | xargs)` 后）：

```bash
WB_TASK=travel python3 index.py
```

---

## 环境变量

`deploy_scf.py` 从环境变量读，没有的从 `env.txt` 补。适合 CI 或脚本化部署：

| Key | 必填 | 说明 |
|---|---|---|
| `WB_REFRESH_TOKEN` | ✅ | `login.py` 拿到的 refreshToken，30 天有效 |
| `WB_USER_ID` | 建议 | uid，`login.py --save` 会自动写入 |
| `WB_ACCESS_TOKEN` | 可选 | 仅当 refreshToken 换不出令牌时用作兜底 |
| `SERVERCHAN_KEY` | 推送用 | Server 酱 SendKey，`SCT` 开头 |
| `PUSH_LEVEL` | 可选 | `action`（默认）/ `off`；`off` 时签到和旅行都不推送 |
| `WB_INTL` | 可选 | 填 `1` 表示国际版 WorkBuddy AI |
| `WB_TASK` | 可选 | `checkin` / `travel`，手动指定本次任务；不填按触发器名判断。仅建议本地测试时临时设置，如果在函数控制台长期设置会强制所有触发器都执行同一任务 |
| `TRAVEL_LOCATION_ID` | 可选 | 旅行地点 `0` 随机、`1` 咖啡馆、`2` 商场店铺、`3` 健身房、`4` 古镇客栈（部署时由 `config.json` 注入，以 `config.json` 为准） |
| `TRAVEL_TRIGGER_PREFIX` | 可选 | 旅行触发器名前缀，默认 `travel`（部署时由 `config.json` 注入，以 `config.json` 为准） |
| `TENCENT_SECRET_ID` | 脚本用 | 腾讯云 SecretId |
| `TENCENT_SECRET_KEY` | 脚本用 | 腾讯云 SecretKey |

`WB_INTL`、`WB_TASK`、`TRAVEL_LOCATION_ID`、`TRAVEL_TRIGGER_PREFIX` 和 `PUSH_LEVEL` 只影响函数运行；最后两个腾讯云密钥影响部署脚本。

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

默认 60 秒。单个 HTTP 请求超时 6 秒，旅行一次巡检最多 6～8 个串行请求，正常几百毫秒到 2 秒完成，最坏情况也留有余量。不要把 `timeout_s` 调回 30 以下。

### 费用

云函数 SCF 每月免费 100 万次调用 + 40 万 GBs，每天 1 次签到 + 4 次旅行巡检，完全在额度内，不产生费用。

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
| `index.py` | 函数代码，入口 `main_handler`（签到 + 旅行巡检），零依赖 |
| `login.py` | 设备码授权登录，拿 refreshToken |
| `deploy_scf.py` | 一键部署到腾讯云 SCF（函数代码、环境变量、签到/旅行定时触发器） |
| `config.json` | 签到时间、旅行巡检时间、地点、地域、函数名等配置 |
| `requirements.txt` | 部署脚本的依赖（腾讯云 SDK） |
| `env.txt` | **本地凭据，不入库**，`login.py --save` 授权成功时生成 |

---

## 免责

仅供个人学习与自用。签到活动规则由 WorkBuddy 官方决定并可能随时变更，使用风险自负。
