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
  PUSH_LEVEL         可选，action（默认）/ all / off
  WB_INTL            可选，填 1 表示国际版 WorkBuddy AI

无状态设计：refreshToken 可重复使用，每次运行现换 accessToken，
不落盘、不依赖任何存储。refreshToken 30 天有效，到期换一次环境变量。
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

CN = {
    "auth": "https://copilot.tencent.com",
    "origin": "https://www.codebuddy.cn",
    "billing": "https://www.codebuddy.cn",
}
INTL = {
    "auth": "https://www.workbuddy.ai",
    "origin": "https://www.workbuddy.ai",
    "billing": "https://www.workbuddy.ai",
}

STATUS_PATH = "/v2/billing/meter/checkin-activity-status"
CLAIM_PATH = "/v2/billing/meter/daily-checkin"
REFRESH_PATH = "/v2/plugin/auth/token/refresh"

UA_CLI = "CLI/2.63.2 CodeBuddy/2.63.2"
UA_JOB = "WorkBuddy-SCF/1.0"
TIMEOUT = 10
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


def should_push(result):
    """SCF 每天只跑一次，任何结果都汇报；只有 PUSH_LEVEL=off 才静默。"""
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
    if body.get("code") == 0:
        d = body.get("data") or {}
        return "ok: pushid=%s" % (d.get("pushid") if isinstance(d, dict) else "")
    return "serverchan failed: code=%s msg=%s" % (body.get("code"), body.get("message"))


def send_push(title, content):
    """Server 酱（方糖）推送。"""
    status = send_serverchan(title, content)
    return status if status else "skipped: 未配置 SERVERCHAN_KEY"


def main_handler(event, context):
    """SCF 入口。event 是触发器参数，context 是运行时上下文，均未使用。"""
    result = checkin()
    print(json.dumps(result, ensure_ascii=False))

    if should_push(result):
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
