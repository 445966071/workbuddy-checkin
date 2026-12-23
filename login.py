#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 设备码登录 —— 不需要电脑上的桌面客户端，也不需要抓包

原理：用官方 CLI 的设备码授权流程
  POST /v2/plugin/auth/state?platform=CLI  -> 拿到授权链接
  在微信里打开链接，登录 WorkBuddy 并点授权
  GET  /v2/plugin/auth/token?state=...     -> 拿回 accessToken / refreshToken

用法：
  python3 login.py                  # 国内版
  python3 login.py --intl           # 国际版 WorkBuddy AI
  python3 login.py --save           # 登录成功后就写入 env.txt
  python3 login.py --wait 600       # 最多等 10 分钟授权（默认 900 秒）

拿到 refreshToken 后，运行 deploy_scf.py 即可部署到腾讯云。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, "env.txt")

CN = {"auth": "https://copilot.tencent.com", "origin": "https://www.codebuddy.cn"}
INTL = {"auth": "https://www.workbuddy.ai", "origin": "https://www.workbuddy.ai"}
UA = "CLI/2.63.2 CodeBuddy/2.63.2"
TIMEOUT = 20
POLL = 3.0


def request(url, method="GET", body=None, token=None, region=None):
    region = region or CN
    hdrs = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": region["origin"],
        "Referer": region["origin"] + "/",
        "User-Agent": UA,
    }
    if token:
        hdrs["Authorization"] = "Bearer " + token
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
        return {"code": -1, "msg": "HTTP %d non-JSON" % status, "data": {}, "_status": status}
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


def write_env(entries):
    """把键值写入 env.txt。值为 None 表示删掉该键。"""
    lines = []
    seen = set()
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE, "r", encoding="utf-8") as fh:
            for line in fh:
                s = line.rstrip("\n")
                key = s.split("=", 1)[0].strip() if "=" in s and not s.startswith("#") else ""
                if key in entries:
                    value = entries[key]
                    if value is not None:
                        lines.append("%s=%s" % (key, value))
                        seen.add(key)
                    # None → 丢弃这一行
                else:
                    lines.append(s)
    for k, v in entries.items():
        if k not in seen and v is not None:
            lines.append("%s=%s" % (k, v))
    with open(ENV_FILE, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines).strip() + "\n")
    try:
        os.chmod(ENV_FILE, 0o600)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser(description="WorkBuddy 设备码登录")
    ap.add_argument("--intl", action="store_true", help="国际版 WorkBuddy AI")
    ap.add_argument("--wait", type=float, default=900, help="等待授权秒数，默认 900")
    ap.add_argument("--save", action="store_true", help="登录成功后写入 env.txt")
    args = ap.parse_args()

    region = INTL if args.intl else CN
    env = request(region["auth"] + "/v2/plugin/auth/state?platform=CLI", "POST", {},
                  region=region)
    if not ok(env):
        print("❌ 无法发起授权：code=%s msg=%s" % (env.get("code"), env.get("msg")))
        return 1
    d = data_of(env)
    state = str(d.get("state") or "")
    url = str(d.get("authUrl") or "")
    if not state or not url:
        print("❌ 授权服务没返回 state/authUrl")
        return 1

    print("=" * 62)
    print("把下面这条链接发到微信（文件传输助手也行），在微信里点开，")
    print("登录 WorkBuddy 后点「授权」：")
    print()
    print(url)
    print()
    print("⚠️  必须用微信打开，手机浏览器会被跳去小程序卡住")
    print("=" * 62)
    print()

    started = time.time()
    tick = 0.0
    while True:
        env = request(region["auth"] + "/v2/plugin/auth/token?state="
                      + urllib.parse.quote(state), "GET", region=region)
        d = data_of(env)
        access = str(d.get("accessToken") or "")
        if ok(env) and access:
            refresh = str(d.get("refreshToken") or "")
            if not refresh:
                print()
                print("❌ 授权成功但服务端没返回 refreshToken，重跑一次试试")
                return 1
            expires_in = d.get("expiresIn")
            uid = nickname = ""
            acc = request(region["auth"] + "/v2/plugin/login/account?state="
                          + urllib.parse.quote(state), "GET", token=access, region=region)
            if ok(acc):
                ad = data_of(acc)
                uid = str(ad.get("uid") or "")
                nickname = str(ad.get("nickname") or "")
            print()
            print("✅ 登录成功：%s" % (nickname or uid or "(未取到昵称)"))
            if isinstance(expires_in, (int, float)) and expires_in:
                print("   accessToken 有效期 %d 天" % int(expires_in / 86400))
            print()
            print("WB_REFRESH_TOKEN=%s" % refresh)
            if uid:
                print("WB_USER_ID=%s" % uid)
            if args.save:
                entries = {"WB_REFRESH_TOKEN": refresh}
                # 没取到新 uid 时清掉旧值，避免残留上一个账号的 uid
                entries["WB_USER_ID"] = uid or None
                # 国际版写 1，国内版删掉这一行，避免上次的选择残留
                entries["WB_INTL"] = "1" if args.intl else None
                write_env(entries)
                print("\n✅ 已写入 %s" % ENV_FILE)
            else:
                print("\n把上面的 WB_REFRESH_TOKEN 填进 env.txt，或重跑时加 --save 自动写入。")
            return 0
        status_code = int(env.get("_status") or 0)
        if status_code in (401, 403, 404):
            print("❌ 授权状态查询失败（HTTP %s），重跑一次拿新链接" % status_code)
            return 1
        elapsed = time.time() - started
        if elapsed >= args.wait:
            print("❌ 等待授权超时（%ds），重跑一次拿新链接" % int(args.wait))
            return 1
        if elapsed - tick >= 30:
            print("… 等待授权 %ds" % int(elapsed), flush=True)
            tick = elapsed
        time.sleep(POLL)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
