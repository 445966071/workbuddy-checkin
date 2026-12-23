# 变更说明：新增「派喵喵旅行」云上任务并部署到腾讯云 SCF

- 日期：2026-12-23
- 范围：`index.py`、`deploy_scf.py`、`login.py`、`config.json`、`README.md`、`env.txt`（本地，已 gitignore）
- 线上函数：腾讯云 SCF `workbuddy-checkin`（地域 `ap-beijing`）

## 一、背景与目标

原项目只有每日签到。本次把「派喵喵旅行」做成同一个云函数里的独立任务：复用现有凭据与函数，不新增密钥；签到行为保持不变。同时在部署脚本、登录脚本里修掉审查发现的缺陷，并完成真实云端部署。

## 二、线上实际变更（已执行）

| 项 | 变更前 | 变更后 |
|---|---|---|
| 函数代码 | 只有签到逻辑（2026-12-21 版） | 最新 `index.py`（签到 + 旅行） |
| 超时 | 30 秒 | **60 秒** |
| 内存 | 128 MB | 128 MB（不变） |
| 运行环境 / 入口 | Python 3.9 / `index.main_handler` | 不变 |
| 日志投递 | 关闭 | 关闭（不变，不产生 CLS 费用） |
| 环境变量 | `WB_REFRESH_TOKEN`、`WB_USER_ID`、`SERVERCHAN_KEY` | 保留原值，新增 `TRAVEL_LOCATION_ID=0`、`TRAVEL_TRIGGER_PREFIX=travel` |
| 定时触发器 | 仅 `daily-checkin` | `daily-checkin` + `travel-1` ~ `travel-4` 共 5 个 |

触发器明细（均 timer 类型）：

| 名称 | cron | 北京时间 | 作用 |
|---|---|---|---|
| `daily-checkin` | `0 0 9 * * * *` | 每天 09:00 | 每日签到 |
| `travel-1` | `0 0 8 * * * *` | 每天 08:00 | 旅行巡检 |
| `travel-2` | `0 30 12 * * * *` | 每天 12:30 | 旅行巡检 |
| `travel-3` | `0 45 16 * * * *` | 每天 16:45 | 旅行巡检 |
| `travel-4` | `0 0 21 * * * *` | 每天 21:00 | 旅行巡检 |

部署方式：`pip install tencentcloud-sdk-python-scf` 后执行 `python deploy_scf.py --invoke`（凭据来自本地 `env.txt`）。

## 三、代码改动

### 1. `index.py`（新增旅行任务 + 清理）

**新增旅行任务**
- 接口前缀：`https://www.workbuddy.cn/activity/growth/buddy/travel`，复用 `WB_REFRESH_TOKEN` 换取的 Bearer accessToken。
- 状态机（`travel()`）：
  - `arrived`：领取奖励（`/claim`）。先发空体；仅当 HTTP 400/422 或响应提示含 `record` / `missing` / `参数` 时，依次带 `record_id`、`recordId` 重试；响应消息提示“已领”/“already”时视为已领满，不报错。
  - 领取后重新查询状态；未达每日上限且状态为 `idle` 时立即再派出（动作 `claimed_departed`）。
  - `idle` 且 `daily_limit_reached=false`：读取服务端地点配置（`/config`，读取失败回退内置 4 个地点），按 `TRAVEL_LOCATION_ID` 选择（`0` 随机、`1-4` 固定），调用 `/depart`。
  - `traveling`：只计算剩余时间，不发写请求，巡检静默。
  - 已领满：跳过，静默。
  - `state` 为空或未知：视为状态异常，本轮跳过，**不再按 `idle` 误派出**。
- 任务分发（`resolve_task()`）：事件字段 `task` > 环境变量 `WB_TASK` > 触发器名（严格等于 `TRAVEL_TRIGGER_PREFIX` 或以 `前缀-` 开头）> 默认 `checkin`。不再用 `"travel" in 名称` 这类模糊匹配。
- 推送：
  - `should_push_travel()`：仅在 `claimed` / `departed` / `claimed_departed` / 出错时推送；旅行中、已领满静默，避免消耗 Server 酱免费额度。
  - `build_travel_title()` 生成带结论的标题。
  - `send_serverchan()` 增加对非字典 JSON 响应的保护，不再抛 `AttributeError`。

**可靠性修复**
- 单请求超时 `TIMEOUT` 从 10 秒降到 6 秒，配合函数超时 60 秒，给多请求串行留出余量。
- 领取请求仅在 HTTP 400/422 或提示缺 `record_id` 时重试，500 / 业务失败 / 401 不再重复请求。
- 401/403 统一提示“令牌失效”。

**清理**
- `should_push()` 去掉未使用的参数。
- 去掉多处 `ok(env)` 之后重复的 `env.get("code") in (0, None)` 判断。

### 2. `deploy_scf.py`（配置、校验、触发器对齐）

- 新增配置项：`travel_times`（默认 4 个时间，`[]` 可关闭旅行）、`travel_location_id`（`0-4`）、`travel_trigger_prefix`（默认 `travel`）。
- `DEFAULT_CONFIG.timeout_s` 从 30 改为 60。
- 新增配置校验：
  - `travel_times` 必须是数组，时间格式非法直接退出；按规范化后的 cron 去重（`8:00` 与 `08:00` 只建一个）。
  - `travel_location_id` 仅允许 `0-4`。
  - 签到触发器名不得与 `travel-N` 重名。
- 新增 `parse_travel_specs()`、`parse_travel_location()`。
- 触发器管理重构为 `reconcile_triggers()`：创建缺失、更新变化、清理多余旅行触发器；通过线上环境变量里的旧前缀识别并清理改前缀前的旧触发器，不碰手工创建的其他触发器。
- `function_exists()` 改为分页遍历，函数数超过 100 也不会误判。
- `trigger_cron()` 解析 `ListTriggers` 返回的 `{"cron":"..."}`，修复此前每次部署都删掉重建触发器的问题，重复部署真正幂等。
- 环境变量：
  - `ENV_KEYS` 移除实际由 `config.json` 注入的 `TRAVEL_LOCATION_ID`、`TRAVEL_TRIGGER_PREFIX`，消除死代码。
  - 新增 `is_placeholder()`：忽略 `env.txt` 里“你的xxx”这类占位符，避免误覆盖线上真实值。
  - 新增 `_env_file_value()`：`TENCENT_SECRET_ID/KEY` 也可从 `env.txt` 读取，无需交互输入。
  - 对已存在的函数，先读取线上环境变量作兜底再合并，只补充不覆盖。
- `time_to_cron()` 报错文案改为通用“时间要写成 HH:MM”。

### 3. `login.py`

- 轮询授权状态遇到 HTTP 401/403/404 立即失败退出，不再空等到超时。
- `--save` 写入 `env.txt` 时，没取到 uid 会删除旧 `WB_USER_ID`；国际版写 `WB_INTL=1`，国内版清掉该行。

### 4. `config.json`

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

### 5. `README.md`

同步更新：旅行任务与部署步骤、60 秒超时、地点与触发器前缀配置、前缀变更自动清理、每日最多 5 条推送（1 次签到 + 4 次旅行，正好用满 Server 酱免费额度）、`WB_TASK` 不应长期设置。

### 6. `env.txt`（本地，未纳入版本管理）

已补齐为线上真实值：`TENCENT_SECRET_ID`、`TENCENT_SECRET_KEY`、`WB_REFRESH_TOKEN`、`WB_USER_ID`、`SERVERCHAN_KEY`，并保留可选项注释（`WB_INTL`、`PUSH_LEVEL`、`WB_ACCESS_TOKEN`）。旅行地点与前缀仍由 `config.json` 控制。

## 四、验证记录

- `py_compile` 通过：`index.py`、`deploy_scf.py`、`login.py`；`git diff --check` 无空白错误。
- 本地模拟接口回归（全部通过）：空闲派出、到达领奖（含 `record_id` 重试）、领奖 500 不重试、业务失败不重试、空状态跳过、旅行中静默、已领满跳过、领奖后再派出、已领取分支、401 令牌失效、严格触发器分发、签到回归、Server 酱非对象响应。
- 部署脚本测试通过：配置校验、时间去重、非法配置退出、触发器重名拦截、函数分页、读取线上环境变量、触发器新增/更新/清理、前缀迁移清理、关闭旅行清理、重复部署幂等。
- 登录脚本测试通过：`env.txt` 写入与字段清理、404 时提前中止轮询。
- 云端验证：
  - 迭代触发签到：`status=ok`、`action=skip_already_signed`、连续签到 28 天、推送成功（`pushid=77559402`）。
  - 用线上环境变量执行旅行任务：`action=skip_limit`，状态 `traveling`，目的地「职场的朋友演播厅」，今日已领满，剩余约 3 小时 15 分到达；取令牌、状态查询、状态机均正常。
  - 二次部署确认触发器全部返回“未变”，幂等成立。

## 五、遗留事项与注意

1. `AKID...` 密钥曾在聊天中出现，建议到腾讯云控制台禁用或轮换；最好使用仅授予 SCF 权限（如 `QcloudSCFFullAccess`）的子账号密钥。
2. `env.txt` 现已含真实密钥与 refreshToken，确认不要提交到仓库（`.gitignore` 已忽略）。
3. `WB_REFRESH_TOKEN` 约 30 天过期；过期后重新运行 `python login.py --save`，把新值填入 `env.txt` 并重新执行 `python deploy_scf.py`。
4. 推送额度：每天最多 1 次签到 + 4 次旅行 = 5 条，正好等于 Server 酱免费额度，没有余量；如再增加巡检次数会超额。
5. 本次本地改动尚未提交 git。
