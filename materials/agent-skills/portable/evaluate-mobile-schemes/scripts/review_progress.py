"""A shared read model. Conditions, outstanding records and graded items are different counts."""

ENTRY="review_mobile status"
COUNTS=("total","graded","linked","reviewed","gaps","unjudged","conditions","open","due","materials")


def compact(snapshot):
    """No default zero: a brief or damaged response cannot certify completion."""
    p=snapshot.get("progress") if isinstance(snapshot,dict) else None
    if (isinstance(p,dict) and p.get("known") is True and
            all(type(p.get(k)) is int and p[k]>=0 for k in COUNTS)
            and p["graded"]+p["unjudged"]==p["total"] and p["reviewed"]<=p["linked"]<=p["total"]
            and p["gaps"]<=p["total"] and p["due"]<=p["open"]):
        return dict(p,entry=ENTRY)
    return dict(dict.fromkeys(COUNTS),known=False,entry=ENTRY,warning="核证进度待核，请读完整回执")


def project(b,state,linked):
    v=b.data["verification"]
    groups={rid:[] for rid in v["source"]["items"]}
    for key,t in b.tasks.items():
        groups[t["ids"][0]].append(key)
    rows={}
    materials=set()
    for rid,keys in groups.items():
        row=state["items"].get(rid,{})
        missing=[k for k in keys if k not in linked and not b.answered(k)]
        gaps=[k for k in v["open"] if k.split(".")[0]==rid]
        claims=[k for k in keys if k in v["claims"]]
        for k in claims:
            for ref in v["claims"][k]["evidence"]["records"]:
                materials.add(ref["sha"])
        tied=bool(claims and not missing)
        checked=tied and not (set(gaps)-{rid+".lead_open"}) and all(k in v["audited"] for k in claims)
        rows[rid]=dict(graded=row.get("tier") is not None,linked=tied,reviewed=checked,
                       assessed=bool(row.get("assessment") and row["assessment"]!="待补"),
                       conditions=len(keys),missing=missing,gaps=gaps)
    def count(flag):
        return sum(bool(r[flag]) for r in rows.values())
    v["items"]=rows
    v["progress"]=dict(known=True,entry=ENTRY,total=len(rows),graded=count("graded"),
             unjudged=len(rows)-count("graded"),linked=count("linked"),reviewed=count("reviewed"),
             gaps=count("gaps"),conditions=len(b.tasks),open=len(v["open"]),due=len(v["audit_due"]),
             materials=len(materials))


def support(b,root,state):
    """Keep the platform's receipt and the lead's verification separate."""
    from review_signals import read
    import mobile_review as m
    reports=b.data.get("technical",{}).get("reports",{})
    result={}
    for issue in read(root,state):
        if issue["kind"]!="主动报告" or issue.get("resolution"):
            continue
        ref=issue["ref"]
        receipt=reports.get(ref,{})
        stage=receipt.get("status") or ("prepared" if receipt.get("prepared") else "unsent")
        verified=receipt.get("result")=="verified"
        owner="主评"
        if stage=="unsent":
            action="核对首单回执并用原号补送，禁止另开技术委托"
        elif stage=="prepared" and m.now()-receipt["prepared"]>120:
            owner,action="主会话","技术委托缺回执，核实原派出记录，勿重派"
        elif stage=="prepared":
            action="核对平台回执。尚未调用时仅派一次，缺回执不可推定已送达"
        elif stage=="completed":
            action="已核实，按结果继续" if verified else "先核本机效果，用 flow tech 记结果和依据"
        elif stage in ("failed","cancelled","unknown","canceled"):
            owner,action="主会话","核对原委托的失败或缺失回执，勿换模型或重派"
        else:
            owner,action="技术支持","等待原委托交回，主评继续无冲突项"
        result[ref]=dict(id=issue["id"],stage=stage,owner=owner,next=action,verified=verified,
                         delivered=bool(receipt.get("taskId") and stage not in ("failed","unknown","cancelled","canceled")),
                         result=receipt.get("result"),impact=issue["details"]["impact"][:135],
                         overdue=bool(stage=="prepared" and m.now()-receipt["prepared"]>120))
    return result
