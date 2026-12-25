"""Two-stage, version-bound review in the assistant's workspace.

The first packet contains original conditions and neutral material aliases. The
reviewer can see the actual claim only after recording a bounded observation.
"""
from pathlib import Path
import os
import shutil
import tempfile

import mobile_review as m
import review_workspace as ws
import review_audit_material as material_source
from review_objections import digest

need=m.need


def required(b,key,claim):
    t=b.tasks[key]
    if (claim.get("decisive") or claim["record"]["outcome"]!="verified" or t["gate"] or t["level"]==3 or
        m.text(claim.get("statement",{}).get("inferred")) or
        t.get("condition",{}).get("kind") in ("effect","timing") or
        any(row["form"] in ("video","image") for row in claim["evidence"]["records"])):
        return True
    # A stable sample of simple statements, with at least one baseline in a small case.
    return key==next(iter(b.tasks)) or int(claim["condition"][:4],16)%5==0


def ticket(claim):
    return claim["id"][:24]


def review_gap(b,key,claim,checks):
    if not required(b,key,claim):
        return None
    v=b.data["verification"]
    ref=ticket(claim)
    receipt=checks.get(ref,{})
    refused=next((x for x in checks.values() if x.get("basis_id")==claim.get("basis") and
                  x.get("decision") in ("mismatch","uncertain")),None)
    if refused:
        receipt=refused
    if not refused and (receipt.get("version")!=claim["id"] or not receipt.get("decision")):
        v["audit_due"][ref]=key
        return "原助手先核原件，再对照本条主张"
    v["audited"][key]=dict(version=claim["id"],known=receipt["known"],basis=receipt["basis"],
                           decision=receipt["decision"],gap=receipt.get("gap"),next=receipt.get("next"))
    if receipt["decision"]=="interpretation" and v.get("stances",{}).get(key,{}).get("version")==claim["id"]:
        return None
    if receipt["decision"]!="fits":
        return receipt["gap"]+" · "+receipt["next"]
    return None


def release(b,state,checks):
    v=b.data["verification"]
    v.pop("sweep",None)
    if v["open"] or not all(state["items"].get(k,{}).get("tier") is not None or
                             state["items"].get(k,{}).get("assessment")=="未判" for k in v["source"]["items"]):
        return
    versions={key:t.get("accepted") for key,t in b.tasks.items()}
    version=digest([b.data["scope"],versions,v["audited"],b.data["control"],
                    list(b.data["ops"]),v.get("merged"),v.get("asset"),v.get("declined",{})]+
                   ([v["looked"]] if v.get("looked") else []))
    if "stances" in v:
        version=digest([version,v["stances"],{k:[row.get("tier"),row.get("assessment")]
                        for k,row in state["items"].items()}])
    v["sweep"]=dict(version=version,conditions=list(b.tasks),examined=list(v["audited"]))
    decision=checks.get("sweep-"+version,{})
    if not decision:
        v["open"]["sweep"]="原助手按本版原表和轨迹独立查漏"
    elif decision["gaps"]:
        for key,gap in decision["gaps"].items():
            v["open"][key]=gap
    else:
        v["sweep"]["approved"]=True


def neutral(root,row,copy_file):
    sha=row["sha"]
    path=(m.report.original(root,m.snapshot(root)[0],row["file"]) if row["file"].startswith("source/") else root/row["file"])
    suffix=path.suffix.lower()
    if suffix not in {".xml",".json",".mp4",".mov",".png",".jpg",".jpeg",".webp",".log",".txt",".kt",".java",".swift"}:
        suffix=".bin"
    folder=ws.home(root)/"audit-material"
    alias=folder/(sha+suffix)
    if copy_file:
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        need(alias.resolve()==alias,"支持材料路径被重定向")
        if not alias.exists():
            with tempfile.NamedTemporaryFile(dir=folder,delete=False) as tmp:
                try:
                    with path.open("rb") as src:
                        shutil.copyfileobj(src,tmp)
                    tmp.flush()
                    need(m.sha(Path(tmp.name))==sha,"原件已变，待主评补证")
                    os.replace(tmp.name,alias)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
        need(alias.is_file() and m.sha(alias)==sha,"只读副本变化，停止核实")
    result=dict(ref=sha,form=row["form"],path=str(alias))
    if row.get("interval"):
        result["interval"]=row["interval"]
    if row.get("times"):
        result["times"]=row["times"]
    return result


def packets(b,root,state,rows,*,tickets=None):
    v=b.data["verification"]
    out={}
    inventories={}
    for ref,key in v["audit_due"].items():
        if tickets is not None and ref not in tickets:
            continue
        t=b.tasks[key]
        claim=v["claims"][key]
        material={}
        originals,notes,delivery=material_source.organize(b,key)
        if delivery and notes:
            if "bound" not in inventories:
                inventories["bound"]=material_source.inventory(root,state)
            index=inventories["bound"]
            if index:
                material[index["ref"]]=index
        informed=bool(notes and not (originals or material))
        for row in originals+(notes if informed else []):
            x=neutral(root,row,True)
            material.setdefault(x["ref"],x)
            if "interval" in x:
                intervals=material[x["ref"]].setdefault("intervals",[])
                if x["interval"] not in intervals:
                    intervals.append(x["interval"])
        item=dict(task=key,quote=t["quote"],original=v["source"]["items"][t["ids"][0]]["original"],
                  files=list(material.values()))
        motions={r["op"]:b.data["ops"][r["op"]]["gesture"] for r in originals
                 if r.get("op") and b.data["ops"][r["op"]].get("gesture")}
        if motions:
            item["gestures"]=[dict(gesture,operation=op) for op,gesture in motions.items()]
            item["gesture_note"]="host_hold_ms 是主机静止等待，hold_ms 是请求值。鸿蒙须核同次前后图、片段和应用反馈，参数回显、帧间隔与总时长均不能证明按住。"
        if informed:
            item["informed"]="仅有可能含判断的文字材料，按知情复核"
        elif notes:
            item["deferred"]=len({n["sha"] for n in notes})
            if ref in rows:
                item["compare_files"]=comparison(root,notes)
        if t["condition"].get("when"):
            item["when"]=t["condition"]["when"]
        if ref in rows:
            item["observation"]=rows[ref]["seen"]
            item["claim"]=claim["record"]
            item["statement"]=claim.get("statement",{})
        out[ref]=item
    from review_context_media import material as extra_files
    for ref,entry in v.get("look_due",{}).items():
        if tickets is not None and ref not in tickets:
            continue
        key=entry["task"]
        t=b.tasks[key]
        rid=t["ids"][0]
        out[ref]=dict(task=key,quote=t.get("quote") or t["goal"],original=v["source"]["items"][rid]["original"],
                      files=extra_files(root,state,entry,neutral),observation_only=True,
                      next="复读材料只交 observe。冲突用 alert 或最终查漏，不作判档依据")
    return out


def comparison(root,notes):
    return [neutral(root,row,True) for row in {n["sha"]:n for n in notes}.values()]


def exposure(task,statement):
    # Retain only what was actually revealed, including the shared third-tier result.
    parts=[statement[k] for k in ("observed","inferred","action","outcome") if m.text(statement.get(k))]
    return dict(item=task["ids"][0],tier=task["level"],parts=parts)


def already_known(prior,key,current):
    for row in prior:
        if not row.get("exposed"):
            continue
        if row.get("task")==key:
            return True
        other=row.get("disclosed",{})
        if (other.get("item"),other.get("tier"))!=(current["item"],current["tier"]):
            continue
        if any(a in b or b in a for a in current["parts"] for b in other["parts"]):
            return True
    return False


def observe(b,root,state,rows,thread,items):
    refs={}
    for group,record in items.items():
        for ref in map(str.strip,group.split(",")):
            need(ref and ref not in refs,"请核对重复或空的核证编号")
            refs[ref]=record
    pending=packets(b,root,state,rows,tickets=refs)
    for group in items:
        if "," not in group:
            continue
        need(state.get("workflow_release")=="3.3.1","仅新版支持合并观察")
        markers=set()
        for ref in map(str.strip,group.split(",")):
            packet=pending.get(ref)
            need(packet and not packet.get("observation_only"),"合并观察仅适用于当前未披露的判档依据")
            markers.add(digest(sorted([(r["ref"],r.get("intervals"),r.get("times"))
                                       for r in packet["files"]])))
        need(len(markers)==1,"原件或区间不同，依次核对适用范围")
    items=refs
    questions=material_source.prior_questions(root,state)
    prior=tuple(rows.values())  # No response has been visible inside this submission.
    result={}
    noted=[]
    for ref,record in items.items():
        need(ref in pending and ref not in rows,"须使用尚未披露主张的当版原件")
        p=pending[ref]
        seen=record.get("seen")
        need(isinstance(seen,list) and seen and m.text(record.get("boundary"))
             and type(record.get("known")) is bool,"先给原件所见、覆盖边界及是否已知主张")
        need({s["ref"] for s in seen}=={f["ref"] for f in p["files"]} and len(seen)==len(p["files"]),
             "逐份核对当版本题原件，同一内容只需看一次")
        for s in seen:
            need(m.text(s.get("at")) and m.text(s.get("observed")) and
                 s["observed"].strip() not in {"同意","赞同","一致","与主评一致","判断相同"} and
                 s["observed"]!=record["boundary"],"需要可定位的所见和适用边界")
        if p.get("observation_only"):
            entry=b.data["verification"]["look_due"][ref]
            rows[ref]=dict(version=entry["version"],observation_only=True,task=p["task"],
                           seen=seen,boundary=record["boundary"],known=record["known"],
                           thread=thread,at=m.now(),exposed=False)
            noted.append(ref)
            continue
        claim=b.data["verification"]["claims"][p["task"]]
        disclosed=exposure(b.tasks[p["task"]],claim["statement"])
        reasons=[]
        if record["known"]:
            reasons.append("self")
        if already_known(prior,p["task"],disclosed):
            reasons.append("prior_claim")
        if disclosed["item"] in questions:
            reasons.append("question")
        if p.get("informed"):
            reasons.append("unfiltered_file")
        notes=material_source.organize(b,p["task"])[1] if p.get("deferred") else []
        compare=comparison(root,notes)
        if any(n["sha"] in x.get("disclosed_files",[]) for x in prior for n in notes):
            reasons.append("prior_file")
        known=bool(reasons)
        rows[ref]=dict(version=claim["id"],basis_id=claim["basis"],task=p["task"],seen=seen,boundary=record["boundary"],
                       known=known,known_reasons=reasons,thread=thread,at=m.now(),exposed=True,disclosed=disclosed,
                       disclosed_files=[x["ref"] for x in compare],
                       independent_indexes=[x["ref"] for x in p["files"] if x["form"]=="inventory"])
        result[ref]=dict(task=p["task"],claim=claim["record"],statement=claim["statement"],known=known,
                         known_reasons=reasons,compare_files=compare)
    return dict(compare=result,**({"observation_only":noted} if noted else {}))


def conclude(b,rows,thread,items):
    v=b.data["verification"]
    for ref,record in items.items():
        prior=rows.get(ref)
        need(ref in v["audit_due"] and prior and prior["thread"]==thread and "decision" not in prior,
             "原助手须先按本版原件登记所见，同争议无新增材料不重复对照")
        decision=record.get("decision")
        need((decision in ("fits","mismatch","uncertain") or
              decision=="interpretation" and v["claims"][v["audit_due"][ref]].get("decisive")
              and not b.tasks[v["audit_due"][ref]]["gate"]) and m.text(record.get("basis"))
             and record["basis"].strip() not in {"同意","赞同","一致","与主评一致","判断相同"},
             "对照原句与独立所见，写明适用依据")
        prior.update(decision=decision,basis=record["basis"],reviewed=m.now())
        if decision!="fits":
            need(m.text(record.get("gap")) and m.text(record.get("next")),"说明错配及可行核对方式")
            prior.update(gap=record["gap"],next=record["next"])
    return dict(reviewed=list(items))


def command(root,state,specs,action,thread,payload):
    from review_flow_support import Queue
    from review_flow_io import load
    from review_verification import enabled
    need(enabled(state),"本轮未启用条件复核")
    Queue(root,state,specs).thread(thread)
    ws.active(root,state)
    if action=="inspect":
        b=load(root,state)
        v=b.data["verification"]
        ids=set(payload.get("ids") or ())
        need(ids<=set(b.tasks)|set(specs),"按当前题号或条件号选择原件")
        chosen={key for key,t in b.tasks.items() if not ids or key in ids or ids.intersection(t["ids"])}
        tickets={ref for ref,key in v["audit_due"].items() if key in chosen}
        tickets.update(ref for ref,e in v.get("look_due",{}).items() if e["task"] in chosen)
        needs={key:dict(quote=b.tasks[key]["quote"]) for key in v["open"] if key in chosen}
        return dict(packets=packets(b,root,state,ws.read(root,state,"audits"),tickets=tickets),needs=needs,
                    sweep=None if ids else sweep_context(b),unreviewed=b.data["readings"].get("unreviewed",[]))
    with ws.edit(root,state,"audits",live=True) as rows:
        b=load(root,m.snapshot(root)[0])
        v=b.data["verification"]
        if action=="sweep":
            version=payload.get("version")
            gaps=payload.get("gaps")
            need(v.get("sweep") and v["sweep"]["version"]==version and "sweep-"+version not in rows
                 and m.text(payload.get("scope")) and isinstance(gaps,dict) and gaps.keys()<=b.tasks.keys()
                 and all(m.text(gap) for gap in gaps.values()),"须按同版条件查漏，给出范围及尚未解决的具体问题")
            rows["sweep-"+version]=dict(thread=thread,scope=payload["scope"],at=m.now(),gaps=gaps)
            return dict(checked=True,gaps=gaps)
        items=payload.get("items")
        need(isinstance(items,dict) and items,"按 inspect 中的当版编号提交")
        if action=="observe":
            return observe(b,root,state,rows,thread,items)
        return conclude(b,rows,thread,items)

def sweep_context(b):
    v=b.data["verification"]
    if not v.get("sweep"):
        return None
    summary={k:dict(quote=t["quote"],tier=t["level"],required=t.get("required",[]),
                    outcome=v["claims"][k]["record"]["outcome"] if t.get("accepted") else "alternative")
             for k,t in b.tasks.items()}
    return dict(v["sweep"],conditions=summary,original=v["source"]["items"],declined=v.get("declined",{}),
                operations={k:{x:op.get(x) for x in ("ids","task","target","status","issued","ended","effect")}
                            for k,op in b.data["ops"].items()})


def frames(root,state,specs,thread,ref,seconds):
    """Decode in A. A user-supplied file path must never select the input."""
    current=command(root,state,specs,"inspect",thread,{})
    candidate=next((f for p in current["packets"].values() for f in p["files"]
                    if f["ref"]==ref and f["form"]=="video"),None)
    need(candidate,"仅限 inspect 当前原片的 ref")
    source=Path(candidate["path"])
    return decode(source,ref,seconds,source.parent)


def decode(source,ref,seconds,folder):
    from review_frames import tool
    import math
    import subprocess as sp
    import json
    import re
    need(source.resolve()==source and m.sha(source)==ref,"原片身份不符")
    need(not seconds or (len(seconds)<=24 and all(math.isfinite(v) and 0<=v<86400 for v in seconds)),
         "一次核不超过 24 个有效时点")
    args=["s"+str(x) for x in seconds] if seconds else ["f"+str(x) for x in (.02,.2,.4,.6,.8,.98)]
    need(folder.resolve()==folder,"预览目录有变化")
    out=Path(tempfile.mkdtemp(prefix="frames-",dir=folder))
    try:
        reply=sp.run([tool(),source,out,*args],capture_output=True,timeout=45)
    except sp.SubprocessError as exc:
        raise ValueError("解码异常，保留待核") from exc
    need(reply.returncode==0 and len(reply.stdout)<32768 and m.sha(source)==ref,"未能核对原片")
    info=json.loads(reply.stdout)
    for sample in info["frames"]:
        name=sample.pop("name")
        need(re.fullmatch(r"frame-[0-9]+\.jpg",name) and (out/name).resolve()==out/name and
             (out/name).is_file(),"关键帧不可用")
        sample["path"]=str(out/name)
    times=sorted({row["at_s"] for row in info["frames"]})
    sparse=bool(info["missed"]) or len(times)<len({row["requested_s"] for row in info["frames"]}) or any(
        abs(row["requested_s"]-row["at_s"])>.5 for row in info["frames"])
    hint="以 at_s 实际时点为准，重复帧不能证明过程。"
    if sparse and seconds:
        hint+="不加 --at 可抽取全片概览。"
    return dict(info,ref=ref,unique_at_s=times,sparse=sparse,limit=hint+"连续性需结合原片。")
