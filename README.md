# WorkBuddy 签到 —— 腾讯云函数 SCF 部署步骤

不用电脑、不用开任何设备。腾讯云函数每天 9:00 自动跑，结果推到微信。

**完全无状态**：每次运行现换 accessToken，不落盘、不依赖任何存储。

---

## 零、先确认

- 有一个能登录腾讯云的微信 / QQ
- 账号已完成**实名认证**（个人认证：身份证 + 人脸识别，必须做，否则建不了函数）

---

## 一、开通云函数

1. 打开 https://console.cloud.tencent.com/scf
2. 微信扫码登录（没注册过会引导注册）
3. 首次进入会提示开通服务，点**开通**
4. 如果卡在实名认证，去 https://console.cloud.tencent.com/developer 做认证

---

## 二、创建函数

1. 左侧 **函数管理** → **函数列表** → 顶部 **新建**
2. 选 **从头开始**
3. 按下表填写：

| 项 | 值 |
|---|---|
| 函数类型 | 事件函数 |
| 函数名称 | `workbuddy-checkin` |
| 地域 | 选离你近的，如 `广州` 或 `上海` |
| 运行环境 | **Python 3.9**（3.10 / 3.12 也行） |
| 提交方法 | **本地上传 ZIP 包** |
| 函数代码 | 上传本目录的 `workbuddy-scf.zip` |
| 执行方法 | `index.main_handler` |

4. 展开 **高级配置**：

| 项 | 值 |
|---|---|
| 内存 | 128 MB |
| 超时时间 | 30 秒 |
| 初始化超时 | 10 秒 |
| 环境变量 | 见下一步 |

5. 点 **完成**

---

## 三、填环境变量

创建后在 **函数配置** → **编辑** → **环境变量**，加这几条：

| Key | Value | 必填 |
|---|---|---|
| `WB_REFRESH_TOKEN` | 见 `env.txt` | ✅ |
| `WB_USER_ID` | 见 `env.txt` | 建议填 |
| `SERVERCHAN_KEY` | 见 `env.txt` | 方糖 SendKey |
| `PUSH_LEVEL` | `action` | 可选 |

> `env.txt` 里就是这三个值，直接整行复制，别漏字符。
> `WB_REFRESH_TOKEN` 是 1600 多字符的 JWT，复制时注意不要断行。

保存。

---

## 四、配定时触发器

1. 函数页 → **触发器管理** → **创建触发器**
2. 按下表填：

| 项 | 值 |
|---|---|
| 触发方式 | **定时触发** |
| 触发器名称 | `daily-9am` |
| Cron 表达式 | `0 0 9 * * * *` |
| 附加信息 | 留空 |

3. 保存

**关于 Cron**：腾讯云 SCF 用 7 个字段，顺序是

```
秒 分 时 日 月 星期 年
0  0  9  *  *  *     *     ← 每天 09:00:00
```

时区默认 **UTC+8（北京时间）**，不用换算。

> 如果界面给了可视化编辑器，直接选「每天 09:00」即可。

---

## 五、测试

1. 函数页 → **函数代码** → 右上角 **测试**
2. 测试模板选「空事件」→ **测试运行**
3. 看**返回结果**，应该是：

```json
{
  "status": "ok",
  "action": "skip_already_signed",
  "time": "2026-12-20 11:12:53",
  "streak_days": 25,
  "today_credit": 100,
  "msg": "今日已签到，无需重复领取",
  "push": "ok: pushid=76731148"
}
```

| action | 含义 |
|---|---|
| `claimed` | 领到了，+100 积分 |
| `skip_already_signed` | 今天已签过，正常 |
| `error` | 失败，看 `msg` |

`push` 那行 `ok: pushid=...` 表示微信推送已发出。

4. 也可以在 **日志查询** 里看完整输出

---

## 六、验证自动运行

触发器建好后，第二天 09:00 会自动跑。想立刻确认触发器生效：

- **触发器管理** 里能看到 `daily-9am`，状态正常
- 第二天看 **日志查询** 有没有 09:00 的调用记录
- 微信有没有收到 `WB ✅ 签到成功 +100 · 连签26天`

---

## 七、日常维护

### 唯一要做的：每 30 天换一次 refreshToken

`refreshToken` 有效期 30 天。到期后函数会返回：

```json
{"status": "error", "msg": "拿不到 accessToken，refreshToken 可能已过期"}
```

微信也会收到 `WB ❌ 签到失败`。

换法：

1. 在任意能跑 curl 的地方重新走设备码授权（步骤见下）
2. 拿到新的 `refreshToken`
3. 腾讯云 → 函数配置 → 环境变量 → 改 `WB_REFRESH_TOKEN` → 保存

**重新拿 refreshToken**：

```bash
# ① 拿授权链接
curl -s -X POST 'https://copilot.tencent.com/v2/plugin/auth/state?platform=CLI' \
  -H 'User-Agent: CLI/2.63.2 CodeBuddy/2.63.2' \
  -H 'Content-Type: application/json' -d '{}'
# → {"data":{"state":"<STATE>","authUrl":"https://copilot.tencent.com/login?platform=CLI&state=<STATE>"}}

# ② authUrl 发到微信，在微信里点开授权

# ③ 换令牌
curl -s "https://copilot.tencent.com/v2/plugin/auth/token?state=<STATE>" \
  -H 'User-Agent: CLI/2.63.2 CodeBuddy/2.63.2'
```

> 一定要在**微信里**点开授权链接，浏览器会被跳去小程序卡住。

### 免费额度

腾讯云 SCF 每月免费：

- 100 万次调用
- 40 万 GBs 资源使用量

每天 1 次 × 128MB × 约 2 秒 ≈ 每天 0.00007 GBs，**用不到额度的万分之一**，不会产生任何费用。

### 出问题看哪里

| 现象 | 排查 |
|---|---|
| 函数超时 | 超时时间调到 30 秒 |
| `拿不到 accessToken` | refreshToken 过期，重换 |
| `令牌失效` | accessToken 被拒，重换 refreshToken |
| 没收到微信 | 检查 `SERVERCHAN_KEY` 是否 `SCT` 开头、额度是否用完（免费 5 条/天） |
| 触发器没跑 | 触发器管理里确认状态、Cron 是否正确 |

---

## 文件

| 文件 | 说明 |
|---|---|
| `index.py` | 函数代码，入口 `main_handler` |
| `workbuddy-scf.zip` | 上传用的部署包 |
| `env.txt` | 环境变量值，**填完就删** |
