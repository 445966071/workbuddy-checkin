#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 云端每日签到（GitHub Actions 版，纯标准库）

凭据来自环境变量：
  WB_ACCESS_TOKEN   accessToken（兜底）
  WB_REFRESH_TOKEN  refreshToken（主用，每次运行先换新）
  WB_USER_ID        uid，可选，用于 X-User-Id 头
  SERVERCHAN_KEY    Server 酱 SendKey（SCT 开头），可选
  PUSH_LEVEL        all / action / off，默认 action
  WB_INTL           设为 1 表示国际版 WorkBuddy AI

续期后把新令牌写入 GITHUB_OUTPUT，由 workflow 存回 Actions Cache，
避免 28 天后要手动换 Secret。Secret 里的旧值作为最终兜底。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

DOMAIN_CN = "www.codebuddy.cn"
DOMAIN_INTL = "www.workbuddy.ai"
ORIGIN_CN = "https://www.codebuddy.cn"
ORIGIN_INTL = "https://www.workbuddy.ai"
AUTH_CN = "https://copilot.tencent.com"
AUTH_INTL = "https://www.workbuddy.ai"

STATUS_PATH = "/v2/billing/meter/checkin-activity-status"
CLAIM_PATH = "/v2/billing/meter/daily-checkin"
REFRESH_PATH = "/v2/plugin/auth/token/refresh"

TIMEOUT = 30
ALREADY_CLAIMED = 10001

INTL = os.environ.get("WB_INTL", "").strip().lower() in ("1", "true", "yes")
DOMAIN = DOMAIN_INTL if INTL else DOMAIN_CN
ORIGIN = ORIGIN_INTL if INTL else ORIGIN_CN
AUTH_BASE = AUTH_INTL if INTL else AUTH_CN

PUSH_LEVEL = os.environ.get("PUSH_LEVEL", "action").strip().lower()


# ---------------------------------------------------------------- 工具
def now_cn() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def emit_out(key: str, value: str) -> None:
    """写 GitHub Actions 输出文件，供后续 step 读取。"""
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s=%s\n" % (key, value))
    except OSError:
        pass


def mask(value: str) -> None:
    """让 GitHub 日志自动打码。"""
    if value:
        print("::add-mask::%s" % value)


CACHE_FILE = os.environ.get("TOKEN_CACHE", "").strip()


def load_cached_tokens() -> dict:
    """缓存里的滚动令牌比 Secret 新，优先用。"""
    if not CACHE_FILE or not os.path.exists(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(data: dict) -> None:
    if not CACHE_FILE:
        return
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.chmod(CACHE_FILE, 0o600)
    except OSError:
        pass


def save_cached_tokens(access: str, refresh: str) -> None:
    data = load_cached_tokens()
    if access:
        data["access_token"] = access
    if refresh:
        data["refresh_token"] = refresh
    save_cache(data)


def today_str() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def pushed_today() -> bool:
    """今天是否已经推送过——保证每天至少一条，兜底轮次不重复打扰。"""
    return load_cached_tokens().get("push_date") == today_str()


def mark_pushed() -> None:
    data = load_cached_tokens()
    data["push_date"] = today_str()
    save_cache(data)


def request(url: str, method: str = "GET", body: dict | None = None,
            extra: dict | None = None, token: str | None = None,
            uid: str | None = None, ua: str = "WorkBuddy-Checkin-Action/1.0") -> dict:
    hdrs = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": ORIGIN,
        "Referer": ORIGIN + "/",
        "User-Agent": ua,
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
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"code": -1, "msg": "network: %s" % exc, "data": {}, "_status": 0}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {"code": -1, "msg": "HTTP %d 非 JSON: %s" % (status, " ".join(raw.split())[:120]),
                "data": {}, "_status": status}
    if not isinstance(parsed, dict):
        return {"code": -1, "msg": "unexpected document", "data": {}, "_status": status}
    parsed["_status"] = status
    return parsed


def ok(env: dict) -> bool:
    return env.get("code") in (0, None) and 0 < int(env.get("_status") or 0) < 400


def data_of(env: dict) -> dict:
    d = env.get("data")
    return d if isinstance(d, dict) else {}


def brief(env: dict) -> str:
    return "code=%s msg=%s http=%s" % (
        env.get("code"), " ".join(str(env.get("msg") or "").split())[:100], env.get("_status"))


# ---------------------------------------------------------------- 令牌续期
def refresh_tokens(access: str, refresh: str, uid: str) -> tuple[str, str]:
    """用 refreshToken 换新的一套；失败则原样返回旧的。"""
    if not refresh:
        return access, refresh
    extra = {
        "User-Agent": "WorkBuddy",
        "X-Refresh-Token": refresh,
        "X-Auth-Refresh-Source": "plugin",
        "X-Domain": DOMAIN,
    }
    env = request(AUTH_BASE + REFRESH_PATH, "POST", {}, extra=extra, ua="WorkBuddy")
    d = data_of(env)
    new_access = str(d.get("accessToken") or "")
    if ok(env) and new_access:
        new_refresh = str(d.get("refreshToken") or "") or refresh
        return new_access, new_refresh
    print("[refresh] 续期失败（%s），沿用现有令牌" % brief(env))
    return access, refresh


# ---------------------------------------------------------------- 签到
def query_status(access: str, uid: str) -> dict:
    return request("https://%s%s" % (DOMAIN, STATUS_PATH), "POST", {},
                   token=access, uid=uid)


def claim(access: str, uid: str) -> dict:
    return request("https://%s%s" % (DOMAIN, CLAIM_PATH), "POST", {},
                   token=access, uid=uid)


def run() -> dict:
    cached = load_cached_tokens()
    access = (cached.get("access_token") or os.environ.get("WB_ACCESS_TOKEN", "")).strip()
    refresh = (cached.get("refresh_token") or os.environ.get("WB_REFRESH_TOKEN", "")).strip()
    uid = (cached.get("uid") or os.environ.get("WB_USER_ID", "")).strip()

    mask(access)
    mask(refresh)
    if not access and not refresh:
        return {"status": "error", "action": "none", "time": now_cn(),
                "msg": "未配置令牌：请设置 Secret WB_ACCESS_TOKEN / WB_REFRESH_TOKEN"}

    if refresh:
        access, refresh = refresh_tokens(access, refresh, uid)
        mask(access)
        mask(refresh)
        emit_out("access_token", access)
        emit_out("refresh_token", refresh)
        save_cached_tokens(access, refresh)
    if not access:
        return {"status": "error", "action": "none", "time": now_cn(),
                "msg": "续期未拿到 accessToken，且 Secret 里没有兜底值"}

    env = query_status(access, uid)
    if int(env.get("_status") or 0) in (401, 403) or env.get("code") in (401, 403):
        return {"status": "error", "action": "none", "time": now_cn(),
                "msg": "令牌失效（%s），需要重新导出凭据" % brief(env)}
    if env.get("code") not in (0, None):
        return {"status": "error", "action": "status", "time": now_cn(),
                "msg": "状态查询失败：%s" % brief(env)}

    d = data_of(env)
    if d.get("today_checked_in") is True:
        return {"status": "ok", "action": "skip_already_signed", "time": now_cn(),
                "streak_days": d.get("streak_days"),
                "today_credit": d.get("today_credit"),
                "msg": "今日已签到，无需重复领取"}

    env = claim(access, uid)
    code = env.get("code")
    if int(env.get("_status") or 0) in (401, 403) or code in (401, 403):
        return {"status": "error", "action": "claim", "time": now_cn(),
                "msg": "领取时令牌失效（%s）" % brief(env)}
    if code == ALREADY_CLAIMED:
        return {"status": "ok", "action": "skip_already_signed", "time": now_cn(),
                "msg": "今日已签到（服务端幂等返回）"}
    msg = str(env.get("msg") or "")
    if code not in (0, None):
        if "已签" in msg or "already" in msg.lower():
            return {"status": "ok", "action": "skip_already_signed", "time": now_cn(),
                    "msg": "今日已签到"}
        return {"status": "error", "action": "claim", "time": now_cn(),
                "msg": "领取失败：%s" % brief(env)}

    cd = data_of(env)
    credit = cd.get("today_credit", cd.get("credit"))
    return {"status": "ok", "action": "claimed", "time": now_cn(),
            "credit": credit, "streak_days": cd.get("streak_days"),
            "msg": "领取成功：+%s 积分，连续 %s 天" % (credit, cd.get("streak_days"))}


# ---------------------------------------------------------------- 推送
def send_serverchan(title: str, content: str) -> str:
    key = os.environ.get("SERVERCHAN_KEY", "").strip()
    if not key:
        return "skipped: 未配置 SERVERCHAN_KEY"
    if key.startswith("eyJ"):
        return "skipped: SERVERCHAN_KEY 疑似填成了 accessToken（SCT 开头的才是 SendKey）"
    if not key.upper().startswith("SCT"):
        return "skipped: SERVERCHAN_KEY 形态不对（应以 SCT 开头）"
    mask(key)
    data = urllib.parse.urlencode({"title": title, "desp": content}).encode()
    req = urllib.request.Request(
        "https://sctapi.ftqq.com/%s.send" % key, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception as exc:
        return "failed: %s: %s" % (type(exc).__name__, exc)
    if body.get("code") == 0:
        return "ok: pushid=%s" % (data_of({"data": body.get("data")}).get("pushid"))
    return "failed: code=%s msg=%s" % (body.get("code"), body.get("message"))


def build_title(result: dict) -> str:
    """标题自带结论：微信通知栏不点开就能看出是 WB 签到、成功还是失败。"""
    action = result.get("action")
    streak = result.get("streak_days")
    has_streak = streak not in (None, "", "?")

    if result.get("status") == "error":
        return "WB ❌ 签到失败"

    if action == "claimed":
        credit = result.get("credit")
        title = "WB ✅ 签到成功 +%s" % credit if credit not in (None, "", "?") else "WB ✅ 签到成功"
        return title + (" · 连签%s天" % streak if has_streak else "")

    if action == "skip_already_signed":
        return "WB ☑️ 今日已签" + (" · 连签%s天" % streak if has_streak else "")

    return "WB ✅ 签到完成"


def should_push(result: dict) -> bool:
    """每天至少一条；补签成功与出错额外推，其余兜底轮次静默。"""
    if PUSH_LEVEL == "off":
        return False
    if PUSH_LEVEL == "all":
        return True
    if result.get("status") == "error" or result.get("action") == "claimed":
        return True
    # 今日已签：只有今天还没推过才发，避免 12 点兜底重复打扰
    return not pushed_today()


# ---------------------------------------------------------------- 主流程
def main() -> int:
    result = run()
    print(json.dumps(result, ensure_ascii=False))

    if os.environ.get("GITHUB_ACTIONS") == "true":
        level = "notice" if result.get("status") == "ok" else "error"
        print("::%s::%s" % (level, result.get("msg", "").replace("\n", " ")))

    if should_push(result):
        title = build_title(result)
        lines = [
            "**%s**" % result.get("msg", ""),
            "",
            "- 时间：%s" % result.get("time"),
        ]
        if result.get("credit") is not None:
            lines.append("- 本次积分：+%s" % result["credit"])
        if result.get("streak_days") is not None:
            lines.append("- 连续签到：%s 天" % result["streak_days"])
        if result.get("status") == "error":
            lines.append("")
            lines.append("> 处理：重新导出凭据并更新 Secret")
        status = send_serverchan(title, "\n".join(lines))
        print("[push] %s -> %s" % (title, status))
        result["push"] = status
        if status.startswith("ok"):
            mark_pushed()
        if os.environ.get("GITHUB_ACTIONS") == "true":
            tag = "notice" if status.startswith("ok") else "warning"
            print("::%s::push -> %s" % (tag, status.replace("\n", " ")))

    return 0 if result.get("status") == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
