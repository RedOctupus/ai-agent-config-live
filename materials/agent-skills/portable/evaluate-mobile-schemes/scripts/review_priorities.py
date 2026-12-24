"""Advisory, condition-level choices. Time never implies product quality."""
import math

import mobile_review as m
from review_decision import enabled

need=m.need


def plan(b,state,fields):
    key=fields.get("task")
    need(enabled(state) and key in b.tasks and fields.keys()<={
        "task","difference","step","stop","cost_s","value","sequence","repeat","limit"},
        "用 flow detail 的条件号，说明差异、最短路径与停止条件")
    need(all(m.text(fields.get(x)) for x in ("difference","step","stop")),
         "分别说明改判差异 difference、下一步 step 和停止条件 stop")
    for name in ("cost_s","value"):
        v=fields.get(name,1)
        need(type(v) in (int,float) and math.isfinite(v) and 0<v<=10800,"预计秒数和增量价值应为合理正数")
    seq=fields.get("sequence",[])
    need(isinstance(seq,list) and all(m.text(x) for x in seq) and
         ("repeat" not in fields or fields["repeat"] in seq),"sequence 用真实目标选择器，重复对象须在路径内")
    if "limit" in fields:
        need(m.text(fields["limit"]),"写清工具或模型边界和未核范围")
    p=dict(fields,epoch=b.epoch,at=m.now())
    b.data.setdefault("paths",{})[key]=p
    b.history("path",task=key,plan=p)
    return p


def priority(b,key,rank):
    """Preserve exclusive scenes. Allow a more valuable discriminator to overtake ordinary work."""
    p=b.data.get("paths",{}).get(key,{})
    if rank<2 or not b.data.get("paths"):
        return rank,0
    if p.get("epoch")!=b.epoch:
        return rank,0
    if p.get("limit"):
        return 5,0
    if p:
        return 2,-p.get("value",1)/p.get("cost_s",180)
    return rank,0


def recent_ops(b,rid):
    return sorted((r for r in b.data["ops"].values() if r.get("epoch")==b.epoch
                   and rid in r.get("ids",[])),key=lambda x:x.get("at",0))


def confirmed(op):
    return (op.get("status")=="observed" and op.get("issued") and
            (op.get("resolution")=="confirmed" or op.get("changed") and
             op.get("effect") in ("matched","observed","checked","confirmed")))


def progress(sequence,ops):
    index=0
    for op in ops:
        if index==len(sequence):
            break
        if confirmed(op) and sequence[index] in [op.get("target"),*op.get("effects",[])]:
            index+=1
    return index


def before_repeat(b,rid,target):
    """Only an explicit prerequisite can stop scaling an otherwise calibrated step."""
    plans=b.data.get("paths",{})
    focus=b.data.get("focus")
    matches=[p for k,p in plans.items() if k in b.tasks and rid in b.tasks[k]["ids"] and p.get("epoch")==b.epoch]
    if not matches:
        return
    p=plans[focus] if focus in plans and plans[focus] in matches else matches[-1]
    seq=p.get("sequence",[])
    if not seq:
        return
    i=progress(seq,[r for r in recent_ops(b,rid) if r.get("at",0)>=p["at"]])
    if p.get("repeat")==target and seq.index(target)<=i:
        return
    need(i<len(seq) and target==seq[i],
         ("首例尚未覆盖 "+seq[i] if i<len(seq) else "已走完声明路径")+"，不放大重复操作。"+p["stop"])


def guidance(p,estimate,used,ops):
    """An overrun or a long interval alone is not a reason to interrupt a reviewer."""
    misses=0
    for op in reversed(ops):
        if confirmed(op):
            break
        if (op.get("status")=="not_sent" or op.get("effect") in ("mismatch","failed")
                or op.get("status")=="observed" and op.get("changed") is False):
            misses+=1
        else:
            break
    stalled=bool(p.get("limit")) or misses>=2
    redirect=bool(estimate and used is not None and used>estimate and stalled)
    info={k:v for k,v in p.items() if k in ("difference","step","stop","cost_s","value","limit")}
    info.update(estimate_s=estimate,used_s=used,redirect=redirect,consecutive_empty=misses)
    if p.get("sequence"):
        n=progress(p["sequence"],[x for x in ops if x.get("at",0)>=p.get("at",0)])
        info["next_target"]=p["sequence"][n] if n<len(p["sequence"]) else None
    if redirect or p.get("limit"):
        info["advice"]="先用已有原件，仍缺关键事实就换路、按职责求助或标明边界并转题。不要反复重置。"
    elif used is not None and estimate and used>estimate:
        info["advice"]="已超预估，尚无持续停滞依据。有新增事实可继续，按停止条件转题。"
    return info


def merged(ranges):
    out=[]
    for a,z in sorted(ranges):
        if z<=a:
            continue
        if out and a<=out[-1][1]:
            out[-1][1]=max(out[-1][1],z)
        else:
            out.append([a,z])
    return out


def duration(ranges):
    return sum(z-a for a,z in merged(ranges))


def attribution(visits,spans):
    """Per-category times may overlap. Shared time is a tag, never another charge."""
    ranges=merged(visits)
    if not ranges:
        return dict(elapsed_s=None,accounted_s=None,other_s=None,overlap_s=None,shared_s=None)
    parts={}
    for kind,a,z in spans:
        for x,y in ranges:
            if min(z,y)>max(a,x):
                parts.setdefault(kind,[]).append((max(x,a),min(y,z)))
    shared=parts.pop("shared",[])
    totals={k:round(duration(times),3) for k,times in parts.items()}
    accounted=duration([span for times in parts.values() for span in times])
    elapsed=duration(ranges)
    return dict(elapsed_s=round(elapsed,3),accounted_s=round(accounted,3),by_kind=totals,
                shared_s=round(duration(shared),3) if shared else None,
                other_s=round(max(0,elapsed-accounted),3),
                overlap_s=round(max(0,sum(totals.values())-accounted),3))


def advice(root,state,specs,b,key):
    from review_task_time import read,planned,_end
    rid=b.tasks[key]["ids"][0]
    p=b.data.get("paths",{}).get(key,{})
    if p.get("epoch")!=b.epoch:
        p={}
    data=read(root,state,specs)
    clock=data["rows"].get(rid,{})
    visits=list(clock.get("spans",[]))
    if data["active"]==rid:
        visits.append([data["since"],_end(root,state,m.now())])
    spans=[]
    for op in b.data["ops"].values():
        if rid not in op.get("ids",[]):
            continue
        a,x,y,z=(op.get(k) for k in ("at","issued","returned","ended"))
        if x and y and x<=y:
            spans.append(("device",x,y))
            if z and y<=z:
                spans.append(("readback",y,z))
        if a and z and len(op["ids"])>1:
            spans.append(("shared",a,z))
    for s in state.get("validation_spans",[]):
        if rid in s["ids"]:
            spans.append(("validation",s["start"],s["end"]))
            if len(s["ids"])>1:
                spans.append(("shared",s["start"],s["end"]))
    from review_rebind import history
    for e in history(root):
        if e.get("start") and e.get("end"):
            spans.append(("recovery",e["start"],e["end"]))
    time=attribution(visits,spans)
    estimate=clock.get("estimate_s") or planned(state,specs)[0][rid]["estimate_s"]
    hint=guidance(p,estimate,time["elapsed_s"],recent_ops(b,rid))
    hint.setdefault("difference",b.tasks[key].get("quote") or b.tasks[key]["goal"])
    hint.setdefault("step","优先复用现有原件。先核首例能否区分相邻档，再决定是否批量")
    hint.setdefault("stop","覆盖必要事实就转题。无新增信息时换路或保留未核范围")
    return dict(hint,time=time)
