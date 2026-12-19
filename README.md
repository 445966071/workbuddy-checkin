# WorkBuddy 云端每日签到（C 方案 · GitHub Actions）

不用电脑、不用开机、不用挂任何设备。GitHub 免费 runner 每天定时跑，结果推送到**微信（Server 酱）**。

已实测通过（2026-12-19，账号「豆粉」，连签 24 天）。

---

## 你需要准备

| 项 | 从哪来 | 说明 |
|---|---|---|
| GitHub 账号 | 已有 | 免费版即可 |
| `WB_ACCESS_TOKEN` | 本目录 `secrets.txt` | 28 天有效 |
| `WB_REFRESH_TOKEN` | 本目录 `secrets.txt` | 30 天，自动滚动 |
| `WB_USER_ID` | 本目录 `secrets.txt` | uid |
| `SERVERCHAN_KEY` | [sct.ftqq.com](https://sct.ftqq.com) 微信扫码 | `SCT` 开头，免费约 5 条/天 |

> ⚠️ `secrets.txt` 里是真实凭据。填完 Secret 后请销毁，别提交、别截图、别发群。

---

## 部署（手机浏览器就能做完，5 分钟）

### 1. 建仓库

GitHub 网页 → 右上 `+` → **New repository**

- Repository name：`workbuddy-checkin`
- 可见性：**Public**（⚠️ 免费账号下**私有仓库的 schedule 不触发**，必须 public）
- 勾 **Add a README file**
- Create

### 2. 上传两个文件

在仓库页 → **Add file** → **Upload files**，上传：

```
checkin.py
.github/workflows/checkin.yml
```

上传 `.github/workflows/checkin.yml` 时注意路径要一字不差（GitHub 网页上传时可以直接把文件名框里填 `.github/workflows/checkin.yml`，会自动建目录）。

也可以直接拖整个目录，或者用本目录的 `workbuddy-checkin.zip` 解压后一起传。

Commit changes。

### 3. 加 4 个 Secret

仓库 → **Settings** → 左侧 **Secrets and variables** → **Actions** → **New repository secret**

| Name | Secret |
|---|---|
| `WB_ACCESS_TOKEN` | secrets.txt 里 `WB_ACCESS_TOKEN=` 后面那一整行 |
| `WB_REFRESH_TOKEN` | 同上，`WB_REFRESH_TOKEN=` 后面 |
| `WB_USER_ID` | 同上 |
| `SERVERCHAN_KEY` | 你的 `SCT...` SendKey |

每个填完点 **Add secret**。名字必须一字不差。

### 4. 先测一次

仓库 → **Actions** 标签 → 左侧 **WorkBuddy 每日签到** → 右侧 **Run workflow** → 勾上 `force_notify` → **Run workflow**

等约 30 秒，日志里应该看到：

```json
{"status": "ok", "action": "skip_already_signed", "msg": "今日已签到，无需重复领取", ...}
```

`skip_already_signed` = 今天已签过，正常；`claimed` = 领到了；`error` = 看 msg。

勾了 `force_notify` 的话，微信会收到一条测试推送 —— 收到就说明 Server 酱通了。

### 5. 完成

之后每天自动跑，微信收结果，你什么都不用管。

---

## 定时规则

| 北京时间 | cron | 说明 |
|---|---|---|
| **09:00** | `0 1 * * *` | 每天一次 |

签到接口幂等：先查状态，没签才领，多跑不会重复领也不会刷错。

手动跑：仓库 → Actions → WorkBuddy 每日签到 → Run workflow。

---

## 推送策略

由 `PUSH_LEVEL` 控制，默认 `action`：

| 值 | 什么时候推 |
|---|---|
| `action`（默认） | 每天**至少一条**（首次汇报）；领到积分、出错时额外推 |
| `all` | 每次跑都推（测试用） |
| `off` | 完全不推 |

`action` 模式的实际行为：

- **09:00 主跑** — 无论「领到了」还是「今天已签」，都会推一条，你知道今天签没签
- **12:00 兜底** — 当天已经推过且结果还是「已签」，就静默不推；只有 9 点那次失败、这里补签成功，或者出错，才会再推

推送日期记在 Actions Cache 的 `push_date` 字段里，小数点级别的精确到天。

Server 酱免费额度约 5 条/天，正常一天 1 条，够用。

推送长相 —— **标题自带结论，微信通知栏不点开就能看**：

| 场景 | 微信里显示的通知内容 |
|---|---|
| 领到积分 | `设备收信·[1/5]WB ✅ 签到成功 +100 · 连签25天` |
| 今天已签 | `设备收信·[1/5]WB ☑️ 今日已签 · 连签24天` |
| 出错 | `设备收信·[1/5]WB ❌ 签到失败` |

点开正文还有时间、积分、连签天数的明细：

```
**领取成功：+100 积分，连续 25 天**
- 时间：2026-12-19 09:00:12
- 本次积分：+100
- 连续签到：25 天
```

---

## 令牌自动续期（重点）

`refreshToken` 30 天到期，但脚本每次运行都会用它换新的，并把新令牌存进 **Actions Cache**：

```
Secret 里的旧令牌（兜底）
        ↓ restore
Cache 里的滚动令牌（优先，最新）
        ↓ 运行后 refresh
新令牌 → GITHUB_OUTPUT → 写回 Cache
```

所以只要**至少每 30 天跑一次**（每天 3 次定时，正常不会断），令牌就永久滚动，不需要你手动换 Secret。

Cache 丢了也不怕 —— 自动回落到 Secret 里的旧值，只要那个还没过期。

### 什么时候需要重新导出

微信收到 `令牌失效` / `refreshToken 被拒绝` 推送时：

1. 在本机跑 `python3 wb_checkin.py login`（A 方案脚本，还留着）
2. 微信点链接授权
3. 把新的 `accessToken` / `refreshToken` 更新到 Secret

或者把 `WB_REFRESH_TOKEN` 换成新的就行，`WB_ACCESS_TOKEN` 可留可不留。

---

## 仓库推荐（如果你不想自己搭）

| 仓库 | 特点 |
|---|---|
| [qq517785990/workbuddy_auto_checkin](https://github.com/qq517785990/workbuddy_auto_checkin) | Actions + 金山文档双方案，含猫猫旅行 |
| [ArkURL/workbuddy-daily-sign](https://github.com/ArkURL/workbuddy-daily-sign) | 多账号、Cache 续期、失败开 Issue、Go 工具查余额 |
| [su9566890-max/workbuddy-auto](https://github.com/su9566890-max/workbuddy-auto) | 功能最全：签到+猫猫+成长中心+每天对话保活；文档最细 |
| [WenQQ6/auto-signin](https://github.com/WenQQ6/auto-signin) | 飞书卡片推送、失败隔离 |

本目录这套是**精简版**：只有签到 + Server 酱，代码短、可审、不带额外依赖。

---

## 本目录文件

- `checkin.py` — 签到主脚本（纯标准库）
- `.github/workflows/checkin.yml` — Actions 定时配置
- `secrets.txt` — 你的三个凭据，**填完 Secret 就删掉**
- `README.md` — 本文件

---

## 自检记录（交付前已完成）

| 检查项 | 结果 |
|---|---|
| 语法 | `py_compile` 通过 |
| 无凭据分支 | 报错退出码 1，给出明确提示 |
| 真实令牌签到 | ✅ `skip_already_signed`，连签 24 天，退出码 0 |
| 令牌续期 | ✅ 成功换新（exp 07:18 → 07:28），新值写入 Cache |
| Server 酱参数 | ✅ 未配置时 `skipped` 不报错；`eyJ`/非 `SCT` 前缀会提示形态错误 |
| 日志脱敏 | ✅ `::add-mask::` 对 access/refresh/key 全部生效 |
| 未验证项 | GitHub 端实际运行（需要你建仓库、填 Secret 后才能验） |
