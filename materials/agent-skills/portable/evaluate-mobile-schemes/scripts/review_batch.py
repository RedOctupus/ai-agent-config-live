"""Batch-first entry points for new daily reviews. No device calls or grade changes."""
from pathlib import Path
from types import SimpleNamespace
import re

import mobile_review as m
import review_checkpoints as progress
import review_template as template
import review_task_time as timing
import tier3_review as t3
from review_guidance import INVALID
from review_objections import digest


def candidate(state, specs, rid):
    """Use only frozen work requirements for routing. A suggestion never creates an obligation."""
    plan = state.get("tier3_plan", {}).get(rid, {})
    return (rid in specs and not m.hard(specs[rid]) and
            (plan.get("rounds", 1) > 1 or plan.get("race") or
             bool(set(plan.get("types", ())) & {"重复", "边界", "时序"})))


def before_run(root, state, specs, args):
    """Require an explicit choice before starting a standalone command, never on save or capture."""
    reason = args.manual_reason
    if reason is not None:
        m.need(args.id and reason.isprintable() and 4 <= len(reason.strip()) <= 160,
               "--manual-reason 须指定 --id 并简述本次单独执行的原因，4–160 字，不含凭证")
    if not state.get("identity") or state.get("gate_pending") or m.unmet_gates(state,specs,root=root):
        return
    rid = args.id[0] if args.id else timing.brief(root,state,specs).get("active")
    if not candidate(state,specs,rid) or reason:
        return
    # Generated templates also diagnose a missing --go themselves, before touching a device.
    if args.id and len(args.cmd) >= 2:
        pos = 2 if args.cmd[1] == "-B" else 1
        if (len(args.cmd) > pos and re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)?)?", Path(args.cmd[0]).name)
                and template.usage(root,state,rid,args.cmd[pos])):
            return
    from review_verification import enabled
    if enabled(state):
        raise ValueError(f"{rid} 用 script 逐步核动作，或 repeat --id {rid} 校准本机首例后使用原样模板")
    if state.get("flow"):
        raise ValueError(f"{rid} 先核本机首例，用 repeat --id {rid} 校准。单次外部操作须给 --external 和 --manual-reason")
    raise ValueError(f"{rid} 先核首例。未启动本次命令。用 review_mobile repeat --id {rid}，"
                     "手操首例加 --blank hdc 或 --blank adb。核实后按 command 运行。"
                     f"单次采样、已有集成或不适合批量时，在 -- 前给 --id {rid} 和 --manual-reason 具体原因。")


def generated(root, state, specs):
    """Only trust summaries bound to this local artifact and current time window."""
    folder = root/"review"/"repeat_templates"
    m.need(folder.resolve()==folder and not folder.is_symlink(),"模板索引路径异常")
    rows = {}
    for p in folder.glob("repeat_*.json"):
        m.need(p.resolve()==p and p.is_file() and p.stat().st_size<4096,"模板索引异常")
        entry = m.read(p)
        m.need(entry.pop("checksum",None)==digest(entry), "模板索引已变")
        rid = entry.get("id")
        if rid not in specs or entry["scope"] != template.binding(state,rid):
            continue
        path = root/"scripts"/entry["file"]
        m.need(template.template_receipt(root,path)==p and entry["kind"] in ("example","blank"),
               "模板索引与脚本不符")
        if state["start"] <= entry["created"] <= m.now() and path.is_file():
            key = (rid, entry["kind"])
            if entry["created"] > rows.get(key,{}).get("created",0):
                rows[key] = entry
    return rows


def script_log(session,result):
    """The broker writes this using its observed steps. The user's Python cannot declare a success."""
    from review_flow_io import edit
    steps=result["attempts"]
    issued=[x for x in steps if x.get("sent")]
    if not issued:
        return
    name=result["log"]
    root=session.root
    with edit(root,session.state) as b:
        if b.data.get("seal"):
            return
        op=b.data["ops"][issued[0]["operation"]]
        safe=[s for s in issued if s.get("inputs") and s.get("protected") and s.get("outcome")=="observed"]
        grouped=session.grouped
        item=dict(task=session.rid,epoch=op["epoch"],control=op["control"],at=op["issued"],
                  confirmed=result["confirmed"],remaining=result.get("remaining"),
                  issued=len(issued),batch=grouped,repeated=sum(bool(x.get("calibrated")) for x in safe),
                  operations=[x["operation"] for x in issued],
                  log=name,sha=m.sha(root/name),status="暂停" if result.get("reason") else result.get("batch"),
                  signature=safe[-1]["signature"] if safe else None,
                  source=issued[-1].get("before"),result=issued[-1].get("after"))
        b.data.setdefault("scripts",[]).append(item)


def script_summary(b,root):
    result={}
    suggestions=set()
    previous={}
    started=set()
    verified=set()
    for item in b.data.get("scripts",[]):
        rid=item["task"]
        current=item["epoch"]==b.epoch and item["control"]==b.data["control"]
        if not current:
            continue
        file=root/item["log"]
        if file.resolve()!=file or not file.is_file() or m.sha(file)!=item["sha"]:
            result[rid]=dict(status="待核",reason="脚本原始记录已变")
            continue
        if item["batch"]:
            started.add(rid)
            if item.get("repeated",0)>0:
                verified.add(rid)
            suggestions.discard(rid)
            previous.pop(rid,None)
            result[rid]={k:item[k] for k in ("status","confirmed","remaining","issued","log")}
        elif item.get("signature") and item["confirmed"]:
            if previous.get(rid)==item["signature"]:
                suggestions.add(rid)
            previous[rid]=item["signature"]
        else:
            previous.pop(rid,None)
            suggestions.discard(rid)
    return dict(script=result,started=sorted(started),verified=sorted(verified),suggested=sorted(suggestions))


def summary(root, state, specs, clock=None):
    """Generation, a managed checkpoint and a confirmed change are distinct observations."""
    out = {}
    try:
        made = {rid for rid,_ in generated(root,state,specs)}
    except INVALID:
        made = set()
        out["warning"] = "模板索引暂不可用，工具使用情况待核"
    started, verified, manual = set(), set(), {}
    for run in state.get("runs",[]):
        if not run.get("ids") or run["at"] < state["start"]:
            continue
        rid = run["ids"][0]
        if run.get("manual_reason"):
            manual.setdefault(rid,[]).append(run["manual_reason"])
        if run.get("checkpoint"):
            started.add(rid)
            if run["checkpoint"]["confirmed"]:
                verified.add(rid)
    from review_verification import enabled
    if enabled(state):
        from review_flow_io import load
        try:
            actual=script_summary(load(root,state),root)
            started.update(actual.pop("started"))
            verified.update(actual.pop("verified"))
            out.update(actual)
        except INVALID:
            out["warning"]="受管脚本记录暂不可核，批量进展待确认"
    pending = set(t3.summary(state)["pending"])
    if clock is None:
        clock = timing.brief(root,state,specs)
    touched = set(state["items"]) | set(clock.get("overdue",[])) | set(clock.get("buffer",[]))
    attention = (touched & pending) - verified
    out.update(generated=sorted(made), generated_only=sorted(made-started),
               started=sorted(started), verified=sorted(verified), manual=manual,
               attention=[k for k in specs if k in attention and candidate(state,specs,k)])
    return out


def prepare(root,state,specs,rid,result,step,device):
    """Read only the completed action. Never infer missing clicks or retry a failed sample."""
    current = (result if "repeat_progress" in result or "repeat_warning" in result
               else progress.recent(root,state,[rid]))
    latest = current.get("repeat_progress",{}).get(rid)
    if current.get("repeat_warning"):
        result["repeat_warning"] = current["repeat_warning"]
        step["advice"] = "批量记录待核，先查原件，不重发。"
        return
    if latest:
        if current is not result:
            result.update(current)
        step["advice"] = latest.get("next","确认本批原件与三档轮次，不重放已完成动作。")
        return
    step["repeat"] = "review_mobile repeat --id "+rid
    made = generated(root,state,specs)
    row = made.get((rid,"example"))
    if not row and not result.get("repeat_hint"):
        row = made.get((rid,"blank"))
    if state.get("flow"):
        from review_flow_io import load
        if row and (row.get("epoch")!=load(root,state).epoch or
                    row["kind"]=="blank" or
                    m.sha(root/"scripts"/row["file"])!=row["sha"]):
            row=None
        if not row and device:
            step["advice"]="先用 act 或 segment 做本机首例，再核对真实变化和受保护对象"
            return
    if row:
        path = root/"scripts"/row["file"]
        m.need(not device or row["device"]==device,"模板平台不同，核实设备后用 repeat 另取。")
        step["template"] = str(path)
        step["command"] = template.command(rid,path)
        step["advice"] = "本题已有模板，核对脚本、首例和当前条件。换动作或条件用 repeat 另取。"
        return
    if not device and (not result.get("part") or not result.get("sent") or result.get("issues")):
        return
    args = SimpleNamespace(id=rid,part=None if device else [result["part"]],last=None,
                           blank=device,values=None,times=None,cap=None,check=None)
    batch = template.generate(root,state,specs,args,automatic=True,proposals=result.get("suggested_checks",{}))
    if not batch:
        return
    result["batch_template"] = batch
    if "script_candidate" in batch:
        step.pop("repeat",None)
        step["advice"]=batch["script_candidate"]["next"]
        return
    if "path" not in batch:
        step["advice"] = "首例未对上建议。查 first_check，若输入与点击分两段，用 "+step["repeat"]+" --last 2 核对，不重发。"
        return
    step["template"] = batch["path"]
    step["advice"] = ("先在模板中填已验证的单次函数。" if device else "已生成本轮候选。") + (
        "核动作、实际变化和保护项，只给剩余输入，按 batch_template.command 小批验证。")


def front(root,state,specs,result,ids=(),*,submitted=None,device=None):
    """Put decisions before verbose evidence. Failure here must never change a command's outcome."""
    if not state.get("batch_first"):
        return
    try:
        if (state.get("halt") or state.get("closed") or m.now()>=m.capture_end(state) or
                m.user_controls(root) or m.manual_stop_pending(root)):
            return
        clock = result.get("task_time",{})
        here = list(dict.fromkeys(submitted or ids or ()))
        rid = here[0] if here else clock.get("active")
        if rid not in specs:
            return
        row = clock.get("selected",{}).get(rid) or (clock.get("current",{}) if clock.get("active")==rid else {})
        plan = state.get("tier3_plan",{}).get(rid,{})
        goal = specs[rid].get("anchors",{}).get("3","")
        step = dict(id=rid,zone=row.get("zone"),used_s=row.get("used_s"),limit_s=row.get("limit_s"),
                    estimate_s=row.get("estimate_s"),remaining_s=clock.get("remaining_s"),
                    pressure=clock.get("pressure"),rounds=plan.get("rounds",1),tier3=goal)
        work = result.get("work",{})
        step["business"] = {k:work[k] for k in ("judged","measured","eligible") if k in work}
        if submitted:
            step["pending_here"] = [k for k in here if k in result.get("tier3_gate",{}).get("pending",[])]
            if step["pending_here"]:
                step["advice"] = "初判与三档分开。先用 draft --id "+step["pending_here"][0]+" 核已有原件，离开前补齐顺路增量。"
        elif result.get("issues") or result.get("reason") or result.get("errors"):
            step["advice"] = "先查首个差异与现场，前提未恢复不重发。"
        elif ((candidate(state,specs,rid) or rid in result.get("suggested_checks",{}))
              and not result.get("path") and (ids or device) and not state.get("gate_pending")):
            prepare(root,state,specs,rid,result,step,device)
        if not m.hard(specs[rid]):
            if row.get("zone")=="超时":
                step["advice"] = "已超时，保住难恢复证据后优先换题。继续限能补齐的缺口，不盲重试。" + step.get("advice","")
            elif row.get("zone")=="缓冲内" or clock.get("pressure"):
                step["advice"] = "收紧探索，当场核最短三档增量，保存后转下一题。" + step.get("advice","")
        if m.user_controls(root) or m.manual_stop_pending(root) or m.now()>=m.capture_end(state):
            result.pop("batch_template",None)
            return
        tail = result.copy()
        result.clear()
        result.update(next_step=step,**tail)
    except (IndexError, SyntaxError, *INVALID) as exc:
        result["batch_warning"] = "批量提示暂缺，原动作不重发。"+str(exc)[:140]


def brief(result):
    """Keep risks and decisions visible without streaming the full guide and budget table."""
    return {k:v for k,v in result.items() if k in (
        "next_step","batch_template","suggested_checks","support","other_notes","manual_tools","focus",
        "adapters","repeat_progress","repeat_hint") or k.endswith("_warning")}
