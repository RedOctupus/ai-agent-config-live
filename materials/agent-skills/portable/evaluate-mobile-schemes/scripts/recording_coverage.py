#!/usr/bin/env python3
"""录屏覆盖单一实现（v2.9.1 C1：guard 与 binder 共用，防两套实现漂移）。
按录屏名匹配 record_start/stop 窗口，窗口内行为连拍须晚于起点；空窗=None（n/a，不假过不误报）。
act.log 跨 run 追加时只取本录屏窗口内连拍（修全局 min(mids) 误报）。
"""
import json
import re
from pathlib import Path

def _ts(s):
    h, m, sec = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)

def read_act(d):
    act = []
    p = Path(d) / "act.log"
    if p.exists():
        for ln in p.read_text().splitlines():
            try:
                r = json.loads(ln)
                act.append((r.get("ts", ""), r.get("msg", "")))
            except Exception:
                pass
    return act

def coverage(d, mp4_name, behavior_kw="mid"):
    """返回 (record_start, first_behavior_shot, covered)；covered ∈ True/False/None(n/a)/'no-start'"""
    stem = Path(mp4_name).stem
    act = read_act(d)
    rs = [t for t, m in act if m.startswith(f"screenrecord {stem} start")]
    re_ = [t for t, m in act if m.startswith(f"screenrecord {stem} pulled") or m.startswith(f"screenrecord {stem} stop")]
    if not rs:
        return None, None, "no-start"
    latest = rs[-1]
    stops = [t for t in re_ if t >= latest]
    stop = stops[-1] if stops else "99:99:99"
    limit = None
    for t, m in act:
        if t == latest and m.startswith(f"screenrecord {stem} start"):
            mm = re.search(r"limit=(\d+)s", m)
            if mm:
                limit = int(mm.group(1))
    end = stop
    if limit is not None:
        stop_ts = _ts(stop) if stop != "99:99:99" else float("inf")
        end_ts = min(stop_ts, _ts(latest) + limit)
        end = f"{int(end_ts//3600):02d}:{int(end_ts%3600//60):02d}:{end_ts%60:06.3f}"
    pref = stem.split("-")[0]
    mids = [t for t, m in act if m.startswith("shot ") and behavior_kw in m
            and m.split(" ")[1].split("-")[0] == pref]
    in_win = [t for t in mids if latest <= t <= end]
    if in_win:
        return latest, min(in_win), True
    if mids:
        # 行为连拍存在但不在最新窗口（limit 后/起点前/stop 前/跨 run 旧窗）=未覆盖，不得 n/a 放行
        return latest, min(mids), False
    return latest, None, None