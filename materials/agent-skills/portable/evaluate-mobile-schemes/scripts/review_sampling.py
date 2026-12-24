"""An advisory batch budget. Random coverage is per product and cannot be bought with risk checks."""
from collections import Counter
import math
import secrets

import mobile_review as m
import review_guidance as guidance
import review_notices as notices
import review_origin as origin
import review_signals as signals
import review_visual as visual
import review_workspace as book
import tier3_review as t3
from review_objections import digest,scope,revision

need=m.need


def candidates(root,state,specs):
    business=[k for k,s in specs.items() if not m.hard(s)]
    judged={k:state["items"][k] for k in business if state["items"].get(k,{}).get("tier") is not None}
    # An exploratory alert may precede the first grade. Until resolved, it belongs
    # to the risk pool even after a revision stops the notice on the lead's side.
    flagged={x["id"] for x in notices.current(root,state)
             if x["level"]!="green" and not x.get("resolution")}
    flagged.update(x["id"] for x in signals.read(root,state) if not x.get("resolution"))
    flagged.update(t3.summary(state).get("review_order",[]))
    fields=visual.summary(state,specs)
    flagged.update(k for k in fields["review_needed"] if k in fields["no_screenshot"]
                   or k in fields["no_recording"] or k in fields["unchecked"])
    hints=guidance.view(state,specs,list(judged),detail=True)["items"] if judged else {}
    risks={}
    for k,row in judged.items():
        hint=hints.get(k,{})
        t=row.get("tier3",{})
        tags=[]
        if k in flagged:
            tags.append("已报警")
        if t.get("outcome")=="推断" or row.get("inferred"):
            tags.append("含推断")
        if row.get("tier")==3:
            tags.append("高档")
        if hint.get("rounds",0)>1 or hint.get("min_targets",0)>1 or hint.get("notes",{}).get("continuous"):
            tags.append("多步复测")
        tags.extend(hint.get("notes",{}).get("risk",[]))
        if row.get("visual_gap"):
            tags.append("缺画面")
        priority=(7*("已报警" in tags)+4*("含推断" in tags)+2*("高档" in tags)
                  +2*("多步复测" in tags)+len(tags))
        if priority:
            risks[k]=(priority,tags)
    return business,judged,flagged,risks


def valid(root,state,x):
    if revision(state,x["id"])!=x["revision"]:
        return "原判已变"
    if not x.get("seen"):
        return "待查"
    try:
        for p in x["proof"]:
            if book.material(root,state,p["file"])[1]!=p["sha"]:
                return "原件已变"
    except guidance.INVALID:
        return "原件已变"
    return "已核"


def summary(root,state):
    rows=book.read(root,state,"checks")
    draws=[dict(x,ref=ref,status=valid(root,state,x)) for ref,x in rows.items()]
    complete=[d for d in draws if d["status"]=="已核"]
    return dict(draws=draws,verified=dict(Counter(d["kind"] for d in complete)),
                pending=[d["id"] for d in draws if d["status"]!="已核"],
                material=[d["id"] for d in complete if d.get("finding")],
                random_done=any(d["kind"]=="random" for d in complete))


def allocate(root,state,rid,kind,reason,**fields):
    version=revision(state,rid)
    ref=digest([scope(state),rid,kind,version])[:20]
    with book.edit(root,state,"checks") as rows:
        current,_=m.snapshot(root)
        need(revision(current,rid)==version,"判档刚刚更新，请重新取样")
        if ref in rows:
            need(kind!="credit","本版已有独立核实，请检查记录及原件")
            return ref
        for x in rows.values():
            if x["id"]==rid and x["revision"]==version:
                raise ValueError("该版本已有抽查或核实记录")
            if kind=="random" and x["kind"]=="random" and valid(root,state,x) in ("待查","已核"):
                return digest([scope(state),x["id"],"random",x["revision"]])[:20]
        rows[ref]=dict(id=rid,kind=kind,reason=reason,revision=version,at=m.now(),**fields)
    return ref


def draw(cases):
    """Explicit roots only. No filesystem crawl, no sharing content or evidence between products."""
    need(len({scope(s) for root,s,sp in cases})==len(cases),"请按批给出不重复的工作区")
    need(len({s["rubric_sha"] for root,s,sp in cases})==1,"只对同版量表合并风险名额")
    pool=[]
    total=risk_used=credit=0
    cases_out={}
    for root,state,specs in cases:
        business,judged,flagged,risks=candidates(root,state,specs)
        total+=len(business)
        prev=summary(root,state)
        used=[d for d in prev["draws"] if d["status"] in ("已核","待查")]
        chosen={d["id"] for d in prev["draws"] if d["status"]!="原判已变"}
        risk_used+=sum(d["kind"]=="risk" for d in used)
        credit+=sum(d["kind"]=="credit" and d["status"]=="已核" for d in used)
        free=[k for k in judged if k not in flagged and k not in chosen]
        notes=[]
        if not any(d["kind"]=="random" for d in used):
            if free:
                rid=secrets.choice(free)
                allocate(root,state,rid,"random",["抽取时未报警"],eligible=len(free))
                chosen.add(rid)
            else:
                notes.append("尚无未报警且未抽过的已判业务题，保留随机缺口")
        cases_out[str(root)]=dict(judged=len(judged),total=len(business),notes=notes)
        for rid,(priority,tags) in risks.items():
            if rid not in chosen:
                pool.append((priority,root,state,rid,tags))
    reference=max(len(cases),math.ceil(total*.10))
    risk_slots=reference-len(cases)
    left=max(0,risk_slots-risk_used-credit)
    for _,root,state,rid,tags in sorted(pool,key=lambda x:-x[0])[:left]:
        allocate(root,state,rid,"risk",tags)
    for root,state,specs in cases:
        cases_out[str(root)].update(summary(root,state))
    return dict(reference=reference,random_reserved=len(cases),risk_slots=risk_slots,
                credits=min(credit,risk_slots),cases=cases_out,
                hint="10% 为整批初期参考。抽到不等于已核，优先核对应时段及未经主评挑选的原件。")


def verify(root,state,specs,*,ref,rid,name,at,seen,finding=None,independent=None,expected=None):
    proof=[notices.cite(root,state,name,at)]
    need(name.startswith("evidence/") and not origin.capture_receipt(root,{},name)
         and not name.lower().endswith((".py",".sh",".swift",".js",".ets",".hap",".apk")),
         "抽查需要主评本轮业务运行原件，不能用脚本或采集回执")
    origin.check(root,state,name,False)
    seen=notices.short(seen)
    if independent:
        need(not ref and rid in specs and not m.hard(specs[rid]) and
             state["items"].get(rid,{}).get("tier") is not None and independent.startswith("samples/"),
             "独立核实抵扣需要业务题、本轮原件和独立样本")
        need(expected==revision(state,rid),"独立核实需给 brief 的本题当前 revision")
        from review_probe import validate as check_probe
        check_probe(root,state,independent)
        proof.append(notices.cite(root,state,independent,at))
        need(proof[0]["sha"]!=proof[1]["sha"],"相同原件不能算独立核实")
    else:
        need(ref and not rid and not expected,"抽查给 sample 的编号，独立核实单独用 --id")
        rows=book.read(root,state,"checks")
        need(ref in rows and not rows[ref].get("seen"),"抽查编号无效或已核")
        rid=rows[ref]["id"]
        expected=rows[ref]["revision"]
    need(revision(state,rid)==expected,"原判已变化，重读后再核")
    if finding:
        alerts=book.read(root,state,"alerts")
        entry=alerts.get(finding,{})
        need(entry.get("id")==rid and entry["revision"]==expected and entry["level"] in ("red","yellow")
             and not entry.get("resolution"),"实质遗漏要引用同题、同版的未核结紧急或普通疑点")
        cited=entry["proof"]
        need(book.material(root,state,cited["file"])[1]==cited["sha"],"疑点原件已变化")
    if independent:
        ref=allocate(root,state,rid,"credit",["已有独立对照"],proof=proof,seen=seen,
                     checked=m.now(),finding=finding)
    else:
        with book.edit(root,state,"checks") as rows:
            need(ref in rows and not rows[ref].get("seen") and
                 valid(root,m.snapshot(root)[0],rows[ref])=="待查","判档或抽查记录已变化")
            rows[ref].update(proof=proof,seen=seen,checked=m.now(),finding=finding)
    return dict(verified=ref,id=rid,material=bool(finding))


def expand(root,state,specs,parent,ids,why):
    """Targeted 1–2 item follow-up on material findings, never recursive."""
    need(1<=len(ids)<=2 and len(set(ids))==len(ids),"只追加一至两道同类题")
    why=notices.short(why)
    rows=book.read(root,state,"checks")
    origin=rows.get(parent)
    need(origin and origin["kind"]!="extra" and origin.get("finding") and valid(root,state,origin)=="已核",
         "须挂有实质疑点的常规抽查编号。再次同类错误交专项决策")
    need(not any(x["kind"]=="extra" for x in rows.values()),"已追加过本单同类抽查，继续扩大须单独决策")
    taken={d["id"] for d in rows.values() if valid(root,state,d)!="原判已变"}
    need(all(k in specs and k not in taken and not m.hard(specs[k]) and
             state["items"].get(k,{}).get("tier") is not None for k in ids),"追加须为未抽过的已判业务题")
    return dict(extra=[allocate(root,state,rid,"extra",[why],parent=parent) for rid in ids])
