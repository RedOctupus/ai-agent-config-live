"""One board per run. A grade, a route decision and evidence coverage are independent."""
from copy import deepcopy
import re

import mobile_review as m
from review_flow import Board
from review_objections import digest
import review_requirements as req
import review_workspace as workspace

VERSION = "3.3.1"
EXCEPTIONS = {"limited", "blocked", "exempt"}
OUTCOMES = EXCEPTIONS | {"verified", "counter", "prerequisite"}
need = m.need


def enabled(state):
    return state.get("workflow_release") in ("3.2.0",VERSION) and state.get("flow") == "enforce"


def setup(b, state, specs):
    b.data["verification"] = dict(source=req.freeze(specs,state["rubric_sha"]), claims={},
                                  prior=[], decisions={}, corrections={}, attempts={}, media={}, routes={})
    if b.data["readings"].get("reusable"):
        b.data["verification"]["asset"]=b.data["readings"]["checksum"]


def normalized(text):
    return " ".join(text.split()) if isinstance(text,str) else text


def condition_id(b, key):
    task=b.tasks[key]
    return digest([b.data["scope"],task["ids"][0],task["level"],task.get("condition"),task["quote"]])


def sync_readings(b, root, state):
    v=b.data["verification"]
    asset=b.data.get("readings") if v.get("asset") else None
    first=asset["first"] if asset else v.get("first")
    if not first and not v.get("carry"):
        return
    second=asset["second"] if asset else workspace.read(root,state,"readings").get("independent")
    if v.get("carry"):
        carried=v["carry"]
        def combine(reading,role):
            current=reading or dict(reader=role,rubric=state["rubric_sha"],items={})
            need(not carried.keys()&current["items"].keys(),"已绑定的题请沿用已审条件，仅提炼差异")
            return dict(current,items={**carried,**current["items"]})
        first=combine(first,"已审一")
        second=combine(second,"已审二")
    sig=digest([first,second,v["decisions"],v["corrections"]])
    if v.get("merged")==sig:
        return
    result=asset or req.compare(v["source"],first,second,v["decisions"])
    # The first reader can start immediately. Only agreed rows become exportable.
    active=deepcopy({**first["items"],**result["approved"]})
    for addition in v["corrections"].values():
        rid=addition["id"]
        extra=addition["condition"]
        mapped=next((c for c in active[rid] if c["key"]==extra["key"]),None)
        if mapped:
            need(mapped==extra,"晚到读表与本轮新增条件同名，保留原文处理分歧")
        else:
            active[rid].append(extra)
    req.checked(v["source"],dict(first,items=active))
    specs={k:r["original"] for k,r in v["source"]["items"].items()}
    graph=Board.new(specs,state.get("tier3_plan",{}))
    graph.apply({"approved":active})
    for key, task in graph.tasks.items():
        old=b.tasks.get(key)
        if not old:
            b.tasks[key]=task
        elif old.get("condition") != task.get("condition"):
            # Structural changes must not let us lose an unresolved operation or scene.
            for field in ("window","onsite","locks","wait","wait_started","uses","next_step","unclear"):
                if field in old:
                    task[field]=old[field]
            if old.get("condition"):
                task["recheck"]=True
                b.history("replaced_condition",task=key,prior=old["condition"])
            b.tasks[key]=task
        elif task.get("condition"):
            # The condition text can stay the same when a sibling or dependency moves.
            extra=[k for k in old["after"] if k not in old.get("required",[]) and k in graph.tasks]
            old.update(alternatives=task.get("alternatives",[]),required=task["required"],
                       after=list(dict.fromkeys(task["after"]+extra)),whole_anchor=task["whole_anchor"],
                       rounds=task["rounds"])
    for key in list(b.tasks):
        if key not in graph.tasks and b.tasks[key].get("condition"):
            need(key not in b.protected() and not b.tasks[key].get("wait")
                 and not (b.data.get("pending") and b.data["ops"][b.data["pending"]]["task"]==key),
                 "待替换的条件仍保护现场，先保留原件或核对未决动作")
            b.history("retired_condition",task=key,prior=b.tasks.pop(key))
            b.data["deferred"].pop(key,None)
            b.data["watch"].pop(key,None)
    b.data["readings"]=result
    v["merged"]=sig


def reading(b,root,state,act,payload):
    v=b.data["verification"]
    source=v["source"]
    if act=="carry":
        need(not v.get("asset") and not v.get("carry") and not v.get("first") and not v.get("claims")
             and not workspace.read(root,state,"readings"),"要在本轮独立读表之前选择差异复用")
        carried=req.carry(source,payload)
        v.update(carry=carried,carried_from=payload["checksum"])
        sync_readings(b,root,state)
        return dict(carried=list(carried),unreviewed=b.data["readings"]["unreviewed"],reusable=False)
    if act=="reuse":
        need(not v.get("first") and not v.get("claims") and not v.get("asset") and not v.get("carry"),"本轮已绑定条件，保留原版本")
        result=req.unpack(source,payload)
        b.apply(result)
        v["asset"]=payload["checksum"]
    else:
        need(not v.get("asset"),"本轮已绑定已审版本")
        if act=="propose":
            first=req.checked(source,payload["reading"])
            prior=v.get("first")
            if prior:
                need(first["reader"]==prior["reader"] and all(first["items"].get(rid)==rows
                     for rid,rows in prior["items"].items()),"只能补齐未提炼的题号，已采用项按补充机制处理")
            v["first"]=first
        else:
            need(v.get("first"),"先交独立条件，只需处理原句分歧")
            for rid,choice in payload.get("decisions",{}).items():
                need(rid in b.data["readings"].get("disputes",{}),"只处理当前仍有分歧的条目")
                v["decisions"][rid]=choice
        sync_readings(b,root,state)
        result=b.data["readings"]
    return {k:result[k] for k in ("reusable","disputes","unreviewed")}


def supplement(b,root,state,payload):
    v=b.data["verification"]
    if "ref" in payload:
        ref=payload["ref"]
        need(ref in v.get("supplements",{}),"补充已处理或提议不属本单")
        addition=v["supplements"][ref]["item"]
        if payload.get("decision")=="decline":
            need(m.text(payload.get("reason")) and m.text(payload.get("quote")) and
                 payload["quote"] in str(v["source"]["items"][addition["id"]]["original"]),
                 "拒绝补充须有原句及不适用依据")
            v.setdefault("declined",{})[ref]=dict(payload,at=m.now())
            refresh(b,root,state)
            return dict(task=addition["id"],declined=ref)
        payload=dict(addition,ref=ref)
    rid=payload["id"]
    condition=payload["condition"]
    need(rid in v["source"]["items"] and b.tasks[rid].get("condition") and
         all(m.text(payload.get(k)) for k in ("premise","test")) and isinstance(condition,dict) and
         condition.get("tier") in (2,3) and m.text(condition.get("key")),
         "先提交原文条件，再补原句、遗漏前提和区分方法")
    need(not any(rid==t["ids"][0] and t.get("condition",{}).get("key")==condition["key"]
                 for t in b.tasks.values()),"已有同名条件，不能静默替换")
    key=rid+"."+str(condition["tier"])+"."+condition["key"]
    v["corrections"][key]=dict(payload,at=m.now())
    sync_readings(b,root,state)
    need(key in b.tasks,"补充条件没有对应原文")
    b.history("supplement",task=key,premise=payload["premise"],test=payload["test"])
    refresh(b,root,state)
    return dict(task=key,scope="本轮补充，不能直接导出")


def assertion(state,rid,level,*,proof=None,excerpt=None):
    """Only the relevant factual statement is disclosed, after the independent observation."""
    row=state["items"].get(rid,{})
    if level==2:
        facts={k:normalized(row[k]) for k in ("observed","inferred") if m.text(row.get(k))}
        if excerpt:
            return {k:normalized(excerpt) for k,value in facts.items() if normalized(excerpt) in value}
        return facts
    trial=row.get("tier3") or {}
    incident=state.get("counter_reviews",{}).get(rid,{})
    if trial.get("outcome")=="进行中" and incident:
        from counter_review import provisional
        if provisional(incident["trial"])==trial:
            trial=incident["trial"]
    checks=[dict(at=normalized(c.get("at")),result=normalized(c.get("result")),order=c.get("order"),
                 round=c.get("round"),target=c.get("target"),
                 sha=row.get("hashes",{}).get(c.get("file"),c.get("file",""))) for c in trial.get("checks",[])]
    if proof:
        on_topic={r["sha"] for r in proof["records"]}
        checks=[c for c in checks if c["sha"] in on_topic] or checks
    return dict(action=normalized(trial.get("action")),outcome=trial.get("outcome"),checks=checks)


def scope_revision(state,rid,level,**opts):
    return digest(assertion(state,rid,level,**opts))


def options(b,key):
    return [key,*b.tasks[key].get("alternatives",[])]


def failure_basis(b,lower):
    claims=b.data["verification"]["claims"]
    # A derived condition must take the actual disproof into its own audit packet.
    keys=dict.fromkeys(options(b,lower))
    for k in list(keys):
        keys.update(dict.fromkeys(claims.get(k,{}).get("linked",{})))
    return {k:claims.get(k,{}).get("id") for k in keys}


def refuted(b,key):
    return accepted(b,key,"counter") or accepted(b,key,"prerequisite")


def dependency_hint(b,key):
    for dep in b.tasks[key].get("required",[]):
        if (b.tasks[dep]["level"]<=b.tasks[key]["level"] and
                all(refuted(b,k) for k in options(b,dep))):
            if b.data["verification"]["claims"].get(dep,{}).get("decisive"):
                return f"必要前提 {dep} 已证伪。若确实无法执行，以 exempt 说明依赖、已试范围和恢复条件"
            return f"必要前提 {dep} 已证伪。若确实无法执行，交 prerequisite，via={dep}，说明 premise 和 finding 待核"
    return None


def missing_requirement(b,key,settled):
    claims=b.data["verification"]["claims"]
    record=claims[key]["record"]
    if claims[key].get("decisive") and record["outcome"] in EXCEPTIONS:
        return None
    def proven(k,result):
        return k in settled and claims[k]["record"]["outcome"]==result
    if record["outcome"]=="prerequisite":
        # A single mandatory failure prevents the outcome. Optional routes must all be exhausted.
        return next((k for k in options(b,record["via"]) if not (proven(k,"counter") or proven(k,"prerequisite"))),None)
    return next((dep for dep in b.tasks[key].get("required",[])
                 if not any(proven(k,"verified") for k in options(b,dep))),None)


def validate_item(b,root,state,key,item):
    from review_provenance import collect
    task=b.tasks[key]
    spec=task.get("condition")
    need(spec,"先按原文提交本题的独立条件")
    need(isinstance(item,dict) and item.keys()<={
        "outcome","finding","refs","premise","scope","conflict","attempts","limit","resume",
        "via","op","ops","object","relevance","method","disagree","context","route","reason","excerpt","media_limit"},
        "核验需要结论、实际结果和对应原件")
    outcome=item.get("outcome")
    need(outcome in OUTCOMES and m.text(item.get("finding")),"给出实际结果和验证结论")
    if "media_limit" in item:
        need(outcome in EXCEPTIONS,"缺画面只可申请受阻复核，不是业务事实或反例")
    if outcome in EXCEPTIONS:
        need(all(m.text(item.get(f)) for f in ("premise","attempts","limit","resume")),
             "例外需本条件的前提、已试办法、具体限制和可恢复路径")
    if outcome=="counter":
        need(all(m.text(item.get(f)) for f in ("premise","conflict","scope")),
             "反例需本条件适用前提、查找范围与实际冲突")
    if outcome=="prerequisite":
        lower=item.get("via")
        need(lower in task.get("required",[]) and b.tasks[lower]["level"]<=task["level"] and
             b.tasks[lower]["ids"][0]==task["ids"][0] and
             all(refuted(b,k) for k in options(b,lower)) and m.text(item.get("premise")),
             "只可引用同题明列的同档或下档必要前提，所有备选路径须经复核证伪")
    if spec.get("when"):
        need(m.text(item.get("premise")),"说明当前前提是否适用")
    if spec.get("object") and item.get("object"):
        need(item["object"]==spec["object"],"原件的对象与原句不同")
    rid=task["ids"][0]
    proof=collect(b,root,state,key,item)
    if item.get("method"):
        from review_explore import linked_operations
        method=b.data["verification"]["methods"].get(item["method"])
        need(method and method["task"]==key and method.get("decision")!="decline" and
             linked_operations(method,[b.data["ops"][ref] for ref in proof["operations"]]),
             "声明复验须有本条件收到方法后对应对象的本机操作，独立走通可直接交本机结果")
    excerpt=item.get("excerpt")
    statement=assertion(state,rid,task["level"],proof=proof,excerpt=excerpt)
    if excerpt is not None:
        need(m.text(excerpt) and task["level"]==2 and statement,"仅可摘取本题事实或推测栏内原句")
    if task["level"]==3:
        same=[k for k,t in b.tasks.items() if t["ids"][0]==rid and t["level"]==3]
        if len(same)==1:
            need(not (statement["outcome"]=="反例" and outcome=="verified" or
                      statement["outcome"]=="通过" and outcome in ("counter","prerequisite")),
                 "唯一三档条件和当版判稿直接冲突，请核实原件并修正对应陈述")
    if outcome=="counter" and task["level"]==3:
        row=state["items"].get(rid,{})
        checked={row.get("hashes",{}).get(r.get("file")) for r in row.get("tier3",{}).get("checks",[])}
        need(checked.intersection(r["sha"] for r in proof["records"]),
             "反例须核对当前三档候选实际引用的原件")
    data=dict(task=key,condition=condition_id(b,key),record=deepcopy(item),evidence=proof,
              epoch=b.epoch,statement=statement,claim=digest(statement))
    if outcome=="prerequisite":
        data["linked"]=failure_basis(b,item["via"])
    # A cosmetic rewrite cannot erase an unresolved contradiction using the same material.
    data["basis"]=digest([data["condition"],data["claim"],outcome,normalized(item.get("premise")),
                          [(r["sha"],r["at"],r.get("interval")) for r in proof["records"]]]+
                          ([data["linked"]] if "linked" in data else []))
    data["id"]=digest(data)
    return data


def submit(b,root,state,items):
    need(isinstance(items,dict) and items,"一次提交一个或多个条件")
    v=b.data["verification"]
    result={}
    for key,item in items.items():
        need(key in b.tasks,"未知条件 "+key)
        need(not state["items"].get(b.tasks[key]["ids"][0],{}).get("facts"),
             "本题已按事实判档，请用 put 更正相关事实")
        try:
            claim=validate_item(b,root,state,key,item)
        except (ValueError,OSError,KeyError,TypeError) as error:
            result[key]=dict(gap=str(error))
            v["attempts"][key]=dict(reason=str(error),at=m.now())
            continue
        prior=v["claims"].get(key)
        if prior and prior["id"]!=claim["id"]:
            v["prior"].append(prior)
        v["claims"][key]=claim
        v["attempts"].pop(key,None)
        result[key]=dict(id=claim["id"],outcome=item["outcome"])
    refresh(b,root,state)
    for key,row in result.items():
        row["status"]=b.tasks[key]["status"]
        if key in v["open"]:
            row["next"]=v["open"][key]
    return result


def accepted(b,key,outcome):
    v=b.data["verification"]
    claim=v["claims"].get(key)
    return (claim and claim["record"]["outcome"]==outcome and
            b.tasks.get(key,{}).get("accepted")==claim["id"])


def gap_for(b,key,task,claim,checks,root,state):
    from review_provenance import intact
    v=b.data["verification"]
    if task.get("wait"):
        return "等待中的对象或结果尚未核实"
    if not claim:
        return v["attempts"].get(key,{}).get("reason") or task.get("next_step") or "补本条件原件"
    record=claim["record"]
    if condition_id(b,key)!=claim["condition"]:
        return "原句或条件已变，核实仍适用的依据"
    if (record["outcome"] in EXCEPTIONS and claim["epoch"]!=b.epoch and
            (not claim.get("decisive") or record["outcome"]=="blocked")):
        return "现场已变，重核限制是否仍成立"
    if not claim.get("decisive") and claim["claim"]!=scope_revision(state,task["ids"][0],task["level"],
                                      proof=claim["evidence"],excerpt=record.get("excerpt")):
        return "本条件关联的主张或原件已变化，核对当版陈述"
    if not intact(root,state,claim,b):
        return "原件、操作或定位已变，请补当版依据"
    if record["outcome"]=="prerequisite":
        if record["via"] not in task.get("required",[]) or claim["linked"]!=failure_basis(b,record["via"]):
            return "所引必要前提已变化"
    from review_audit import review_gap
    return review_gap(b,key,claim,checks)


def tier3_groups(b,rid):
    return {frozenset(options(b,k)) for k,t in b.tasks.items() if t["ids"][0]==rid and t["level"]==3}


def tier3_consistency(b,state,rid):
    groups=tier3_groups(b,rid)
    if not groups or any(k in b.data["verification"]["open"] for group in groups for k in group):
        return
    outcome=assertion(state,rid,3)["outcome"]
    if outcome=="反例" and not any(all(accepted(b,k,"counter") for k in group) for group in groups):
        return "三档反例尚未排除一项必要要求的所有适用路径，核对有证据的备选路径及当版结论"
    if outcome=="通过" and not all(any(accepted(b,k,"verified") for k in group) for group in groups):
        return "三档通过与当版条件核验不符，核对缺少实证的要求或修正结论"


def refresh(b,root,state):
    """Rebuild on read, including a late assistant reply. Only the owner persists the board."""
    v=b.data.get("verification")
    if not v:
        return
    sync_readings(b,root,state)
    import review_decision as decision
    if decision.enabled(state):
        decision.integrate(b,state)
    checks=workspace.read(root,state,"audits")
    v.update(audit_due={},audited={})
    gaps={}
    settled=set()
    for key,t in b.tasks.items():
        claim=v["claims"].get(key)
        message=gap_for(b,key,t,claim,checks,root,state)
        if message:
            gaps[key]=message
        else:
            settled.add(key)
    changed=True
    while changed:
        changed=False
        for key in list(settled):
            dep=missing_requirement(b,key,settled)
            if dep:
                settled.remove(key)
                gaps[key]="必要前提未核实 "+dep
                changed=True
    for key,t in b.tasks.items():
        if key in settled:
            claim=v["claims"][key]
            t.update(status="done",accepted=claim["id"],answer=claim["record"]["finding"],
                     counterexample=claim["record"]["outcome"]=="counter")
            if claim["epoch"]==b.epoch:
                t.update(locks=[],window=False,onsite=False)
            b.data["deferred"].pop(key,None)
        else:
            if t["status"]=="done":
                t["status"]="gap"
            for field in ("accepted","answer","counterexample","not_applicable"):
                t.pop(field,None)
    for key in list(gaps):
        if b.answered(key):
            gaps.pop(key)
        elif key not in v["claims"] or gaps[key].startswith("必要前提未核实 "):
            gaps[key]=dependency_hint(b,key) or gaps[key]
    v["open"]={key:description(b,key,note) for key,note in gaps.items()}
    if b.data["pending"]:
        v["open"]["operation"]="上次操作效果未明，先核对实际结果"
    for rid in v["source"]["items"]:
        conflict=tier3_consistency(b,state,rid)
        if conflict:
            v["open"][rid+".tier3"]=conflict
        if rid in b.data["readings"].get("disputes",{}):
            v["open"][rid+".reading"]="按原句处理两方提炼的分歧"
        elif rid not in b.data["readings"].get("approved",{}):
            v["open"][rid+".reading"]="等待两份独立条件对照"
    v["supplements"]={}
    handled={c.get("ref") for c in v["corrections"].values()}|set(v.get("declined",{}))
    for ref,row in workspace.read(root,state,"supplements").items():
        if ref not in handled:
            addition=row["item"]
            v["supplements"][ref]=row
            v["open"][addition["id"]+".suggestion."+ref]=("核对现场补充 "+addition["condition"]["quote"]+
                " · "+addition["premise"]+"，用 flow supplement 处理")
    from review_audit import release
    from review_provenance import media_gaps
    media_gaps(b,state,root)
    from review_context_media import refresh as review_views
    if decision.enabled(state):
        # Extra views remain accessible for targeted checks but cannot create a quota.
        v.update(look_due={},looked=[])
    else:
        review_views(b,checks)
    from review_explore import current_methods
    current_methods(root,state,b)
    release(b,state,checks)
    if decision.enabled(state):
        import review_progress, review_opens
        # Independent audit and sweep may progress before the manager imports Read events.
        v["lead_views"]=review_opens.project(root,state)
        v["open"].update(review_opens.gaps(v["lead_views"]))
        review_progress.project(b,state,set(v["audit_due"].values())|set(v["audited"]))
        try:
            v["support"]=review_progress.support(b,root,state)
            v.pop("support_warning",None)
        except (KeyError,ValueError,AttributeError,OSError,TypeError):
            v.update(support=None,support_warning="技术回执未知，核原平台，不重派")
    return v["open"]


def description(b,key,reason):
    t=b.tasks[key]
    body=t.get("quote") or t["goal"]
    return str(body)+" · "+reason


def summary(b):
    v=b.data["verification"]
    reading=b.data["readings"]
    shared={k:v[k] for k in ("items","progress","support","support_warning","lead_views") if k in v}
    return dict(**shared,open=deepcopy(v["open"]),supplements=v.get("supplements",{}),methods=v["methods"],audit_due=list(v["audit_due"].values()),audited=v["audited"],
                extra_views=len(v.get("look_due",{})),
                disputes=list(reading.get("disputes",{})),
                unreviewed=reading.get("unreviewed",list(v["source"]["items"])),
                verified=[key for key in b.tasks if accepted(b,key,"verified")],
                prerequisites={k:v["claims"][k]["record"]["via"] for k in b.tasks if accepted(b,k,"prerequisite")},
                exceptions={key:val["record"]["finding"] for key,val in v["claims"].items()
                            if key in b.tasks and val["record"]["outcome"] in EXCEPTIONS and key not in v["open"]})


def blockers(board,root,state):
    if board.data.get("verification"):
        return dict(refresh(board,root,state))
    # A historic replay has only a coarse ledger. Never attribute new decisions to it.
    gaps={key:description(board,key,"原条件仍未完成") for key in board.tasks if not board.answered(key)}
    gaps["verification"]="缺本轮条件账，不能推定已验证"
    if board.data.get("pending"):
        gaps["operation"]="先核对上次动作的实际结果"
    return gaps


def project(root,state,strict=False):
    """Freeze the same gaps for publication as for release. Never delay a forced stop."""
    from counter_review import provisional
    from review_flow_io import load
    try:
        b=load(root,state)
        snapshot=summary(b)
        state["verification"]=snapshot
        reviews=state.setdefault("counter_reviews",{})
        for rid,row in state["items"].items():
            trial=row.get("tier3") or {}
            previous=reviews.get(rid,{})
            if trial.get("outcome")=="进行中" and previous and provisional(previous["trial"])==trial:
                trial=previous["trial"]
            if trial.get("outcome")!="反例":
                reviews.pop(rid,None)
                continue
            records=[key for key,t in b.tasks.items() if t["ids"][0]==rid and t["level"]==3]
            ok=(any(accepted(b,k,"counter") for k in records) and rid+".tier3" not in snapshot["open"]
                and not any(k in snapshot["open"] for k in records))
            reviews[rid]=dict(trial=trial,revision=scope_revision(state,rid,3))
            if ok:
                reviews[rid]["decision"]="assistant"
            row["tier3"]=trial if ok else provisional(trial)
    except (ValueError,KeyError,OSError,TypeError,AttributeError) as exc:
        if strict:
            raise
        view=deepcopy(state.get("verification",{}))
        if state.get("workflow_release")=="3.3.1":
            from review_progress import compact
            view=dict(progress=compact(None),support=None)
        view.setdefault("open",{})["verification"]="状态未能核实 "+str(exc)
        state["verification"]=view


def commit_early(root,state,specs):
    """Read the very last support revision under a non-blocking shared lease. No lease for forced delivery."""
    import fcntl
    import os
    require=workspace.home(root)/".support.lock"
    try:
        fd=os.open(require,os.O_RDONLY|os.O_NOFOLLOW)
    except OSError:
        return {"verification":"助手工作区不可用，保留原稿并核对本轮复核"}
    with os.fdopen(fd,"rb") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            return {"verification":"原助手正在写入，待本次回执落下后重核差异"}
        if m.user_controls(root) or m.manual_stop_pending(root):
            return {"verification":"用户已接管或要求停止，不能提前封稿"}
        project(root,state,strict=True)
        if state["verification"]["open"]:
            return state["verification"]["open"]
        if m.now()>=state["deadline"]:
            original,specs=m.snapshot(root)
            m.expire(root,original,specs)
            state.update(original)
            return {}
        m.save(root,state,specs)
        return {}


def appendix(view):
    lines=["","## 条件核验与未完工作",""]
    for key,message in view.get("open",{}).items():
        lines.append("- "+key+"　"+m.report.clean(message))
    if not view.get("open"):
        lines.append("无未决条件。")
    for key,message in view.get("exceptions",{}).items():
        lines.append("- "+key+"　经核限制，未证实范围　"+m.report.clean(message))
    return "\n".join(lines)+"\n"
