# WorkBuddy 云端每日签到

不用电脑、不用开机、不用挂任何设备。GitHub Actions 免费 runner 每天定时跑，结果推到**微信（Server 酱）**。

签到接口本身只要一个 `accessToken`；这套方案的核心是用官方 CLI 的**设备码授权**拿令牌——手机微信点一次链接就行，不需要 WorkBuddy 桌面端。

- 纯 Python 标准库，无第三方依赖
- 令牌自动续期，存进 Actions Cache 滚动
- 每天一条推送，标题自带结论
- 签到幂等：先查状态，没签才领，多跑不会重复领

---

## 快速开始

### 1. Fork 或新建仓库

**Public**（免费账号下**私有仓库的 schedule 不触发**）。

### 2. 放两个文件

```
checkin.py
.github/workflows/checkin.yml
```

### 3. 拿凭据

设备码授权，全程不需要电脑。在任意能跑 curl 的终端：

```bash
# ① 拿授权链接
curl -s -X POST 'https://copilot.tencent.com/v2/plugin/auth/state?platform=CLI' \
  -H 'User-Agent: CLI/2.63.2 CodeBuddy/2.63.2' \
  -H 'Content-Type: application/json' -d '{}'
# → {"data":{"state":"<STATE>","authUrl":"https://copilot.tencent.com/login?platform=CLI&state=<STATE>"}}

# ② 把 authUrl 发到微信（文件传输助手也行），在微信里点开，
#    登录 WorkBuddy 后点「授权」

# ③ 换令牌（授权成功前会一直返回非 0 code，属于正常）
curl -s "https://copilot.tencent.com/v2/plugin/auth/token?state=<STATE>" \
  -H 'User-Agent: CLI/2.63.2 CodeBuddy/2.63.2'
# → {"data":{"accessToken":"eyJ...","refreshToken":"eyJ...","expiresIn":2419200,"domain":"www.codebuddy.cn"}}

# ④ 顺手拿 uid（可选）
curl -s "https://copilot.tencent.com/v2/plugin/login/account?state=<STATE>" \
  -H "Authorization: Bearer <accessToken>"
```

> ⚠️ **授权链接一定要在微信里点开**。手机浏览器会被跳去小程序，授权走不完，表现为一直卡住。
>
> 国际版 WorkBuddy AI 把域名换成 `https://www.workbuddy.ai`，并在仓库 **Settings → Secrets and variables → Actions → Variables** 建一个 `WB_INTL` = `1`。

### 4. 加 Secret

仓库 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**

| Name | 值 |
|---|---|
| `WB_ACCESS_TOKEN` | 上一步的 `accessToken` |
| `WB_REFRESH_TOKEN` | 上一步的 `refreshToken` |
| `WB_USER_ID` | `uid`（可不填） |
| `SERVERCHAN_KEY` | [sct.ftqq.com](https://sct.ftqq.com) 微信扫码拿，`SCT` 开头 |

### 5. 测一次

仓库 → **Actions** → **WorkBuddy 每日签到** → **Run workflow**（勾 `force_notify` 可强制推一条）

日志里看到这些就是通了：

```json
{"status": "ok", "action": "skip_already_signed", "streak_days": 24, "today_credit": 100, "msg": "今日已签到，无需重复领取"}
```

| action | 含义 |
|---|---|
| `claimed` | 领到了 |
| `skip_already_signed` | 今天已签过，正常 |
| `error` | 失败，看 `msg` |

---

## 定时

| 北京时间 | cron | 作用 |
|---|---|---|
| 09:00 | `0 1 * * *` | 主跑 |
| 12:00 | `0 4 * * *` | 兜底 |

GitHub 原生 cron 是 best-effort，通常延迟几十秒到几分钟，偶尔更久——但当天仍会执行，签到按天算，晚点不影响。

---

## 推送

默认 `PUSH_LEVEL=action`：

- **09:00 主跑** → 无论「领到了」还是「今天已签」都推一条，你知道今天签没签
- **12:00 兜底** → 当天已推过且结果仍是「已签」就静默；只有补签成功或出错才再推

推送日期记在 Cache 的 `push_date`，保证一天最多一条日常推送。

| `PUSH_LEVEL` | 行为 |
|---|---|
| `action`（默认） | 每天至少一条，领到 / 出错时额外推 |
| `all` | 每次跑都推（测试用） |
| `off` | 完全不推 |

**标题自带结论，微信通知栏不点开就能看：**

| 场景 | 通知栏显示 |
|---|---|
| 领到积分 | `WB ✅ 签到成功 +100 · 连签25天` |
| 今天已签 | `WB ☑️ 今日已签 · 连签24天` |
| 出错 | `WB ❌ 签到失败` |

点开还有明细：时间、本次积分、连续天数。

---

## 令牌自动续期

`refreshToken` 30 天到期，脚本每次运行都会用它换新，并把新令牌写回 **Actions Cache**：

```
Secret 里的旧令牌（兜底）
        ↓ restore（优先用 Cache 里的）
Cache 里的滚动令牌（最新）
        ↓ 运行后续期
新令牌 → GITHUB_OUTPUT → 写回 Cache
```

只要**至少每 30 天跑一次**（每天定时，正常不会断），令牌就自动滚动，不需要手动换 Secret。

Cache 过期或丢失也不怕——自动回落到 Secret 里的旧值，只要那个还没过期。

### 什么时候需要重拿凭据

微信收到 `WB ❌ 签到失败` 且日志提示令牌失效时，重跑一次上面的设备码流程，把新的 `accessToken` / `refreshToken` 更新到 Secret。

只更新 `WB_REFRESH_TOKEN` 通常就够，`WB_ACCESS_TOKEN` 可留可不留。

---

## 常见问题

**能多账号吗？**
这套是单账号精简版。多账号看下面的同类项目。

**私有仓库为什么不行？**
GitHub 免费账号下，私有仓库的 `schedule` 事件不触发。要么仓库 public，要么升级 Pro 或改用外部定时器触发 `workflow_dispatch`。

**日志会不会泄露令牌？**
脚本对所有令牌执行 `::add-mask::`，日志里显示为 `***`。公开仓库的 Actions 日志只可见签到结果（连签天数、积分），不含任何凭据。

**fork 我的人能拿到 Secret 吗？**
不能。GitHub 不向 fork 的 `pull_request` 提供 secrets，`workflow_dispatch` 也只有仓库协作者能触发。

**签到会被判定异常吗？**
脚本只调用官方两条接口，幂等且频率极低（每天 2 次）。但活动规则由 WorkBuddy 官方决定，自行评估。

---

## 同类项目

| 仓库 | 特点 |
|---|---|
| [qq517785990/workbuddy_auto_checkin](https://github.com/qq517785990/workbuddy_auto_checkin) | Actions + 金山文档双方案，含猫猫旅行 |
| [ArkURL/workbuddy-daily-sign](https://github.com/ArkURL/workbuddy-daily-sign) | 多账号、Cache 续期、失败开 Issue、Go 工具查余额 |
| [su9566890-max/workbuddy-auto](https://github.com/su9566890-max/workbuddy-auto) | 功能最全：签到 + 猫猫 + 成长中心 + 每天对话保活 |
| [WenQQ6/auto-signin](https://github.com/WenQQ6/auto-signin) | 飞书卡片推送、失败隔离 |
| [SuYouRyo/dsh-workbuddy-connect](https://github.com/SuYouRyo/dsh-workbuddy-connect) | DSH 插件，设备码登录，`device-login.ts` 是协议最干净的参考 |
| [88lin/workbuddy-cloud-signin](https://github.com/88lin/workbuddy-cloud-signin) | 面向云端沙箱的一键配置 |

本项目是**精简版**：只有签到 + Server 酱，代码短、可审、无额外依赖。

---

## 文件

| 文件 | 说明 |
|---|---|
| `checkin.py` | 签到主脚本 |
| `.github/workflows/checkin.yml` | Actions 定时配置 |

---

## 免责

仅供个人学习与自用。签到活动规则由 WorkBuddy 官方决定并可能随时变更，使用风险自负。
