"""Wall time attributed to a primary rubric ID. Optional, independent of grades and the deadline."""
import fcntl
import math
from pathlib import Path

import mobile_review as m
import review_guidance as guide
from review_objections import digest, scope
import tier3_review as t3

INVALID = guide.INVALID + (IndexError, ImportError)
FORMAT = "mobile-task-time/1"
LIMIT = 1024 * 1024


def weight(spec, plan):
    """Cold-start seconds. Use declared work, never scores, evidence or model identity."""
    tags = set(plan.get("types", []))
    cost = 420 if m.hard(spec) else 180
    cost += 45 * min(4, max(0, plan.get("rounds", 1) - 1))
    cost += 30 * min(4, max(0, max(plan.get("min_targets", 0), len(plan.get("targets", []))) - 1))
    cost += 45 * len(tags & {"边界", "组合", "环境", "恢复", "时序"})
    if plan.get("race"):
        cost += 90
    return cost


def limits(seconds):
    # A short task needs time to capture the next observation. Never extend the session.
    return max(30, min(180, math.ceil(seconds / 20) * 5))


def estimates(specs, plan, window, supplied=None):
    """Keep explicit predictions intact. Distribute at most 80% to the remaining automatic estimates."""
    given = {rid:int(v * 60) for rid,v in (supplied or {}).items()}
    base = {rid:weight(s,plan.get(rid,{})) for rid,s in specs.items() if rid not in given}
    pool = max(0, int(window * 0.80) - sum(given.values()))
    total = sum(base.values())
    # A plan that already exceeds the available time should reveal the gap, not zero out other work.
    ratio = min(1, pool / total) if total and pool >= 30 * len(base) else 1
    result = {}
    for rid in specs:
        target = given[rid] if rid in given else max(30, int(base[rid] * ratio / 15) * 15)
        result[rid] = dict(estimate_s=target, limit_s=target + limits(target),
                           source="量表预估" if rid in given else "规则估算")
    return result


def enabled(state):
    return state.get("workflow") == "2.11" and state.get("task_clock") == 1


def observation_estimates(specs,plan,supplied=None):
    """Use one prediction for the assistant's preview and the lead's observation threshold."""
    given=supplied or {}
    rows={}
    for rid,spec in specs.items():
        target=int(given[rid]*60) if rid in given else weight(spec,plan.get(rid,{}))
        rows[rid]=dict(estimate_s=target,limit_s=target,source="量表预估" if rid in given else "规则估算")
    return rows


def planned(state, specs):
    warning = None
    given = {}
    if state.get("guide_file"):
        try:
            path = Path(state["guide_file"])
            m.need(path.name == ".mobile-guide-" + state["rubric_sha"] + ".json", "量表版本不符")
            given = guide.load(path, state["rubric_sha"], specs).get("estimate_min", {})
        except INVALID:
            warning = "量表预估未通过校验，未开始项采用规则估算。"
    start, end = state["windows"][0] if state.get("windows") else (state["start"], state["deadline"])
    if state.get("flow"):
        # A prediction is only an observation threshold. Never allocate a reserve or a grace period.
        return observation_estimates(specs,state.get("tier3_plan",{}),given),warning
    return estimates(specs, state.get("tier3_plan", {}), end-start, given), warning


def _path(root):
    folder = root / "review"
    file = folder / "task-time.json"
    m.need(folder.resolve() == folder and folder.is_dir() and not file.is_symlink(), "计时路径异常")
    return file


def _number(t):
    return type(t) in (int, float) and math.isfinite(t) and t >= 0


def read(root, state, specs):
    path = _path(root)
    if not path.exists():
        return dict(format=FORMAT, scope=scope(state), active=None, since=None, rows={})
    m.need(path.is_file() and path.stat().st_size <= LIMIT, "计时文件异常")
    data = m.read(path)
    checksum = data.pop("checksum")
    m.need(data["format"] == FORMAT and data["scope"] == scope(state) and digest(data) == checksum,
           "计时记录与本轮不符")
    rows = data["rows"]
    m.need(isinstance(rows,dict) and set(rows) <= specs.keys(), "计时题号异常")
    for row in rows.values():
        t = row["estimate_s"]
        m.need(type(t) is int and 0 < t <= 10800 and row["limit_s"] == (t if state.get("flow") else t + limits(t))
               and row["source"] in ("量表预估", "规则估算") and _number(row["elapsed"])
               and type(row["visits"]) is int and row["visits"] >= 0, "计时字段异常")
    rid = data["active"]
    m.need((rid is None and data["since"] is None) or
           (rid in rows and rows[rid]["visits"] and _number(data["since"])), "当前计时异常")
    return data


def _end(root, state, now):
    end = min(now, state["deadline"])
    if state.get("closed") or state.get("halt"):
        end = min(end, state.get("closed_at", state["updated"]))
    flag = root / "review/.user-control"
    if flag.is_file() and not flag.is_symlink():
        end = min(end, flag.stat().st_mtime)
    return end


def _change(root, state, specs, rid=None, *, accepted=None, seal=False):
    path = _path(root)
    # Keep timer writes apart from the grade lock. A busy timer must not stall a command.
    lease = path.with_suffix(".lock")
    m.need(not lease.is_symlink() and (not lease.exists() or lease.is_file()), "计时锁异常")
    with lease.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = read(root,state,specs)
        prev = data["active"]
        if accepted is not None and prev not in accepted:
            return
        now = m.now()
        if rid is not None:
            m.need(rid in specs, "计时须用本轮题号")
            m.need(not (m.user_controls(root) or state.get("halt") or state.get("closed")
                        or now >= state["deadline"]), "接管、到点或停手后不能开始计时")
        if prev == rid and not seal:
            return
        if seal and data.get("sealed_at") == state.get("closed_at", state["updated"]):
            return
        rows = data["rows"]
        if prev:
            rows[prev]["elapsed"] += max(0, _end(root,state,now) - data["since"])
            if state.get("workflow_release")=="3.3.0":
                rows[prev].setdefault("spans",[]).append([data["since"],_end(root,state,now)])
        if seal or rid:
            plan, warning = planned(state,specs)
            if seal and warning:
                data["warning"] = warning
            for k in (specs if seal else (rid,)):
                if not rows.get(k,{}).get("visits"):
                    rows[k] = dict(plan[k],elapsed=0,visits=0)
            if rid:
                rows[rid]["visits"] += 1
        data.update(active=rid, since=now if rid else None)
        if seal:
            data["sealed_at"] = state.get("closed_at",state["updated"])
        else:
            data.pop("sealed_at",None)
        m.write(path,dict(data,checksum=digest(data)))


def change(root, state, specs, ids=(), *, accepted=None, seal=False, explicit=False):
    """Start before a long operation. Only the first ID owns the interval, even if evidence is shared."""
    if not enabled(state):
        if explicit:
            raise ValueError("旧单未启用逐题计时")
        return
    try:
        if ids:
            m.need(all(k in specs for k in ids), "计时须用本轮题号")
        _change(root,state,specs,ids[0] if ids else None,accepted=accepted,seal=seal)
        if ids and state.get("flow"):
            from review_flow_io import select
            select(root,state,ids[0])
    except INVALID:
        if explicit:
            raise


def snapshot(root,state,specs,*,at=None):
    """Pure projection for the view, receipts and both assistants. Never touches the device."""
    if not enabled(state):
        return {}
    try:
        data = read(root,state,specs)
        now = m.now() if at is None else at
        ended = bool(state.get("closed") or state.get("halt") or now >= state["deadline"])
        user = m.user_controls(root)
        active = None if ended or user else data["active"]
        end = _end(root,state,now)
        if ended and set(data["rows"]) == specs.keys():
            plan, warning = {}, data.get("warning")
        else:
            plan, warning = planned(state,specs)
        pending = set(t3.summary(state)["pending"]) | set(state.get("_unavailable",{}))
        items, overdue, buffer = {}, [], []
        done = timed = late = left = total = 0
        for rid in specs:
            row = data["rows"].get(rid)
            entry = state.get("items",{}).get(rid,{})
            complete = entry.get("tier") is not None and rid not in pending
            visits = row["visits"] if row else 0
            basis = row if visits or (ended and row) else plan[rid]
            target, limit = basis["estimate_s"], basis["limit_s"]
            used = None
            if visits:
                seconds = row["elapsed"]
                if rid == data["active"]:
                    seconds += max(0, end-data["since"])
                used = int(seconds)
            if used is None:
                zone="未计时"
            elif state.get("flow"):
                zone="超预估" if seconds>target else "预估内"
            else:
                zone="超时" if used>limit else "缓冲内" if used>target else "预算内"
            current = rid == active
            finished = complete and not current
            status = ("进行中" if current else "已完成" if finished else "未完成" if ended else
                      "待复测" if entry.get("tier") is not None else "已暂停" if visits else "未开始")
            item = dict(estimate_s=target,limit_s=limit,source=basis["source"],used_s=used,
                        visits=visits,zone=zone,status=status,finished=finished)
            if used is not None:
                item["over_s"] = max(0, used-limit)
                if zone in ("超时","超预估"):
                    overdue.append(rid)
                elif zone == "缓冲内":
                    buffer.append(rid)
            items[rid] = item
            total += target
            if finished:
                done += 1
                timed += int(bool(visits))
                late += int(zone == "超时")
            else:
                left += max(0,target-(used or 0))
        remaining = 0 if ended else max(0,int(state["deadline"]-now))
        out = dict(active=active,items=items,overdue=overdue,buffer=buffer,estimate_s=total,
                   unspent_s=left,remaining_s=remaining,pressure=not ended and left > remaining,
                   finished=done,finished_timed=timed,finished_late=late,
                   finished_in_budget=sum(r["finished"] and r["zone"] in ("预算内","预估内") for r in items.values()),
                   finished_in_buffer=sum(r["finished"] and r["zone"]=="缓冲内" for r in items.values()),
                   paused=user,ended=ended)
        if warning:
            out["warning"] = warning
        if state.get("flow"):
            out.update(observe_only=True,pressure=False)
        return out
    except INVALID:
        return {"warning":"逐题计时暂不可用，继续按原时限操作。请核对本轮计时文件。"}


def brief(root,state,specs,ids=(),*,at=None):
    result = snapshot(root,state,specs,at=at)
    if not result.get("items"):
        return result
    rows = result.pop("items")
    rid = result["active"]
    if rid:
        row = result["current"] = rows[rid]
        if row["zone"] == "超时":
            result["hint"] = "已超过安全上限。先保留有效证据，再核剩余覆盖，决定继续或换题。"
        elif row["zone"] == "缓冲内":
            result["hint"] = "已进入缓冲。核当前增量、剩余时间与其他题覆盖。"
    if result["pressure"]:
        result["coverage_hint"] = "未完成题的未用预估已超过剩余时限，留意整体覆盖。"
    if ids:
        result["selected"] = {k:rows[k] for k in ids if k in rows}
    elif not rid and not (result["ended"] or result["paused"]):
        result["hint"] = "暂无主任务。用首个 --id 自动计时，独立手操或脚本前可用 task --id 题号。"
    return result
