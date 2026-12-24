#!/usr/bin/env python3
"""v2.9 通道守卫（机械强制，thinking-side 规则的脚本化）：
 1 save-only：活体(ticking)快照读取前须有保存（否则读的是上次保存态）
 2 录屏覆盖：被证行为连拍(mid*)须晚于 record_start（起点在前）
 3 日志会话级：用 logcat -d 计数须有 logcat -c（或 pid 过滤声明）
 4 --only 前置自保证：支持 --only 的探针须有前台自保证（mCurrentFocus/fresh）
 5 缓存 bounds：点击包装须刷新定位（quick_nodes）再 tap
用法: python3 guard_channel.py --probe-dir D [--source probe.py] [--behavior-shots mid]
输出 JSON {passed, violations}；exit 1 有违规。
"""
import argparse, json, re
from pathlib import Path

TICKING = {"NAVIGATING", "OFF_ROUTE_WARNING", "REROUTING"}

def load_act(d):
    ev = []
    p = d / "act.log"
    if p.exists():
        for ln in p.read_text().splitlines():
            try:
                r = json.loads(ln)
                ev.append((r.get("ts", ""), r.get("msg", "")))
            except Exception:
                pass
    return ev

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe-dir", required=True)
    ap.add_argument("--source", default=None)
    ap.add_argument("--behavior-shots", default="mid")
    a = ap.parse_args()
    d = Path(a.probe_dir)
    v = []
    act = load_act(d)
    # 1 save-only：ticking 快照读取前须有 save（自上次 start 以来）
    snaps = []
    sp = d / "snapshots.jsonl"
    if sp.exists():
        for ln in sp.read_text().splitlines():
            try:
                r = json.loads(ln)
                snaps.append((r.get("ts", ""), r.get("tag", ""), (r.get("snap") or {}).get("navigation", {}).get("status")))
            except Exception:
                pass
    for ts, tag, status in snaps:
        if status not in TICKING:
            continue
        prior = [m for t, m in act if t <= ts]
        starts = [i for i, m in enumerate(prior) if m.startswith("click start_navigation")]
        if not starts:
            continue
        since = prior[starts[-1]:]
        if any(m.startswith("click stop_navigation") or "force-stop" in m for m in since):
            continue  # 停止/强杀后的读取=保存态/恢复态，合法
        if not any(m.startswith("click save_route") for m in since):
            v.append(f"save-only: snap {tag} 读活体({status})但自上次 start 以来无 save")
    # 2 录屏覆盖：单一实现 recording_coverage（按录屏名+窗口，跨 run 安全）
    import recording_coverage as rc
    for mp4 in sorted(d.glob("*.mp4")):
        rs, fb, cov = rc.coverage(d, mp4.name, a.behavior_shots)
        if cov is False:
            v.append(f"recording-coverage: {mp4.name} 起点 {rs} 晚于行为连拍 {fb}（录屏缺被证行为）")
        elif cov == "no-start":
            v.append(f"recording-coverage: {mp4.name} 无 record_start 记录")
    # 3/4/5 源码级
    if a.source:
        src = Path(a.source).read_text()
        import re as _re
        # 语义等价类（v2.9.2 G）：认语义不认本项目字面量，等价合法写法不得误报
        if "logcat -d" in src and not (_re.search(r"logcat -c", src) or _re.search(r"pid", src, _re.I) or _re.search(r"--since|time.filter", src, _re.I)):
            v.append("session-scope: 用 logcat -d 但无会话级过滤（-c/pid/时间窗任一）")
        if "--only" in src and not _re.search(r"mCurrentFocus|ResumedActivity|dumpsys (window|activity)", src):
            v.append("precondition: 支持 --only 但无前台查询自保证（mCurrentFocus/ResumedActivity/dumpsys 任一）")
        if "bounds_cache" in src and not _re.search(r"quick_nodes|\.nodes\(|dump|uiautomator", src):
            v.append("stale-bounds: 用缓存 bounds 但点击前未刷新定位（quick_nodes/nodes/dump 任一）")
    print(json.dumps({"passed": not v, "violations": v}, ensure_ascii=False, indent=1))
    return 1 if v else 0

if __name__ == "__main__":
    raise SystemExit(main())