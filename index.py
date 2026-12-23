# -*- coding: utf-8 -*-
"""
WorkBuddy 每日签到 —— 腾讯云函数 SCF 版

入口：index.main_handler
运行时：Python 3.8 及以上，纯标准库，无需依赖

环境变量（在函数配置里设置）：
  WB_REFRESH_TOKEN   必填，用设备码授权拿到的 refreshToken
  WB_ACCESS_TOKEN    可选，兜底用的 accessToken
  WB_USER_ID         可选，uid
  SERVERCHAN_KEY     可选，Server 酱 SendKey（SCT 开头）
  PUSH_LEVEL         可选，off 才静默；不填或其它值都会推送
  WB_INTL            可选，填 1 表示国际版 WorkBuddy AI
  WB_TASK            可选，checkin / travel；不填按触发器名判断（等于旅行前缀或以「前缀-」开头）
  TRAVEL_LOCATION_ID 可选，指定旅行地点 1-4；0 或不填为随机
  TRAVEL_TRIGGER_PREFIX 可选，旅行触发器名前缀，默认 travel

任务：
  checkin  每日签到（一次）
  travel   派喵喵旅行巡检（多次）：到达领奖 → 今日未领满且空闲则派出
无状态设计：refreshToken 可重复使用，每次运行现换 accessToken，
不落盘、不依赖任何存储。refreshToken 30 天有效，到期换一次环境变量。
"""
import json
import os
import random
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

CN = {
    "auth": "https://copilot.tencent.com",
    "origin": "https://www.codebuddy.cn",
    "billing": "https://www.codebuddy.cn",
    "travel": "https://www.workbuddy.cn",
}
INTL = {
    "auth": "https://www.workbuddy.ai",
    "origin": "https://www.workbuddy.ai",
    "billing": "https://www.workbuddy.ai",
    "travel": "https://www.workbuddy.ai",
}

STATUS_PATH = "/v2/billing/meter/checkin-activity-status"
CLAIM_PATH = "/v2/billing/meter/daily-checkin"
REFRESH_PATH = "/v2/plugin/auth/token/refresh"
TRAVEL_PREFIX = "/activity/growth/buddy/travel"
TRAVEL_FALLBACK_LOCATIONS = (
    {"id": 1, "name": "咖啡馆"},
    {"id": 2, "name": "商场店铺"},
    {"id": 3, "name": "健身房"},
    {"id": 4, "name": "古镇客栈"},
)

UA_CLI = "CLI/2.63.2 CodeBuddy/2.63.2"
UA_JOB = "WorkBuddy-SCF/1.0"
TIMEOUT = 6
ALREADY_CLAIMED = 10001


def now_cn():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def region():
    intl = os.environ.get("WB_INTL", "").strip().lower() in ("1", "true", "yes")
    return INTL if intl else CN


def request(url, method="GET", body=None, extra=None, token=None, uid=None,
            cli_ua=True):
    rg = region()
    hdrs = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": rg["origin"],
        "Referer": rg["origin"] + "/",
        "User-Agent": UA_CLI if cli_ua else UA_JOB,
    }
    if token:
        hdrs["Authorization"] = "Bearer " + token
    if uid:
        hdrs["X-User-Id"] = str(uid)
    if extra:
        hdrs.update(extra)
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        status = exc.code
    except Exception as exc:
        return {"code": -1, "msg": "network: %s" % exc, "data": {}, "_status": 0}
    try:
        parsed = json.loads(raw)
    except ValueError:
        snippet = " ".join(raw.split())[:120]
        return {"code": -1, "msg": "HTTP %d non-JSON: %s" % (status, snippet),
                "data": {}, "_status": status}
    if not isinstance(parsed, dict):
        return {"code": -1, "msg": "unexpected document", "data": {}, "_status": status}
    parsed["_status"] = status
    return parsed


def ok(env):
    st = env.get("_status") or 0
    return env.get("code") in (0, None) and 0 < int(st) < 400


def data_of(env):
    d = env.get("data")
    return d if isinstance(d, dict) else {}


def brief(env):
    msg = " ".join(str(env.get("msg") or "").split())[:100]
    return "code=%s msg=%s http=%s" % (env.get("code"), msg, env.get("_status"))


def refresh_access(refresh):
    """用 refreshToken 换一个新 accessToken。可重复使用，不落盘。"""
    if not refresh:
        return ""
    rg = region()
    extra = {
        "User-Agent": "WorkBuddy",
        "X-Refresh-Token": refresh,
        "X-Auth-Refresh-Source": "plugin",
    }
    if rg == CN:
        extra["X-Domain"] = "www.codebuddy.cn"
    env = request(rg["auth"] + REFRESH_PATH, "POST", {}, extra=extra, cli_ua=False)
    d = data_of(env)
    access = str(d.get("accessToken") or "")
    if ok(env) and access:
        return access
    print("[refresh] failed: %s" % brief(env))
    return ""


def checkin():
    refresh = os.environ.get("WB_REFRESH_TOKEN", "").strip()
    access = os.environ.get("WB_ACCESS_TOKEN", "").strip()
    uid = os.environ.get("WB_USER_ID", "").strip()

    if not refresh and not access:
        return {"status": "error", "action": "none", "time": now_cn(),
                "msg": "未配置 WB_REFRESH_TOKEN 或 WB_ACCESS_TOKEN"}

    if refresh:
        new_access = refresh_access(refresh)
        if new_access:
            access = new_access
    if not access:
        return {"status": "error", "action": "none", "time": now_cn(),
                "msg": "拿不到 accessToken，refreshToken 可能已过期"}

    rg = region()
    env = request(rg["billing"] + STATUS_PATH, "POST", {}, token=access, uid=uid,
                  cli_ua=False)

    if int(env.get("_status") or 0) in (401, 403):
        return {"status": "error", "action": "none", "time": now_cn(),
                "msg": "令牌失效（%s）" % brief(env)}
    if env.get("code") not in (0, None):
        return {"status": "error", "action": "status", "time": now_cn(),
                "msg": "状态查询失败：%s" % brief(env)}

    d = data_of(env)
    if d.get("today_checked_in") is True:
        return {"status": "ok", "action": "skip_already_signed", "time": now_cn(),
                "streak_days": d.get("streak_days"),
                "today_credit": d.get("today_credit"),
                "msg": "今日已签到，无需重复领取"}

    env = request(rg["billing"] + CLAIM_PATH, "POST", {}, token=access, uid=uid,
                  cli_ua=False)
    code = env.get("code")
    if int(env.get("_status") or 0) in (401, 403) or code in (401, 403):
        return {"status": "error", "action": "claim", "time": now_cn(),
                "msg": "领取时令牌失效（%s）" % brief(env)}
    if code == ALREADY_CLAIMED:
        return {"status": "ok", "action": "skip_already_signed", "time": now_cn(),
                "msg": "今日已签到（服务端幂等）"}
    if code not in (0, None):
        msg = str(env.get("msg") or "")
        if "已签" in msg or "already" in msg.lower():
            return {"status": "ok", "action": "skip_already_signed",
                    "time": now_cn(), "msg": "今日已签到"}
        return {"status": "error", "action": "claim", "time": now_cn(),
                "msg": "领取失败：%s" % brief(env)}

    cd = data_of(env)
    credit = cd.get("today_credit", cd.get("credit"))
    return {"status": "ok", "action": "claimed", "time": now_cn(),
            "credit": credit, "streak_days": cd.get("streak_days"),
            "msg": "领取成功：+%s 积分，连续 %s 天" % (credit, cd.get("streak_days"))}


def _as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _travel_request(base, path, method="GET", body=None, token=None, uid=None):
    extra = {
        "Origin": base,
        "Referer": base + "/profile/growth-center",
    }
    return request(base + TRAVEL_PREFIX + path, method, body, extra=extra,
                   token=token, uid=uid)


def _travel_status(base, token, uid):
    return _travel_request(base, "/status", "GET", token=token, uid=uid)


def _travel_error(msg, action="error", state=None):
    res = {"task": "travel", "status": "error", "action": action,
           "time": now_cn(), "msg": msg}
    if state:
        res["state"] = state
    return res


def _duration_text(seconds):
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    if hours:
        return "%d 小时 %d 分" % (hours, minutes)
    if minutes:
        return "%d 分钟" % minutes
    return "%d 秒" % seconds


def _travel_remaining(d):
    if str(d.get("state") or "").strip().lower() != "traveling":
        return None
    arrive = _as_int(d.get("arrive_at"))
    now = _as_int(d.get("server_now"))
    if arrive is None or now is None:
        return None
    return max(0, arrive - now)


def _travel_locations(base, token, uid):
    """地点配置读取失败时退回内置四个地点，不影响主流程。"""
    env = _travel_request(base, "/config", "GET", token=token, uid=uid)
    if ok(env):
        raw = data_of(env).get("locations")
        if isinstance(raw, list):
            locations = []
            for item in raw:
                if isinstance(item, dict) and item.get("id") is not None:
                    locations.append({"id": item.get("id"),
                                      "name": str(item.get("name") or "未知地点")})
            if locations:
                return locations
    return [dict(item) for item in TRAVEL_FALLBACK_LOCATIONS]


def _pick_location(locations):
    fixed = _as_int(os.environ.get("TRAVEL_LOCATION_ID", "").strip())
    if fixed and fixed > 0:
        for loc in locations:
            if _as_int(loc.get("id")) == fixed:
                return loc
        return {"id": fixed, "name": "地点%s" % fixed}
    return random.choice(locations)


def _claim_retry_hint(env):
    """仅在服务端提示缺少 record_id / 参数问题时才带 record_id 重试，避免 5xx 等无谓重复。"""
    status_code = int(env.get("_status") or 0)
    if status_code in (400, 422):
        return True
    text = str(env.get("msg") or "").lower()
    return any(word in text for word in ("record", "record_id", "missing", "参数"))


def _travel_claim(base, token, uid, record_id):
    """优先发空 body；若服务端要求 record_id 再带 record_id 重试。"""
    env = _travel_request(base, "/claim", "POST", {}, token=token, uid=uid)
    if ok(env) or record_id in (None, "") or not _claim_retry_hint(env):
        return env
    env = _travel_request(base, "/claim", "POST", {"record_id": record_id},
                          token=token, uid=uid)
    if ok(env) or not _claim_retry_hint(env):
        return env
    return _travel_request(base, "/claim", "POST", {"recordId": record_id},
                           token=token, uid=uid)


def travel():
    """派喵喵旅行状态机：到达先领奖，空闲且今日未达上限再派出。服务端状态为唯一权威。"""
    refresh = os.environ.get("WB_REFRESH_TOKEN", "").strip()
    access = os.environ.get("WB_ACCESS_TOKEN", "").strip()
    uid = os.environ.get("WB_USER_ID", "").strip()

    if not refresh and not access:
        return _travel_error("未配置 WB_REFRESH_TOKEN 或 WB_ACCESS_TOKEN")
    if refresh:
        new_access = refresh_access(refresh)
        if new_access:
            access = new_access
    if not access:
        return _travel_error("拿不到 accessToken，refreshToken 可能已过期")

    base = region()["travel"]
    env = _travel_status(base, access, uid)
    if int(env.get("_status") or 0) in (401, 403):
        return _travel_error("令牌失效（%s）" % brief(env))
    if not ok(env):
        return _travel_error("旅行状态查询失败：%s" % brief(env))

    data = data_of(env)
    actions = []
    messages = []
    warnings = []
    reward = None
    loc_name = ""

    state = str(data.get("state") or "").strip().lower()
    loc = data.get("location")
    if isinstance(loc, dict) and loc.get("name"):
        loc_name = str(loc.get("name"))

    if state == "arrived":
        cenv = _travel_claim(base, access, uid, data.get("record_id"))
        if ok(cenv):
            cd = data_of(cenv)
            reward = cd.get("reward_credit", data.get("reward_credit"))
            actions.append("claimed")
            messages.append("旅行归来，领取 %s 积分"
                            % ("+%s" % reward if reward is not None else "奖励"))
            # 领奖后重新读取状态，再决定是否还能派出
            renv = _travel_status(base, access, uid)
            if ok(renv):
                data = data_of(renv)
            else:
                warnings.append("领奖后状态刷新失败")
                data = None
        else:
            if int(cenv.get("_status") or 0) in (401, 403):
                return _travel_error("领取时令牌失效（%s）" % brief(cenv),
                                     action="claim_failed", state="arrived")
            text = str(cenv.get("msg") or "")
            if "已领" in text or "already" in text.lower():
                actions.append("skip_limit")
                messages.append("旅行奖励已领取")
                renv = _travel_status(base, access, uid)
                if ok(renv):
                    data = data_of(renv)
                else:
                    data = None
                    warnings.append("刷新状态失败：%s" % brief(renv))
            else:
                return _travel_error("领取旅行奖励失败：%s" % brief(cenv),
                                     action="claim_failed", state="arrived")

    # 未领奖时 data 为初始状态；领奖后 data 为刷新后的状态；None 表示刷新失败
    if data is not None:
        state2 = str(data.get("state") or "").strip().lower()
        limit = bool(data.get("daily_limit_reached"))
        if limit:
            if not actions:
                actions.append("skip_limit")
                messages.append("今日旅行奖励已领满，跳过")
            else:
                messages.append("今日旅行次数已用完")
        elif state2 == "idle":
            locations = _travel_locations(base, access, uid)
            chosen = _pick_location(locations)
            denv = _travel_request(base, "/depart", "POST",
                                   {"location_id": chosen.get("id")},
                                   token=access, uid=uid)
            if ok(denv):
                dd = data_of(denv)
                dloc = dd.get("location") if isinstance(dd.get("location"), dict) else {}
                dep_name = dloc.get("name") or chosen.get("name")
                loc_name = str(dep_name or "")
                actions.append("departed")
                messages.append("已派 Buddy 前往【%s】" % (loc_name or chosen.get("id")))
            else:
                if "claimed" in actions:
                    warnings.append("派遣失败：%s" % brief(denv))
                else:
                    return _travel_error("派遣旅行失败：%s" % brief(denv),
                                         action="depart_failed",
                                         state=state2 or "idle")
        elif state2 == "traveling":
            if not actions:
                actions.append("traveling")
                remain_text = _duration_text(_travel_remaining(data))
                messages.append("旅行中" + ("，约 %s后到达" % remain_text
                                             if remain_text else ""))
        else:
            if not actions:
                actions.append("skip")
                messages.append("旅行状态异常（%s），本轮不操作" % (state2 or "unknown"))

    # 最终状态查询，用于返回与推送展示
    fenv = _travel_status(base, access, uid)
    if ok(fenv):
        data = data_of(fenv)
        floc = data.get("location")
        if isinstance(floc, dict) and floc.get("name"):
            loc_name = str(floc.get("name"))
    else:
        warnings.append("最终状态查询失败")

    data = data if isinstance(data, dict) else {}
    f_state = str(data.get("state") or "").strip().lower()
    f_limit = bool(data.get("daily_limit_reached"))
    remaining = _travel_remaining(data)

    if "claimed" in actions and "departed" in actions:
        action = "claimed_departed"
    elif "claimed" in actions:
        action = "claimed"
    elif "departed" in actions:
        action = "departed"
    elif "skip_limit" in actions:
        action = "skip_limit"
    elif "traveling" in actions:
        action = "traveling"
    elif "skip" in actions:
        action = "skip"
    else:
        action = "none"

    msg = "；".join(messages) or "旅行状态已检查"
    if warnings:
        msg += "（%s）" % "；".join(warnings)

    result = {
        "task": "travel",
        "status": "ok",
        "action": action,
        "actions": actions,
        "time": now_cn(),
        "msg": msg,
        "state": f_state,
        "location": loc_name or None,
        "daily_limit_reached": f_limit,
        "reward_credit": reward,
        "remaining_seconds": remaining,
        "remaining_text": _duration_text(remaining) or None,
        "record_id": data.get("record_id"),
    }
    if warnings:
        result["warnings"] = warnings
    return result


def build_title(result):
    """标题自带结论，微信通知栏不点开就能看。"""
    action = result.get("action")
    streak = result.get("streak_days")
    has_streak = streak not in (None, "", "?")

    if result.get("status") == "error":
        return "WB ❌ 签到失败"
    if action == "claimed":
        credit = result.get("credit")
        if credit not in (None, "", "?"):
            title = "WB ✅ 签到成功 +%s" % credit
        else:
            title = "WB ✅ 签到成功"
        return title + (" · 连签%s天" % streak if has_streak else "")
    if action == "skip_already_signed":
        return "WB ☑️ 今日已签" + (" · 连签%s天" % streak if has_streak else "")
    return "WB ✅ 签到完成"


def should_push():
    """签到每次运行都汇报；只有 PUSH_LEVEL=off 才静默。"""
    return os.environ.get("PUSH_LEVEL", "action").strip().lower() != "off"


def send_serverchan(title, content):
    """Server 酱（方糖）：免费 5 条/天。未配置返回空串。"""
    key = os.environ.get("SERVERCHAN_KEY", "").strip()
    if not key:
        return ""
    if key.startswith("eyJ"):
        return "serverchan skipped: SERVERCHAN_KEY 疑似填成了 accessToken"
    if not key.upper().startswith("SCT"):
        return "serverchan skipped: SERVERCHAN_KEY 形态不对（应 SCT 开头）"
    data = urllib.parse.urlencode({"title": title, "desp": content}).encode()
    req = urllib.request.Request(
        "https://sctapi.ftqq.com/%s.send" % key, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        try:
            detail = json.loads(raw)
            reason = detail.get("message") or detail.get("info") or ""
        except ValueError:
            reason = " ".join(raw.split())[:120]
        return "serverchan failed: HTTP %s %s" % (exc.code, reason)
    except Exception as exc:
        return "serverchan err: %s: %s" % (type(exc).__name__, exc)
    if not isinstance(body, dict):
        return "serverchan failed: unexpected response"
    if body.get("code") == 0:
        d = body.get("data") or {}
        return "ok: pushid=%s" % (d.get("pushid") if isinstance(d, dict) else "")
    return "serverchan failed: code=%s msg=%s" % (body.get("code"), body.get("message"))


def send_push(title, content):
    """Server 酱（方糖）推送。"""
    status = send_serverchan(title, content)
    return status if status else "skipped: 未配置 SERVERCHAN_KEY"


def should_push_travel(result):
    """旅行每天巡检多次：只在有实际动作或出错时推送，避免刷屏和消耗 Server 酱额度。"""
    if os.environ.get("PUSH_LEVEL", "action").strip().lower() == "off":
        return False
    if result.get("status") == "error":
        return True
    return result.get("action") in ("claimed", "departed", "claimed_departed")


def build_travel_title(result):
    if result.get("status") == "error":
        return "WB ❌ 旅行任务异常"
    action = result.get("action")
    location = result.get("location")
    if action == "claimed_departed":
        credit = result.get("reward_credit")
        title = "WB 🐱 旅行奖励" + (" +%s" % credit if credit not in (None, "") else "")
        return title + (" · 再出发" if not location else " · 再出发去%s" % location)
    if action == "claimed":
        credit = result.get("reward_credit")
        return "WB 🐱 旅行奖励" + (" +%s" % credit if credit not in (None, "") else "已领取")
    if action == "departed":
        return "WB 🐱 已派喵出发" + (" · %s" % location if location else "")
    return "WB 🐱 旅行已巡检"


def resolve_task(event):
    """根据环境变量、事件字段或触发器名称决定本次执行签到还是旅行。"""
    forced = os.environ.get("WB_TASK", "").strip().lower()
    if forced in ("checkin", "travel"):
        return forced
    if isinstance(event, dict):
        task = str(event.get("task") or "").strip().lower()
        if task in ("checkin", "travel"):
            return task
        trigger = str(event.get("TriggerName") or "").strip().lower()
        prefix = os.environ.get("TRAVEL_TRIGGER_PREFIX", "travel").strip().lower() or "travel"
        if trigger and (trigger == prefix or trigger.startswith(prefix + "-")):
            return "travel"
    return "checkin"


def handle_travel():
    result = travel()
    print(json.dumps(result, ensure_ascii=False))
    if should_push_travel(result):
        title = build_travel_title(result)
        lines = ["**%s**" % result.get("msg", ""), "",
                 "- 时间：%s" % result.get("time")]
        if result.get("location"):
            lines.append("- 地点：%s" % result["location"])
        if result.get("reward_credit") is not None:
            lines.append("- 旅行奖励：+%s" % result["reward_credit"])
        if result.get("remaining_text"):
            lines.append("- 预计到达：约 %s 后" % result["remaining_text"])
        if result.get("status") == "error":
            lines.extend(["", "> 处理：检查 WB_REFRESH_TOKEN 是否过期，或稍后重试"])
        push = send_push(title, "\n".join(lines))
        print("[push] %s -> %s" % (title, push))
        result["push"] = push
    return result


def main_handler(event, context):
    """SCF 入口。event 是触发器参数，按任务类型分发；context 未使用。"""
    if resolve_task(event) == "travel":
        return handle_travel()

    result = checkin()
    print(json.dumps(result, ensure_ascii=False))

    if should_push():
        title = build_title(result)
        lines = ["**%s**" % result.get("msg", ""), "",
                 "- 时间：%s" % result.get("time")]
        if result.get("credit") is not None:
            lines.append("- 本次积分：+%s" % result["credit"])
        if result.get("streak_days") is not None:
            lines.append("- 连续签到：%s 天" % result["streak_days"])
        if result.get("status") == "error":
            lines.extend(["", "> 处理：检查 WB_REFRESH_TOKEN 是否过期"])
        push = send_push(title, "\n".join(lines))
        print("[push] %s -> %s" % (title, push))
        result["push"] = push

    return result


if __name__ == "__main__":
    print(json.dumps(main_handler({}, None), ensure_ascii=False, indent=2))
