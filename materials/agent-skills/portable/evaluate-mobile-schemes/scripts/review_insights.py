"""Compact, non-authoritative receipts on normal operations. Never infer a score or remaining effort."""
import mobile_review as m
import review_guidance as guidance
import review_visual as visual
import tier3_review as t3

EFFECTIVE = ("通过","反例","前提失败")
OTHER = ("推断","受阻","进行中","未记录","未判","高档未知")


def production(state,specs,unavailable=()):
    business = [k for k,s in specs.items() if not m.hard(s)]
    eligible = [k for k in business if k in state.get("tier3_plan",{})]
    rows = state["items"]
    done = {rid:outcome for outcome,keys in t3.summary(state)["results"].items() for rid in keys}
    groups = {key:[] for key in (*EFFECTIVE,*OTHER,"待核")}
    for rid in eligible:
        if rid in unavailable:
            status = "待核"
        elif rid in done:
            status = done[rid]
        elif rows.get(rid,{}).get("tier3",{}).get("outcome")=="进行中":
            status = "进行中"
        else:
            status = "未记录"
        groups[status].append(rid)
    return dict(business=len(business),
                judged=sum(rows.get(k,{}).get("tier") is not None and k not in unavailable for k in business),
                eligible=len(eligible),measured=sum(len(groups[k]) for k in EFFECTIVE),by_outcome=groups)


def record(state,specs,payload,errors,deferred,*,via="put"):
    if state.get("workflow")!="2.11":
        return
    try:
        data=production(state,specs)
    except guidance.INVALID:
        return
    stats = state.setdefault("productivity",[])
    stats.append(dict(at=m.now(),judged=data["judged"],measured=data["measured"],
                      via=via,attempted=list(dict.fromkeys([*payload,*deferred,*errors])),
                      errors=list(errors),deferred=deferred))


def statistics(state,specs,unavailable=()):
    counts=production(state,specs,unavailable)
    groups=counts.pop("by_outcome")
    counts["results"]={k:len(v) for k,v in groups.items() if v}
    end = min(m.now(),state["deadline"])
    if state.get("closed") or state.get("halt"):
        end = min(end,state["updated"])
    counts["remaining_s"] = int(m.clock(state)[1]) if not (state.get("closed") or state.get("halt")) else 0
    stats=state.get("productivity",[])
    if stats:
        previous=next((row for row in reversed(stats) if row["at"]<=end-1800),state.get("initial_counts",{}))
        counts["last_30m_net"]={k:counts[k]-previous.get(k,0) for k in ("judged","measured")}
        counts["put_errors"]=sum(len(row["errors"]) for row in stats)
        counts["deferred"]=sum(len(row["deferred"]) for row in stats)
    return counts


def focus(state,specs,ids):
    ids=list(dict.fromkeys(ids or []))
    if not ids:
        return {}
    view=guidance.view(state,specs,ids,detail=True)
    done={k for k,row in state["items"].items() if row.get("tier") is not None
          and (k not in state.get("tier3_plan",{}) or row.get("tier3",{}).get("outcome") in (*EFFECTIVE,"推断","受阻"))}
    paths=[]
    for group in view["groups"]:
        available=[k for k in group["ids"] if k not in done and k not in ids]
        if available:
            paths.append(dict(group,ids=available,with_ids=[k for k in ids if k in group["ids"]]))
    items={}
    for rid,x in view["items"].items():
        note=x.get("notes",{})
        result=dict(base=x["anchor2"],extra=x["anchor"])
        row=state.get("items",{}).get(rid,{})
        if row:
            result["existing"]=dict(tier=row.get("tier"),outcome=row.get("assessment") or row.get("tier3",{}).get("outcome"),
                                    files=len(row.get("evidence",{})),first=list(row.get("checked_media",[]))[:2])
        for key in ("method","targets","min_targets","rounds"):
            if x.get(key):
                result[key]=x[key]
        for key in ("risk","proof","protect","prepare","before_leave","sequence","continuous","each","same"):
            if note.get(key):
                result[key]=note[key]
        if not row.get("facts") and visual.required(specs[rid]):
            result["video"]=True
        if not row.get("facts") and visual.picture_requirements(specs[rid]):
            result["screenshot"]=True
        items[rid]=result
    out=dict(items=items,nearby=paths)
    if view.get("warning"):
        out["warning"]=view["warning"]
    out["proof_command"]="draft "+" ".join("--id "+k for k in ids)
    if paths:
        related=list(dict.fromkeys(k for group in paths for k in group["ids"]))
        detail=guidance.view(state,specs,related,detail=True)
        out["before_switch"]={k:(x.get("notes",{}).get("before_leave") or
                                  x.get("notes",{}).get("quote") or x["anchor"][:96])
                              for k,x in detail["items"].items()}
    return out


def receipt(root,state,specs,result,ids=(),*,action=False,node=False,close=False,submitted=None,suggestions=True,device=None):
    """Advisories are best effort. A failed hint after a tap must never trigger another tap."""
    if state.get("workflow")!="2.11":
        return result
    try:
        result["work"]=statistics(state,specs,result.get("unavailable",{}))
        if state.get("task_clock") and "task_time" not in result:
            from review_task_time import brief
            result["task_time"]=brief(root,state,specs,submitted or ids)
        from review_notices import deliver
        terminal=state.get("closed") or state.get("halt") or not result["work"]["remaining_s"]
        if not state.get("halt"):
            deliver(root,state,result,submitted or ids,node=node,closing=terminal or close)
        if terminal:
            return result
        if not m.user_controls(root):
            if ids:
                result["focus"]=focus(state,specs,ids)
                if suggestions and state.get("batch_checks"):
                    import review_template
                    result.update(review_template.hints(root,state,specs,ids))
                from review_offers import available as helpers
                tools,issues=helpers(root,state,specs,ids)
                if tools:
                    result["manual_tools"]=dict(items=tools[:3],more=len(tools[3:]),
                        hint="仅供审查。核对本包、源码、版本、权限和测试日志后才能手动选择。禁止自动运行。")
                if issues:
                    result["manual_tool_warning"]=issues[0]
            from review_routes import available,describe
            methods,warnings=available(root,state,specs,ids)
            if methods:
                result["adapters"]=[describe(x) for x in methods]
            if warnings:
                result["adapter_warning"]=warnings[:3]
        if action:
            from review_drafts import queue
            result.update(queue(root,state,specs))
        if state.get("batch_first"):
            from review_batch import front
            front(root,state,specs,result,ids,submitted=submitted,device=device)
    except guidance.INVALID as exc:
        result["notice_warning"]="提示暂缺，沿用冻结量表与原件，勿重发动作。"+str(exc)[:140]
    return result
