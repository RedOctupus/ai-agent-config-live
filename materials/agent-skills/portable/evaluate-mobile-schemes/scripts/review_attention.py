"""Small attention cards on existing review commands, with optional drill-down."""
from pathlib import Path

import mobile_review as m
import review_flow_io as io
import review_requirements as req
from review_flow import material_id
from review_flow_evidence import Proofs
from review_objections import digest

READ=("next","detail","recover","source","history","export","diff")
ACTIONS=(*READ,"path","propose","compare","reuse","plan","scene","watch","wait","wake","defer",
         "restore","block","attempt","request","fact","cite","challenge","invalidate","sample","resolve",
         "ack","delivery","tech","preserve","route","not-applicable","verify","handle","supplement","carry")
need=m.need


def args(parser):
    parser.add_argument("action",choices=ACTIONS,nargs="?",default="next")
    parser.add_argument("--input",type=Path,help="可选 JSON 对象或 -，平常的动作无需额外登记")
    parser.add_argument("--id",help="需要原句或补充语义的任务")


def sync(root,state,specs):
    """Project accepted human judgments, never provisional grades or media presence alone."""
    with io.edit(root,state) as b:
        d=b.data
        if len(state.get("continuations",[]))>d.get("continuations",0):
            if d.get("seal"):
                d.setdefault("prior_seals",[]).append(d["seal"])
            d.update(start=state["start"],deadline=state["deadline"],seal=None,
                     continuations=len(state["continuations"]))
            b.invalidate("resume")
        if d.get("seal"):
            return
        for rid,row in state.get("items",{}).items():
            if rid not in specs or d["grades"].get(rid,{}).get("revision")==digest(row):
                continue
            trial=row.get("tier3") or {}
            verdict=row.get("assessment") or trial.get("outcome")
            tested=verdict in ("通过","反例","前提失败")
            if row.get("tier") is not None:
                b.grade(rid,row["tier"],tested)
                d["grades"][rid]["revision"]=digest(row)
            else:
                d["grades"].pop(rid,None)
            if "verification" in d:
                continue
            # Only the coarse tasks from the frozen original can use the accepted put as an answer.
            # Explicitly split conditions must be answered separately.
            for key in (rid,rid+".3"):
                t=b.tasks.get(key)
                if (not t or t.get("condition") and not t.get("whole_anchor") or
                        t.get("proofs") or t.get("wait")):
                    continue
                if t["level"]==3:
                    if verdict=="受阻":
                        files={c["file"]:row["hashes"][c["file"]] for c in trial["checks"]}
                        t.update(status="blocked",via="put",window=False,onsite=False,locks=[],
                                 blocker=b.blocker(key,trial["reason"],files,resume=trial["next"]))
                        t.pop("answer",None)
                        d["deferred"].pop(key,None)
                        continue
                    answered=tested
                else:
                    answered=(row.get("tier") is not None and m.text(row.get("observed")) and
                              bool(row.get("hashes")) and not row.get("inferred"))
                if answered:
                    t.pop("blocker",None)
                    t.update(status="done",answer=verdict if t["level"]==3 else row["observed"],
                             via="put",locks=[],window=False,onsite=False)
                    d["deferred"].pop(key,None)
                elif t.get("via")=="put":
                    t.update(status="gap")
                    t.pop("blocker",None)
                    t.pop("answer",None)
                    t.pop("via")
        if state.get("closed") or state.get("halt"):
            if "verification" in d:
                d["verification"]["sealed"]=state.get("verification",{})
            d["seal"]=dict(deadline=state["deadline"],at=state.get("closed_at",state["updated"]),
                            pending=d["pending"],open=unfinished(b),
                            events=list(d["events"]),report=m.sha(root/"review/review.md"))


def unfinished(b):
    if "verification" in b.data:
        return dict(b.data["verification"]["open"])
    return {k:v["status"] for k,v in b.tasks.items() if not b.answered(k)}


def same_material(root,state,record):
    try:
        return material_id(m.evidence(root,f,state) for f in record["evidence"])==record.get("material")
    except (ValueError,OSError):
        return False


def check_finish(root,state):
    b=io.load(root,state)
    if b.data["mode"]=="observe":
        return {}
    from review_verification import enabled
    if enabled(state):
        from review_verification import blockers
        return blockers(b,root,state)
    out={k:"尚有可执行验证，按现场继续或记录客观缺口" for k,s in unfinished(b).items()
         if s!="blocked" and k not in b.data["deferred"] and not b.tasks[k].get("suspended")}
    p=Proofs(b,root,state)
    for key,t in b.tasks.items():
        if review:=b.block_review(key):
            out[key]=review
        elif t["status"]=="blocked" and t["blocker"].get("premise") and not same_material(root,state,t["blocker"]):
            out[key]="受阻原件已变，请 flow restore 后重核"
        if t.get("wait"):
            out[key]="等待对象尚未核实，请先核对结果"
        refs=t.get("proofs",[]) if t["status"]=="done" else []
        skip=t.get("not_applicable",{})
        if skip.get("epoch")==b.epoch:
            refs=refs+skip["refs"]
        if any(not p.backed(ref) for ref in refs):
            out[key]="引用的原件或前提已变，请先核对受影响的结论"
    if b.data["pending"]:
        out["operation"]="已发效果未明，先核对本次状态"
    return out


def short(s,n=118):
    return s if len(s)<=n else s[:n-1]+"…"


def method_note(result,rid):
    """Use the addressed question even if the scheduler is proposing another one."""
    for item in result.get("support",{}).get("notes",[]):
        if (item["id"]==rid and item["level"]=="yellow" and item["status"]=="未核结"
                and item["file"].startswith("samples/")):
            return f'{rid} 助手试路，本机复核。{short(item["gap"],32)}。{item["next"]}'


def card(root,state,specs,*,scene="continue",result=None,b=None):
    b=b or io.load(root,state)
    d=b.data
    gates=m.unmet_gates(state,specs)
    choice=b.next(gates=gates)
    key=choice["task"]
    notes=[]
    pending=d["pending"]
    op=d["ops"].get(d.get("last_op"),{})
    stopped=state.get("closed") or state.get("halt") or m.now()>=state["deadline"]
    paused=stopped or m.user_controls(root) or m.manual_stop_pending(root) or state.get("gate_pending")
    if paused:
        choice=dict(task=None,goal="交当版，未完项保留" if stopped else "停止全部设备操作，等交还或核实门槛",
                    reason="已停手",next_step="仅查本地记录")
    elif pending:
        choice.update(task=d["ops"][pending]["task"],goal="先读回上次操作，确认是否已生效",
                      next_step="核实对象和新原件，用 flow resolve 消除未决状态")
        if d["ops"][pending].get("method")=="launch":
            choice["next_step"]="仅用 launch adb --id "+choice["task"]+" --check 核前台。不得重新启动"
        notes.append("效果未确认，禁止重复发令")
    elif not state.get("identity"):
        choice.update(goal="核实交付和安装身份",next_step="完成本轮安装回读和 bind")
    if result and result.get("reason"):
        notes.append(result["reason"])
        scene="exception"
    if not paused and not pending:
        if result and result.get("block_review"):
            notes.append(result["block_review"])
        elif scene in ("grade","recover","close","status","next"):
            review=next((msg for k in b.tasks if (msg:=b.block_review(k))),None)
            if review:
                notes.append(review)
    for x in reversed(list(d["notices"].values())):
        if x["epoch"]!=b.epoch or x.get("resolved"):
            continue
        if not x.get("protect") and x["task"]==choice["task"]:
            notes.append(x["reason"])
    for k in b.protected():
        notes.append(b.protection(k))
    if key:
        task=b.tasks[key]
        if task.get("recheck"):
            notes.append("前提已变，重新核实对象与前台")
        if not d["readings"].get("reusable") and scene in ("first","recover"):
            notes.append("量表尚未完成独立复核，直接核原句")
    if op.get("task")!=choice["task"] and not pending:
        op={}
    short_result=op.get("reason") or op.get("status","尚未发令")
    if result:
        short_result=(result.get("reason") or result.get("blocked") or
                      ("已读回，业务效果待核" if result.get("sent") else "已读取，未发令")
                      if "sent" in result else result.get("status") or short_result)
        if scene=="exception" and op.get("method")=="external" and op.get("status")=="not_sent":
            short_result=op.get("reason") or short_result
    card=dict(**choice,scene=scene,result=short(str(short_result)),notices=[],epoch=b.epoch,
              unconfirmed=pending,mode=d["mode"],managed="仅受管入口",detail="flow detail")
    if not paused and not pending and key and state.get("workflow_release")=="3.3.1":
        from review_priorities import advice as path_advice
        try:
            card["path"]=path_advice(root,state,specs,b,key)
            if card["path"].get("advice"):
                notes.append(card["path"]["advice"])
        except (OSError,TypeError,ValueError,KeyError) as exc:
            card["path"]=dict(time=None,warning="计时未知，按原截止继续。"+str(exc))
    if state.get("workflow_release")=="3.3.1":
        from review_ownership import busy
        card["device_work"]=busy(root)
    card["goal"]=short(card["goal"])
    if "next_step" in card:
        card["next_step"]=short(card["next_step"])
    if op.get("would_block"):
        card["would_block"]=op["would_block"]
    if op:
        card["operation"]=d["last_op"]
    if scene in ("first","switch","grade","recover") and key:
        card["quote"]=short(b.tasks[key].get("quote") or b.tasks[key]["goal"])
    if scene in ("first","recover","close","status"):
        levels={level:sum(f["level"]==level for f in d["facts"].values())
                for level in ("observed","hypothesis","verified")}
        verified=sum(f["epoch"]==b.epoch and f["level"]=="verified" and f["delivery"]=="observed"
                     and not f.get("conflict") for f in d["facts"].values())
        card.update(open=unfinished(b),deadline=state["deadline"],last_tree=d["scene"].get("tree"),
                    covered=verified,fact_levels=levels,recheck=[k for k,t in b.tasks.items() if t.get("recheck")])
    try:
        from review_flow_support import Queue
        queue=Queue(root,state,specs)
        rid=b.tasks[key]["ids"][0] if key else None
        if scene=="switch" and result:
            rid=result.get("next_step",{}).get("id") or result.get("task_time",{}).get("active") or rid
            key=rid
        # A late tip may be the way out when every remaining question is blocked.
        if not paused and not pending and scene in ("switch","recover","next") and result is not None and rid:
            if "support" not in result and scene!="switch":
                from review_notices import deliver
                deliver(root,state,result,[rid])
            note=method_note(result,rid)
            if note:
                notes.append(note)
        advice=queue.advice(key,b,rid=rid)
        if advice and not paused:
            at=1 if pending else 0
            notes[at:at]=[f'{x["task"]} {short(x["note"],76)}。失效条件为{short(x["expires"],28)}'
                          for x in advice[:3]]
            card["advice"]=[x["ref"] for x in advice[:3]]
        if scene in ("first","recover","close","status"):
            card["support"]=queue.summary(b)
    except (KeyError,ValueError,TypeError,OSError,AttributeError) as exc:
        notes.append("助手状态未知，沿用原委托，勿重发。"+str(exc))
    if "verification" in d:
        from review_verification import summary
        current=summary(b)
        if state.get("workflow_release")=="3.3.1":
            from review_progress import compact
            card["verification"]=dict(progress=compact(current))
            action=next(((ref,r) for ref,r in (current.get("support") or {}).items()
                         if not r["verified"] and r["owner"]!="技术支持"),None)
            if action:
                card["technical"]=dict(ref=action[0],**action[1])
        if scene in ("first","recover","close","status","grade"):
            card["verification"]=current
        elif current["open"]:
            card["remaining"]=len(current["open"])
        if not paused:
            from review_explore import relevant
            rid=((result or {}).get("task_time",{}).get("active") or
                 ((result or {}).get("id") if "attempts" in (result or {}) else None) or
                 (key or "").split(".")[0])
            methods=relevant(b,rid)
            if methods:
                card["methods"]={ref:{k:short(row[k],74) for k in ("task","premise","steps","success","expires")}
                                 for ref,row in list(methods.items())[:2]}
                first=next(iter(card["methods"].values()))
                notes.insert(1 if pending else 0,first["task"]+" 专机实测 "+first["steps"]+"，本机核 "+first["success"])
        if not paused and scene in ("switch","recover","continue") and d.get("scripts"):
            from review_batch import script_summary
            scripts=script_summary(b,root)
            if rid in scripts["suggested"]:
                notes.append("本机已有同一变化及保护项，可合并剩余轮次为受管批量")
            if rid in scripts["script"]:
                card["script"]=scripts["script"][rid]
        if current["disputes"]:
            notes.append("核对拆分分歧 "+", ".join(current["disputes"][:3]))
        if not paused and current["open"] and (not choice.get("task") or scene=="close"):
            notes.insert(0,next(iter(current["open"].values())))
    if not paused and not pending:
        from counter_review import pending as counter_pending
        ids=counter_pending(state)
        focused=key.split(".")[0] if key else None
        if ids and (focused in ids or scene in ("grade","status","recover","next","close")):
            card["counter_pending"]=ids
            rid=focused if focused in ids else ids[0]
            notes.append(("反例候选，按事实交 put 并等原助手核原件。" if state.get("workflow_release")=="3.3.1" else
                          "反例候选，按条件 flow verify 并等原助手核原件。" if "verification" in d else
                          "反例待复判，flow detail --id "+rid+" 看原文和原件。缺证先补测，核实后单独 put recheck。"))
    card["notices"]=list(dict.fromkeys(short(n) for n in notes if n))[:3]
    return card


def attach(root,state,specs,out,scene="continue"):
    if not state.get("flow"):
        return
    try:
        out["attention"]=card(root,state,specs,scene=scene,result=out)
        if "verification" in out["attention"]:
            out["verification"]=out["attention"]["verification"]
        if scene not in ("status","close","recover"):
            from review_incidents import attach as exception_notice
            exception_notice(root,state,out)
    except (KeyError,ValueError,TypeError,OSError,AttributeError) as exc:
        out["flow_warning"]="本轮状态异常，禁止继续发令，保留原稿。"+str(exc)
        if state.get("workflow_release")=="3.3.1":
            from review_progress import compact
            out["verification"]=dict(progress=compact(None),support=None)


def focus_detail(out,b,key):
    """One item includes both levels. Keep the global next action and deadlines visible."""
    rid=b.tasks[key]["ids"][0]
    def related(k):
        return k==key or k.startswith(key+".")
    def select(rows):
        return {k:row for k,row in rows.items() if related(k)}
    v=out["verification"]
    focused={"progress":v.get("progress"),"items":{rid:v.get("items",{}).get(rid)}}
    for name in ("open","audited","exceptions","prerequisites"):
        focused[name]=select(v.get(name,{}))
    for name in ("verified","audit_due","disputes","unreviewed"):
        focused[name]=[k for k in v.get(name,[]) if related(k)]
    focused["methods"]={k:r for k,r in v.get("methods",{}).items() if related(r["task"])}
    focused["supplements"]={k:r for k,r in v.get("supplements",{}).items() if r["item"]["id"]==rid}
    items={k:t for k,t in b.tasks.items() if related(k)}
    readings=out["readings"]
    info={k:{rid:readings[k][rid]} for k in ("disputes","decisions") if rid in readings.get(k,{})}
    if rid in readings.get("disputes",{}):
        for side in ("first","second"):
            info[side]=(readings.get(side) or {}).get("items",{}).get(rid)
    detail={n:out[n] for n in ("attention","pending","support_details","support_warning",
             "repeat_warning","active_failures") if n in out}
    detail.update(verification=focused,tasks=items,readings=info,full="flow detail")
    for n in ("claims","gaps","deferred","paths","proofs","script","batch","grades"):
        if isinstance(out.get(n),dict):
            detail[n]=select(out[n])
    for n in ("facts","notices","events","failures"):
        if isinstance(out.get(n),dict):
            detail[n]={k:r for k,r in out[n].items() if isinstance(r,dict) and related(r.get("task") or "")}
    return detail


def invoke(root,state,specs,a,payload):
    need(state.get("flow"),"旧单未启用状态机，保留原委托")
    need(isinstance(payload,dict),"需一个 JSON 对象")
    act=a.action
    if a.id:
        payload["task"]=a.id
    key=payload.get("task")
    out={}
    if act in READ:
        b=io.load(root,state)
        p=Proofs(b,root,state)
        if act=="source":
            # No first reading in the blind review packet.
            return {"source":req.freeze(specs,state["rubric_sha"])}
        if act in ("export","diff"):
            source=req.freeze(specs,state["rubric_sha"])
            return (req.export(source,b.data["readings"]) if act=="export" else req.difference(source,payload))
        if act=="history":
            return dict(history=b.data["history"],ops=b.data["ops"])
        if act=="detail":
            from counter_review import pending,detail
            rid=key.split(".")[0] if key else None
            if "verification" in b.data:
                from review_verification import summary
                out["verification"]=summary(b)
                out["claims"]=b.data["verification"]["claims"]
                out["paths"]=b.data.get("paths",{})
            elif rid in pending(state):
                out["counter_review"]=detail(state,specs,rid)
            out.update(tasks=({key:b.tasks[key]} if key else b.tasks),
                       **{name:b.data[name] for name in ("facts","deferred","applications","grades",
                                  "notices","readings","events","watch","failures","scene","seal")})
        if act in ("detail","recover"):
            if b.data.get("technical"):
                out["technical"]=b.data["technical"]
            from review_checkpoints import recent
            from review_flow_support import Queue
            try:
                out["support_details"]=Queue(root,state,specs).details(b,key,active=act=="recover")
            except (KeyError,ValueError,TypeError,OSError,AttributeError) as exc:
                out["support_warning"]="保留断点，助手状态另核。"+str(exc)
            out["active_failures"]={k:f for k,f in b.data["failures"].items() if
                                    f.get("epoch")==b.epoch and (not key or f["task"]==key)}
            checkpoints=recent(root,state)
            if "verification" in b.data:
                from review_batch import script_summary
                out["script"]=script_summary(b,root)["script"]
            out["batch"]={k:{n:v for n,v in batch.items() if n in
                           ("node","confirmed","unconfirmed","not_attempted","status","reason","next")}
                           for k,batch in checkpoints.get("repeat_progress",{}).items()}
            if "repeat_warning" in checkpoints:
                out["repeat_warning"]=checkpoints["repeat_warning"]
            gaps={}
            for k,t in b.tasks.items():
                gap={n:t[n] for n in ("blocker","wait","suspended","recheck") if t.get(n)}
                if k in b.data["deferred"]:
                    gap["deferred"]=b.data["deferred"][k]
                if gap:
                    gaps[k]=gap
            out["gaps"]=gaps
            out["proofs"]={k:t["proofs"] for k,t in b.tasks.items() if t.get("proofs")}
            out.update(restore=p.restore(),pending=b.data["ops"].get(b.data["pending"]),
                       facts_to_recheck=[k for k,f in p.facts.items() if f["level"]=="verified" and not p.current(k)])
    elif act=="tech":
        import review_technical
        review_technical.record(root,state,**payload)
        b=io.load(root,state)
        out["technical"]=b.data["technical"]
    elif act=="route":
        from review_flow_support import Queue,route
        ref=payload["ref"]
        row=Queue(root,state,specs).row(ref)
        if row.get("delivery") or "retry" in payload:
            need(row.get("delivery") in ("failed","unknown") and m.text(payload.get("retry")),
                 "投递未明先核原平台，确认原请求未送达才可附依据接续")
        out.update(route(root,state,specs,ref,retry=payload.get("retry")))
        b=io.load(root,state)
    elif act in ("delivery","ack"):
        from review_flow_support import Queue
        q=Queue(root,state,specs)
        getattr(q,act)(**payload)
        b=io.load(root,state)
    elif act=="resolve":
        op=io.Operation(root,state,specs)
        ref=payload.pop("op")
        op.resolve(ref,**payload)
        b=io.load(root,state)
    else:
        io.active(root,state,allow_unbound=True)
        with io.edit(root,state) as b:
            io.authorized(root,state,allow_unbound=True)
            d=b.data
            p=Proofs(b,root,state)
            if act in ("handle","supplement"):
                from review_verification import supplement
                from review_explore import handle
                need("verification" in d,"沿用本轮旧版核验")
                out.update((supplement if act=="supplement" else handle)(b,root,state,payload))
            elif act=="verify":
                from review_verification import submit
                need("verification" in d,"沿用本轮旧版核验")
                out["checked"]=submit(b,root,state,payload["items"])
            elif act in ("propose","compare","reuse","carry") and "verification" in d:
                from review_verification import reading,refresh
                out.update(reading(b,root,state,act,payload))
                refresh(b,root,state)
            elif act in ("propose","compare","reuse"):
                source=req.freeze(specs,state["rubric_sha"])
                if act=="reuse":
                    result=(req.reuse(source,payload["record"]) if set(payload)=={"record"}
                            else req.unpack(source,payload))
                elif act=="propose":
                    result=req.compare(source,payload["reading"])
                else:
                    import review_workspace as book
                    aid=book.read(root,state,"readings").get("independent")
                    decisions=dict(d["readings"].get("decisions",{}))
                    decisions.update(payload.get("decisions",{}))
                    result=req.compare(source,d["readings"]["first"],aid,decisions)
                b.apply(result)
                out.update({k:result[k] for k in ("reusable","disputes","unreviewed")})
            elif act=="path":
                from review_priorities import plan
                out["path"]=plan(b,state,payload)
            elif act=="plan":
                b.plan(payload["tasks"])
            elif act=="watch":
                payload.pop("task")
                io.watch(b,key,**payload)
            elif act in ("scene","wait","wake","defer","attempt"):
                payload.pop("task")
                if act=="defer":
                    p.files(payload["evidence"],gate=b.tasks[key]["gate"])
                if act=="wake" and (payload.get("actual") or "evidence" in payload):
                    t=b.tasks[key]
                    hashes=p.files(payload.get("evidence"),gate=t["gate"])
                    need(all(f.startswith("evidence/") and
                             m.evidence_path(root,f,state)[1].st_mtime>=(t.get("wait_started") or state["start"])
                             for f in hashes),"需要等待开始后的新原件")
                    payload["evidence"]=hashes
                outcome=getattr(b,act)(key,**payload)
                if outcome:
                    out["attempt"]=outcome
            elif act=="restore":
                need(m.text(payload.get("changed")),"请给出恢复依据")
                p.files(payload["evidence"],gate=b.tasks[key]["gate"])
                failures=d["failures"]
                matches=[k for k,f in failures.items() if f["task"]==key and f.get("epoch")==b.epoch
                         and f["target"]==payload.get("target",f["target"])
                         and f["premise"]==payload.get("premise",f["premise"])]
                need(len(matches)<=1,"有多项尝试记录，请按 target 和 premise 说明恢复哪一项")
                if matches:
                    b.history("prior_failure",record=failures.pop(matches[0]))
                d["deferred"].pop(key,None)
                if not any(f["task"]==key and f.get("epoch")==b.epoch and f.get("suspended") for f in failures.values()):
                    b.tasks[key].pop("suspended",None)
                if b.tasks[key]["status"]=="blocked":
                    b.move(key,"preparing",changed=payload["changed"])
                b.history("restored",**payload)
            elif act=="block":
                t=b.tasks[key]
                if t["status"]=="blocked":
                    need(set(payload)=={"task","premise"} and m.text(payload["premise"]),
                         "仅补本题 premise。条件已变用 flow restore")
                    prior=t["blocker"]
                    need(same_material(root,state,prior),"受阻原件已变，请 flow restore 后重核")
                    prior.update(premise=payload["premise"],epoch=b.epoch)
                    b.history("block_review",task=key,premise=payload["premise"])
                else:
                    files=p.files(payload["evidence"],gate=t["gate"])
                    if t["status"]=="pending":
                        b.move(key,"preparing")
                    b.move(key,"blocked",**b.blocker(key,payload["reason"],files,premise=payload.get("premise")))
                if review:=b.block_review(key):
                    out["block_review"]=review
            elif act=="invalidate":
                need(not b.data["pending"],"有未决操作，先核实旧现场，禁止用重置消除未决")
                b.invalidate(payload["reason"])
            elif act=="request":
                from review_technical import DUAL_QWEN
                kind="exploration" if state.get("workflow_release") in DUAL_QWEN else "technical"
                out["event"]=b.event(key,kind,payload["problem"],source="lead",
                          context=payload.get("context"),urgency=payload.get("urgency","important"),
                          obstacle=payload.get("obstacle"))
            elif act=="fact":
                out["ref"]=p.add(**payload)
            elif act=="preserve":
                p.preserve(**payload)
            elif act=="not-applicable":
                p.not_applicable(**payload)
            elif act=="cite":
                out["citation"]=p.cite(**payload)
            elif act=="challenge":
                out["affected"]=p.challenge(**payload)
            elif act=="sample":
                out["sample"]=p.sample(**payload)
            else:
                raise ValueError("未知操作")
    if act=="request":
        from review_flow_support import route
        out.update(route(root,state,specs,out["event"]))
    if act in ("attempt","challenge"):
        from review_flow_support import offer
        offer(root,state,specs,out)
    out["attention"]=card(root,state,specs,scene=act if act in ("recover","next") else "continue",result=out,b=b)
    if act=="detail" and key and state.get("workflow_release")=="3.3.1" and "verification" in out:
        import os
        if os.environ.get("MOBILE_REVIEW_FULL")!="1":
            return focus_detail(out,b,key)
    if act=="tech":
        from review_incidents import attach as exception_notice
        exception_notice(root,state,out)
    if act=="recover":
        out["attention"]["covered"]=out["attention"]["fact_levels"]["verified"]-len(out["facts_to_recheck"])
    return out

def present(root,state,specs,result,cmd,*,brief=False):
    """Store the full result locally before reducing it. Never lose a tool result on a hint error."""
    if not state.get("flow"):
        return result
    if "attention" not in result:
        attach(root,state,specs,result)
    if "verification" in result.get("attention",{}):
        result.setdefault("verification",result["attention"]["verification"])
    if cmd in ("act","segment","repeat","run","shot","record","task","put"):
        from review_flow_support import offer
        offer(root,state,specs,result)
    if state.get("closed") or state.get("halt") or cmd in ("status","verify","finish","stop","flow"):
        return result
    if cmd=="task" and not brief:
        return result
    import os
    import secrets
    if os.environ.get("MOBILE_REVIEW_FULL")=="1":
        return result
    folder=root/"review/receipts"
    try:
        need(folder.resolve()==folder,"详情目录异常")
        folder.mkdir(mode=0o700,exist_ok=True)
        path=folder/(cmd+"-"+secrets.token_hex(10)+".json")
        m.write(path,result)
        out={k:result[k] for k in ("manager_notice","technical","reported","help_status","errors") if k in result}
        out.update(details=str(path.relative_to(root)),attention=result.get("attention"))
        if state.get("workflow_release")=="3.3.1" and "verification" in result:
            from review_progress import compact
            out["verification"]=dict(progress=compact(result["verification"]))
            # Full ledgers are kept in details, even on a large multi-question assignment.
            if out.get("attention") and "verification" in out["attention"]:
                out["attention"]=dict(out["attention"],verification=out["verification"])
                if len(out["attention"].get("open",{}))>8:
                    out["attention"]["remaining"]=len(out["attention"].pop("open"))
        for k in ("manager_notice","corrections","draft_warning","flow_warning","timer","timer_warning","reports","support","support_warning","warning","notice_warning","root","report","view",
                  "view_warning","deadline","tier3_policy","errors","blocked","closed","halt","expired",
                  "reason","user_control","id","ids","issues","interrupted","part","sent","remaining",
                  "device","tree","log","media","observation","capture","capture_relative","video","image","ready",
                  "status","skipped","reported","event","technical","help_status","t3_thread_send","deferred","drafts",
                  "repeat_progress","repeat_hint","repeat_warning","manual_tools","suggested_checks",
                  "command","template","path","sources","candidates","script_candidate",
                  "first_check","inputs","checks","batch_template","needs_clip","uncertain","tool_warning"):
            if k in result:
                out[k]=result[k]
        if result.get("last"):
            out["last"]={k:v for k,v in result["last"].items() if k in
                ("op","outcome","reason","before","after","image","observed","values","unexpected_change","operation")}
        if "targets" in result:
            out["targets"]=result["targets"][:16]
            out["more_targets"]=max(0,len(result["targets"])-16)
        if "task_time" in result and cmd=="task":
            clock=result["task_time"]
            out["task_time"]={k:clock[k] for k in ("active","current","remaining_s","warning") if k in clock}
        if "next_step" in result:
            step=result["next_step"]
            out["next_step"]={k:step[k] for k in ("repeat","pending_here","rounds","estimate_s","used_s","advice",
                                                     "remaining_s","command","batch_template") if k in step}
        return out
    except (ValueError,KeyError,OSError,TypeError,AttributeError) as exc:
        result["receipt_warning"]="详情未另存，保留当前输出。"+str(exc)
        return result
