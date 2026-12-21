#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 签到 —— 腾讯云 SCF 一键部署

用法：
  pip3 install -r requirements.txt
  python3 login.py            # 先拿 refreshToken
  python3 deploy_scf.py       # 再部署（会提示输入腾讯云密钥）

可带参数：
  --invoke        部署完立即调用一次验证
  --time 07:30    临时指定签到时间（覆盖 config.json）
  --region ap-shanghai

配置优先级：命令行 > 环境变量 > config.json

腾讯云密钥也可以用环境变量传：
  export TENCENT_SECRET_ID=xxx
  export TENCENT_SECRET_KEY=yyy
"""
import argparse
import base64
import getpass
import io
import json
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
CODE_FILE = os.path.join(HERE, "index.py")
ENV_FILE = os.path.join(HERE, "env.txt")
CONFIG_FILE = os.path.join(HERE, "config.json")

ENTRY = "index.main_handler"
RUNTIME = "Python3.9"
DEFAULT_CONFIG = {
    "checkin_time": "09:00",
    "region": "ap-beijing",
    "function_name": "workbuddy-checkin",
    "trigger_name": "daily-checkin",
    "memory_mb": 128,
    "timeout_s": 30,
}
ENV_KEYS = ("WB_REFRESH_TOKEN", "WB_ACCESS_TOKEN", "WB_USER_ID",
            "SERVERCHAN_KEY", "PUSH_LEVEL", "WB_INTL")


# ---------------------------------------------------------------- 配置
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                user = json.load(fh)
            if isinstance(user, dict):
                cfg.update({k: v for k, v in user.items() if v not in (None, "")})
        except ValueError as exc:
            sys.exit("config.json 格式错误：%s" % exc)
    return cfg


def time_to_cron(hhmm):
    """把 "09:00" / "7:30" 转成 SCF 的 7 字段 cron：秒 分 时 日 月 周 年。"""
    text = str(hhmm).strip()
    if ":" not in text:
        raise ValueError("签到时间要写成 HH:MM，比如 09:00")
    hh, mm = text.split(":", 1)
    hour, minute = int(hh), int(mm)
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError("时间不合法：%s" % text)
    return "0 %d %d * * * *" % (minute, hour)


def load_env_vars():
    """环境变量优先，缺的从 env.txt 补。"""
    values = {}
    for key in ENV_KEYS:
        v = os.environ.get(key, "").strip()
        if v:
            values[key] = v
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k, v = k.strip(), v.strip()
                if k in ENV_KEYS and k not in values and v:
                    values[k] = v
    return values


def prompt_credentials():
    sid = os.environ.get("TENCENT_SECRET_ID", "").strip()
    skey = os.environ.get("TENCENT_SECRET_KEY", "").strip()
    try:
        if not sid:
            sid = input("腾讯云 SecretId: ").strip()
            if not sid:
                sys.exit("SecretId 不能为空")
        if not skey:
            skey = getpass.getpass("腾讯云 SecretKey（输入时不显示）: ").strip()
            if not skey:
                sys.exit("SecretKey 不能为空")
    except EOFError:
        sys.exit("非交互环境下请改用环境变量：TENCENT_SECRET_ID / TENCENT_SECRET_KEY")
    if not sid or not skey:
        sys.exit("缺少腾讯云密钥，无法继续")
    return sid, skey


# ---------------------------------------------------------------- 打包
def build_zip():
    if not os.path.exists(CODE_FILE):
        sys.exit("找不到 index.py：%s" % CODE_FILE)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(CODE_FILE, "index.py")
    return buf.getvalue()


# ---------------------------------------------------------------- 腾讯云
def make_client(region, sid, skey):
    try:
        from tencentcloud.common import credential
        from tencentcloud.scf.v20180416 import scf_client
    except ImportError:
        sys.exit("缺少腾讯云 SDK，先执行：pip3 install -r requirements.txt")
    return scf_client.ScfClient(credential.Credential(sid, skey), region)


def function_exists(client, name):
    from tencentcloud.scf.v20180416 import models
    req = models.ListFunctionsRequest()
    req.Limit = 100
    resp = client.ListFunctions(req)
    return any(fn.FunctionName == name for fn in (resp.Functions or []))


def build_env_object(env_vars):
    from tencentcloud.scf.v20180416 import models
    if not env_vars:
        return None
    obj = models.Environment()
    variables = []
    for key, value in env_vars.items():
        var = models.Variable()
        var.Key = key
        var.Value = value
        variables.append(var)
    obj.Variables = variables
    return obj


def create_function(client, cfg, zip_bytes, env_vars):
    from tencentcloud.scf.v20180416 import models
    req = models.CreateFunctionRequest()
    req.FunctionName = cfg["function_name"]
    req.Runtime = RUNTIME
    req.Handler = ENTRY
    req.Code = models.Code()
    req.Code.ZipFile = base64.b64encode(zip_bytes).decode()
    req.MemorySize = int(cfg["memory_mb"])
    req.Timeout = int(cfg["timeout_s"])
    req.Description = "WorkBuddy daily check-in"
    env_obj = build_env_object(env_vars)
    if env_obj is not None:
        req.Environment = env_obj
    # 不自动创建 CLS 日志主题：日志投递要额外开通日志服务并按量计费
    req.AutoCreateClsTopic = False
    return client.CreateFunction(req).RequestId


def update_function(client, cfg, zip_bytes, env_vars):
    from tencentcloud.scf.v20180416 import models
    code_req = models.UpdateFunctionCodeRequest()
    code_req.FunctionName = cfg["function_name"]
    code_req.Handler = ENTRY
    code_req.ZipFile = base64.b64encode(zip_bytes).decode()
    client.UpdateFunctionCode(code_req)
    # 上一步会让函数进入 Updating，等它回到 Active 再改配置
    wait_active(client, cfg["function_name"])

    cfg_req = models.UpdateFunctionConfigurationRequest()
    cfg_req.FunctionName = cfg["function_name"]
    cfg_req.MemorySize = int(cfg["memory_mb"])
    cfg_req.Timeout = int(cfg["timeout_s"])
    env_obj = build_env_object(env_vars)
    if env_obj is not None:
        cfg_req.Environment = env_obj
    # 关掉日志投递：不往 CLS 写日志，就不会产生日志服务费用
    cfg_req.ClsLogsetId = ""
    cfg_req.ClsTopicId = ""
    cfg_req.IgnoreSysLog = True
    return client.UpdateFunctionConfiguration(cfg_req).RequestId


def wait_active(client, name, timeout=90):
    """等函数离开 Creating / Updating，否则后续操作会报「当前函数状态无法进行此操作」。"""
    import time
    from tencentcloud.scf.v20180416 import models
    deadline = time.time() + timeout
    while time.time() < deadline:
        req = models.GetFunctionRequest()
        req.FunctionName = name
        if client.GetFunction(req).Status == "Active":
            return True
        time.sleep(3)
    return False


def disable_log_delivery(client, cfg):
    """显式清空日志集/主题并忽略系统日志，确保新建的函数也不往 CLS 写日志。"""
    from tencentcloud.scf.v20180416 import models
    req = models.UpdateFunctionConfigurationRequest()
    req.FunctionName = cfg["function_name"]
    req.ClsLogsetId = ""
    req.ClsTopicId = ""
    req.IgnoreSysLog = True
    return client.UpdateFunctionConfiguration(req).RequestId


def ensure_trigger(client, cfg, cron):
    from tencentcloud.scf.v20180416 import models
    req = models.ListTriggersRequest()
    req.FunctionName = cfg["function_name"]
    resp = client.ListTriggers(req)
    existing = None
    for t in (resp.Triggers or []):
        if t.TriggerName == cfg["trigger_name"]:
            existing = t
            break
    if existing is not None:
        old = getattr(existing, "TriggerDesc", "")
        if old == cron:
            return "已存在，未变（%s）" % cron
        # 时间改了：删掉重建
        del_req = models.DeleteTriggerRequest()
        del_req.FunctionName = cfg["function_name"]
        del_req.TriggerName = cfg["trigger_name"]
        del_req.Type = "timer"
        client.DeleteTrigger(del_req)
    creq = models.CreateTriggerRequest()
    creq.FunctionName = cfg["function_name"]
    creq.TriggerName = cfg["trigger_name"]
    creq.Type = "timer"
    creq.TriggerDesc = cron
    client.CreateTrigger(creq)
    return "已创建（%s）" % cron


def invoke_once(client, cfg):
    from tencentcloud.scf.v20180416 import models
    req = models.InvokeRequest()
    req.FunctionName = cfg["function_name"]
    req.InvocationType = "RequestResponse"
    resp = client.Invoke(req)
    raw = resp.Result
    if raw is None:
        return "(无返回)"
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace")
    return str(raw)


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="部署 WorkBuddy 签到到腾讯云 SCF")
    ap.add_argument("--invoke", action="store_true", help="部署完立即调用一次")
    ap.add_argument("--time", help="签到时间 HH:MM，覆盖 config.json")
    ap.add_argument("--region", help="地域，覆盖 config.json")
    args = ap.parse_args()

    cfg = load_config()
    if args.time:
        cfg["checkin_time"] = args.time
    if args.region:
        cfg["region"] = args.region

    try:
        cron = time_to_cron(cfg["checkin_time"])
    except ValueError as exc:
        sys.exit(str(exc))

    print("=" * 56)
    print("函数      %s" % cfg["function_name"])
    print("地域      %s" % cfg["region"])
    print("签到时间  %s（北京时间）" % cfg["checkin_time"])
    print("cron      %s" % cron)
    print("=" * 56)

    env_vars = load_env_vars()
    if "WB_REFRESH_TOKEN" not in env_vars:
        sys.exit("缺少 WB_REFRESH_TOKEN，请先运行 python3 login.py")
    if "SERVERCHAN_KEY" not in env_vars:
        print("⚠️ 未配置 SERVERCHAN_KEY，签到会照常执行但不会推送微信")

    zip_bytes = build_zip()
    sid, skey = prompt_credentials()
    client = make_client(cfg["region"], sid, skey)

    exists = function_exists(client, cfg["function_name"])
    print("\n函数 %s：%s" % (cfg["function_name"], "已存在，更新" if exists else "新建"))
    if exists:
        rid = update_function(client, cfg, zip_bytes, env_vars)
        print("✅ 代码与配置已更新  requestId=%s" % rid)
    else:
        rid = create_function(client, cfg, zip_bytes, env_vars)
        print("✅ 函数已创建  requestId=%s" % rid)
        # 新建后云端会补建默认日志主题，这里再显式关一次
        wait_active(client, cfg["function_name"])
        print("日志投递已关闭  requestId=%s" % disable_log_delivery(client, cfg))

    wait_active(client, cfg["function_name"])
    print("触发器 %s：%s" % (cfg["trigger_name"], ensure_trigger(client, cfg, cron)))

    if args.invoke:
        print("\n=== 立即调用一次 ===")
        print(invoke_once(client, cfg))

    print("\n完成。")


if __name__ == "__main__":
    main()
