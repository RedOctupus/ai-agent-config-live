#!/usr/bin/env python3
"""复核模式只提示取证方法。正式模式可用本工具生成演绎台账。

--effect-path 输入 {item: {effect_path, code_pointer, argument}}。
未提供充分依据时沿用实测，分类本身不证明达档。
"""
import json, re, argparse, sys
from pathlib import Path
from rubric_ids import canonical_id

DET = {"pure_recompute", "db_write", "prefs_write", "state_machine", "timestamp_pure"}
RENDER = {"render", "system_boot"}
COUNT = r"(?<![第\d])(?:[2-9]|[1-9]\d+|[两二三四五六七八九十百千万][一二三四五六七八九十百千万]*)\s*[轮次遍]"
REP = re.compile(COUNT + r"|多[轮次遍]|(?<![无不])重复|反复|往返|连续|交错|密集|来回")
# 只用于兼容已冻结的正式报告，新增提示不扩张双清单。
LEGACY_LIST = re.compile(r"\d+\s*轮|十轮|二十轮|反复|往返|连续")
LIVE = re.compile(r"迟到|延迟|超时|乱序|先后顺序|时序|竞态|并行|并发|逐帧|掉帧|时间线|重启|冷启动|杀进程|重进|"
                  r"系统|渲染|权限|焦点|朗读|布局|换行|键盘|录屏|动画|触控|弹窗|遮罩|通知|崩溃|"
                  r"每[轮次遍]|逐[轮次遍]|各一[轮次遍]|独立日志|完整窗口|毫秒|\d+\s*(?:秒|ms\b)", re.I)
LIMIT = re.compile(r"上限|下限|超限|阈值|边界|容量|满额|溢出|至少\s*[一二两三四五六七八九十百千\d]+\s*[条本项个张]")


def pressure_mode(anchor):
    """按最高档增量给出优先提示，混合条件须逐句核对。"""
    if not isinstance(anchor, str):
        return None
    if LIVE.search(anchor):
        return "实测"
    if LIMIT.search(anchor):
        return "边界"
    if re.search(COUNT, anchor) or (REP.search(anchor) and re.search(
            r"附[^。；]{0,32}(?:对照|日志|截图|快照|录屏)", anchor)):
        return "实测"
    if REP.search(anchor):
        return "核实可否推断"
    return None


def top_three(spec):
    anchors = spec.get("anchors")
    return isinstance(anchors, dict) and set(anchors) == {"0", "1", "2", "3"}


def suggested_mode(spec):
    anchor = (spec.get("anchors") or {}).get("3")
    mode = pressure_mode(anchor)
    if mode and (spec.get("type") == "hard-gate" or "硬门槛" in str(spec.get("dimension", ""))
                 or "硬门槛" in str(spec.get("action", ""))):
        return "实测"
    return mode


def tier3_hints(specs):
    groups = {}
    for rid, spec in specs.items():
        mode = suggested_mode(spec) if top_three(spec) else None
        if mode:
            groups.setdefault("若补三档·" + mode, []).append(rid)
    return groups


def classify(rubric_path, records_dir, effect_path):
    raw = json.loads(Path(rubric_path).read_text())
    items = raw if isinstance(raw, list) else raw["items"]
    ep = json.loads(Path(effect_path).read_text())
    ledger = {}
    errs = []
    for r in items:
        rid = str(r.get("rubric-id", r.get("id")))
        key = canonical_id(rid)
        rec_path = Path(records_dir) / f"{key}.json"
        rec = json.loads(rec_path.read_text()) if rec_path.exists() else {}
        tier = (rec.get("verdict") or {}).get("tier")
        flags = rec.get("rubric_flags") or []
        e = ep.get(rid) or ep.get(key) or ep.get(key.lstrip("R")) or {}
        path_kind = e.get("effect_path")
        mode = suggested_mode(r)
        if not mode or "4" in r["anchors"]:
            ledger[rid] = {"class": "not-applicable", "reason": "无适用的三档压力提示", "code_pointer": e.get("code_pointer", ""), "argument": e.get("argument", "")}
            continue
        if tier is not None and tier <= 1:
            cls, reason = "not-deducible-defect", "重复行为本身存在缺陷（档<=1），不得演绎"
        elif path_kind == "unreachable" or "unreachable-sample" in flags:
            cls, reason = "not-deducible-unreachable", "缺控件或缺样本，重复子句不可达"
        elif path_kind in RENDER:
            cls, reason = ("not-deducible-render" if path_kind == "render" else "not-deducible-system"), "通过条件依赖渲染/系统非确定性，须实证"
        elif mode != "核实可否推断":
            cls, reason = "empirical", "按锚点实测次数、边界或动态效果"
        elif (path_kind in DET and tier in (2, 3) and not rec.get("untested")
              and all(isinstance(e.get(k), str) and e[k].strip() for k in ("code_pointer", "argument"))):
            cls, reason = "deductive", "通过条件为状态/输入/时间的确定函数，源码可演绎＋抽查兜底"
        else:
            cls, reason = "empirical", "未提供充分的确定性依据，按实测判定"
        ledger[rid] = {"class": cls, "reason": reason, "code_pointer": e.get("code_pointer", ""), "argument": e.get("argument", "")}
    return ledger, errs

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rubric", required=True)
    ap.add_argument("--records", required=True)
    ap.add_argument("--effect-path", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    ledger, errs = classify(a.rubric, a.records, a.effect_path)
    Path(a.out).write_text(json.dumps(ledger, ensure_ascii=False, indent=1))
    print(json.dumps({"passed": not errs, "errors": errs, "deductive": sorted(k for k, v in ledger.items() if v["class"] == "deductive"),
                      "not_deducible": sorted(k for k, v in ledger.items() if v["class"].startswith("not-deducible"))}, ensure_ascii=False))
    return 1 if errs else 0

if __name__ == "__main__":
    sys.exit(main())
