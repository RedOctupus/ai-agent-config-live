#!/usr/bin/env python3
"""校准产物校验单一权威（v2.15）：组件自检 components.json + 最小路径干跑 calibrate-paths.json。

RED：12-15 neostore 链 1——冒烟只验选择器存在，探针真实测量函数没跑就进全链（ID 拼错/剥前缀/
输入未清空/滚动单向/截图容器外/录屏同名旧文件/输入引号尾字符），且链上无监视空转 21 分钟。
"""
import hashlib
import json
from datetime import datetime
from pathlib import Path

COMPONENT_CATEGORIES = (
    "text_input_exact",
    "tap_state_change",
    "scroll_locate",
    "screenshot_container",
    "recording_fresh",
    "timing_window",
)
MAX_CALIBRATE_SEC = 1500.0


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def parse_ts(v):
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except Exception:
        return None


def validate_components(data):
    errs = []
    if not isinstance(data, dict):
        return ["components-invalid: 顶层须为对象"]
    if data.get("schema_version") != 1:
        errs.append("components-invalid: schema_version != 1")
    cats = data.get("categories")
    if not isinstance(cats, dict):
        return errs + ["components-invalid: 缺 categories 对象"]
    for cat in COMPONENT_CATEGORIES:
        c = cats.get(cat)
        if not isinstance(c, dict):
            errs.append(f"components-missing: {cat}")
            continue
        if c.get("applicable") is False:
            errs.append(f"components-missing: {cat}（applicable=false 视为未测）")
        if c.get("passed") is not True:
            errs.append(f"components-not-passed: {cat}")
        if not c.get("observed"):
            errs.append(f"components-unobserved: {cat}")
    return errs


def validate_probe_entry(name, spec):
    errs = []
    if not isinstance(spec, dict):
        return [f"calibrate-invalid: {name} 非对象"]
    req = spec.get("required_paths")
    if not isinstance(req, list) or not req or not all(isinstance(x, str) and x.strip() for x in req):
        return [f"calibrate-required-missing: {name}"]
    ex = spec.get("executed_paths")
    paths = spec.get("paths")
    if not isinstance(ex, list):
        ex = []
    if not isinstance(paths, dict):
        paths = {}
    for pid in req:
        if pid not in ex:
            errs.append(f"calibrate-path-unexecuted: {name}:{pid}")
        pv = paths.get(pid)
        if not isinstance(pv, dict) or pv.get("ok") is not True:
            errs.append(f"calibrate-path-failed: {name}:{pid}")
        elif not str(pv.get("sample", "")).strip():
            errs.append(f"calibrate-path-unobserved: {name}:{pid}")
    b = spec.get("budget_sec")
    if b is not None:
        if not isinstance(b, (int, float)) or isinstance(b, bool) or b <= 0:
            errs.append(f"calibrate-invalid: {name}.budget_sec 须为正数")
    ex_code = spec.get("exit")
    if ex_code is not None and ex_code != 0:
        errs.append(f"calibrate-failed: {name} exit={ex_code}")
    return errs


def validate_calibrate(data, required_probes=None, limit_sec=MAX_CALIBRATE_SEC):
    errs = []
    if not isinstance(data, dict):
        return ["calibrate-invalid: 顶层须为对象"]
    if data.get("schema_version") != 1:
        errs.append("calibrate-invalid: schema_version != 1")
    if data.get("passed") is not True:
        errs.append("calibrate-failed: passed != true")
    el = data.get("elapsed_sec")
    if not isinstance(el, (int, float)) or isinstance(el, bool) or el < 0:
        errs.append("calibrate-invalid: elapsed_sec 非数值")
    elif el > limit_sec:
        errs.append(f"calibrate-budget-exceeded: {el} > {int(limit_sec)}s")
    s = parse_ts(data.get("started_at"))
    e = parse_ts(data.get("ended_at"))
    if s is None or e is None or e < s:
        errs.append("calibrate-invalid: started_at/ended_at 缺失或非法")
    probes = data.get("probes")
    if not isinstance(probes, dict):
        return errs + ["calibrate-invalid: 缺 probes 对象"]
    for pname in (required_probes or []):
        if pname not in probes:
            errs.append(f"calibrate-probe-missing: {pname}")
    for pname, spec in probes.items():
        errs.extend(validate_probe_entry(pname, spec))
    return errs


def validate_calibration_files(components_path, calibrate_path, required_probes=None):
    """返回 (errors, data)；文件缺失/坏 JSON 也走错误码。"""
    errs = []
    out = {}
    cp = Path(components_path)
    lp = Path(calibrate_path)
    if not cp.is_file():
        errs.append(f"components-missing: {cp}")
    else:
        try:
            cdata = json.loads(cp.read_text())
            out["components"] = cdata
            errs.extend(validate_components(cdata))
        except Exception as e:
            errs.append(f"components-invalid: JSON: {e}")
    if not lp.is_file():
        errs.append(f"calibrate-missing: {lp}")
    else:
        try:
            ldata = json.loads(lp.read_text())
            out["calibrate"] = ldata
            errs.extend(validate_calibrate(ldata, required_probes=required_probes))
        except Exception as e:
            errs.append(f"calibrate-invalid: JSON: {e}")
    return errs, out
