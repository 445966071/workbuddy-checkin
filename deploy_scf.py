#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 签到 + 派喵喵旅行 —— 腾讯云 SCF 一键部署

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
    "travel_times": ["08:00", "12:30", "16:45", "21:00"],
    "travel_location_id": 0,
    "travel_trigger_prefix": "travel",
    "region": "ap-beijing",
    "function_name": "workbuddy-checkin",
    "trigger_name": "daily-checkin",
    "memory_mb": 128,
    "timeout_s": 60,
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
        raise ValueError("时间要写成 HH:MM，比如 09:00")
    hh, mm = text.split(":", 1)
    hour, minute = int(hh), int(mm)
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError("时间不合法：%s" % text)
    return "0 %d %d * * * *" % (minute, hour)


def is_placeholder(value):
    """env.txt 里没替换的占位符（如「你的refreshToken」），不能当真实凭据用。"""
    text = (value or "").strip()
    if not text:
        return True
    if "你的" in text or text.startswith("<"):
        return True
    return False


def load_env_vars():
    """环境变量优先，缺的从 env.txt 补；占位符直接忽略。"""
    values = {}
    for key in ENV_KEYS:
        v = os.environ.get(key, "").strip()
        if v and not is_placeholder(v):
            values[key] = v
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k, v = k.strip(), v.strip()
                if k in ENV_KEYS and k not in values and v and not is_placeholder(v):
                    values[k] = v
    return values


def _env_file_value(key):
    """从 env.txt 读单个键（给腾讯云密钥兜底）。"""
    if not os.path.exists(ENV_FILE):
        return ""
    with open(ENV_FILE, "r", encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if k.strip() == key:
                return v.strip()
    return ""


def prompt_credentials():
    sid = os.environ.get("TENCENT_SECRET_ID", "").strip() or _env_file_value("TENCENT_SECRET_ID")
    skey = os.environ.get("TENCENT_SECRET_KEY", "").strip() or _env_file_value("TENCENT_SECRET_KEY")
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
    offset = 0
    while True:
        req = models.ListFunctionsRequest()
        req.Limit = 100
        req.Offset = offset
        resp = client.ListFunctions(req)
        funcs = resp.Functions or []
        if any(fn.FunctionName == name for fn in funcs):
            return True
        if len(funcs) < 100:
            return False
        offset += len(funcs)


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


def list_triggers(client, function_name):
    from tencentcloud.scf.v20180416 import models
    req = models.ListTriggersRequest()
    req.FunctionName = function_name
    resp = client.ListTriggers(req)
    return list(resp.Triggers or [])


def trigger_cron(desc):
    """ListTriggers 返回的 TriggerDesc 是 {"cron":"..."} JSON，取出裸 cron 便于比较。"""
    text = (desc or "").strip()
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                text = str(parsed.get("cron") or "").strip()
        except ValueError:
            pass
    return text


def ensure_named_trigger(client, function_name, trigger_name, cron, existing=None):
    """创建或更新单个 timer 触发器。existing 为 ListTriggers 返回的同名对象。"""
    from tencentcloud.scf.v20180416 import models
    if existing is not None:
        old = trigger_cron(getattr(existing, "TriggerDesc", "") or "")
        if old == cron:
            return "未变（%s）" % cron
        # 时间改了：删掉重建
        del_req = models.DeleteTriggerRequest()
        del_req.FunctionName = function_name
        del_req.TriggerName = trigger_name
        del_req.Type = "timer"
        client.DeleteTrigger(del_req)
    creq = models.CreateTriggerRequest()
    creq.FunctionName = function_name
    creq.TriggerName = trigger_name
    creq.Type = "timer"
    creq.TriggerDesc = cron
    client.CreateTrigger(creq)
    return "已创建（%s）" % cron


def get_env_vars(client, function_name):
    """读取线上函数当前环境变量，用于迁移时的旧配置识别。"""
    from tencentcloud.scf.v20180416 import models
    req = models.GetFunctionRequest()
    req.FunctionName = function_name
    try:
        env = getattr(client.GetFunction(req), "Environment", None)
        variables = getattr(env, "Variables", None) or []
        return {v.Key: v.Value for v in variables if getattr(v, "Key", None)}
    except Exception:
        return {}


def reconcile_triggers(client, cfg, checkin_cron, travel_specs, old_prefixes=()):
    """对齐签到与旅行触发器：更新变化项、创建缺失项、清理多余及旧前缀的旅行触发器。"""
    from tencentcloud.scf.v20180416 import models
    function_name = cfg["function_name"]
    prefix = cfg["travel_trigger_prefix"]
    prefixes = {prefix}
    for old in old_prefixes:
        if old and old.strip():
            prefixes.add(old.strip())
    triggers = list_triggers(client, function_name)
    existing_map = {t.TriggerName: t for t in triggers}

    desired_names = {cfg["trigger_name"]} | {name for name, _, _ in travel_specs}
    removed = []
    for t in triggers:
        name = t.TriggerName
        if name in desired_names:
            continue
        # 只清理本工具管理的旅行触发器（当前或旧前缀），不碰用户手工创建的其他触发器
        trig_type = getattr(t, "Type", None) or getattr(t, "TriggerType", "timer")
        if any(name.startswith(p + "-") for p in prefixes) and trig_type == "timer":
            del_req = models.DeleteTriggerRequest()
            del_req.FunctionName = function_name
            del_req.TriggerName = name
            del_req.Type = "timer"
            client.DeleteTrigger(del_req)
            removed.append(name)

    messages = []
    for name, cron in [(cfg["trigger_name"], checkin_cron)] + \
                      [(name, cron) for name, cron, _ in travel_specs]:
        msg = ensure_named_trigger(client, function_name, name, cron,
                                   existing=existing_map.get(name))
        messages.append((name, msg))
    return messages, removed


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


def parse_travel_specs(cfg):
    """校验 travel_times，生成 (触发器名, cron, 时间文本) 列表。"""
    raw = cfg.get("travel_times", [])
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        sys.exit("config.json 的 travel_times 必须是数组，例如 [\"08:00\", \"12:30\"]")
    prefix = str(cfg.get("travel_trigger_prefix") or "travel").strip()
    if not prefix or not all(ch.isalnum() or ch in "-_" for ch in prefix):
        sys.exit("config.json 的 travel_trigger_prefix 只能包含字母、数字、- 和 _")
    specs = []
    seen_crons = set()
    for item in raw:
        text = str(item).strip()
        try:
            cron = time_to_cron(text)
        except ValueError as exc:
            sys.exit("travel_times 配置错误：%s" % exc)
        if cron in seen_crons:
            continue
        seen_crons.add(cron)
        name = "%s-%d" % (prefix, len(specs) + 1)
        if len(name) > 60:
            sys.exit("触发器名过长：%s" % name)
        specs.append((name, cron, text))
    return prefix, specs


def parse_travel_location(cfg):
    raw = cfg.get("travel_location_id", 0)
    try:
        value = int(raw if raw is not None else 0)
    except (TypeError, ValueError):
        sys.exit("config.json 的 travel_location_id 必须是整数：0 随机，1-4 指定地点")
    if value < 0 or value > 4:
        sys.exit("config.json 的 travel_location_id 只能是 0-4：0 随机，1-4 指定地点")
    return value


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="部署 WorkBuddy 签到与派喵喵旅行到腾讯云 SCF")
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
    travel_prefix, travel_specs = parse_travel_specs(cfg)
    travel_location_id = parse_travel_location(cfg)
    cfg["travel_trigger_prefix"] = travel_prefix
    if cfg["trigger_name"] in {name for name, _, _ in travel_specs}:
        sys.exit("config.json 的 trigger_name 不能与旅行触发器重名：%s" % cfg["trigger_name"])

    print("=" * 56)
    print("函数      %s" % cfg["function_name"])
    print("地域      %s" % cfg["region"])
    print("签到时间  %s（北京时间）" % cfg["checkin_time"])
    print("签到cron  %s" % cron)
    if travel_specs:
        print("旅行时间  %s（北京时间）" % " / ".join(t for _, _, t in travel_specs))
        print("旅行任务  %d 个定时触发器（%s-1 ~ %s-%d）"
              % (len(travel_specs), travel_prefix, travel_prefix, len(travel_specs)))
        print("旅行地点  %s" % ("随机" if travel_location_id == 0
                               else "固定 %d" % travel_location_id))
    else:
        print("旅行任务  未启用（travel_times 为空）")
    print("=" * 56)

    env_vars = load_env_vars()

    zip_bytes = build_zip()
    sid, skey = prompt_credentials()
    client = make_client(cfg["region"], sid, skey)

    exists = function_exists(client, cfg["function_name"])
    print("\n函数 %s：%s" % (cfg["function_name"], "已存在，更新" if exists else "新建"))
    old_prefix = ""
    if exists:
        online_env = get_env_vars(client, cfg["function_name"])
        old_prefix = online_env.get("TRAVEL_TRIGGER_PREFIX", "")
        # 线上已有值兜底：env.txt / 环境变量里的真实值优先，占位符已在 load_env_vars 过滤
        merged = dict(online_env)
        merged.update(env_vars)
        env_vars = merged

    if "WB_REFRESH_TOKEN" not in env_vars:
        sys.exit("缺少 WB_REFRESH_TOKEN，请先运行 python3 login.py")
    if "SERVERCHAN_KEY" not in env_vars:
        print("⚠️ 未配置 SERVERCHAN_KEY，签到会照常执行但不会推送微信")
    # 函数运行期需要的旅行配置，由 config.json 统一注入
    env_vars["TRAVEL_LOCATION_ID"] = str(travel_location_id)
    env_vars["TRAVEL_TRIGGER_PREFIX"] = travel_prefix
    print("环境变量键：%s" % ", ".join(sorted(env_vars)))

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
    trigger_messages, removed = reconcile_triggers(
        client, cfg, cron, travel_specs,
        old_prefixes=(old_prefix,) if old_prefix else ())
    for name, msg in trigger_messages:
        print("触发器 %s：%s" % (name, msg))
    for name in removed:
        print("触发器 %s：已删除（不再需要）" % name)

    if args.invoke:
        print("\n=== 立即调用一次（签到） ===")
        print(invoke_once(client, cfg))

    print("\n完成。")


if __name__ == "__main__":
    main()
