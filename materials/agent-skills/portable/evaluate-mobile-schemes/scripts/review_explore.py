"""A separate device ledger for the original explorer. Never writes the lead's root."""
import secrets
import mobile_review as m
from review_dedicated import permitted as permitted_media
import review_workspace as ws
import review_flow_io as io
from review_flow_support import Queue
from review_objections import digest,scope

need=m.need


class Explorer:
    def __init__(self,root,state,specs,thread,*,unshared=None):
        self.unshared=unshared
        self.specs=specs
        self.lead,self.original,self.thread=root,state,thread
        self.assignment=Queue(root,state,specs).contact(thread)
        serial=self.assignment.get("assistantSerial")
        need(m.text(serial) and serial!=state["serial"] and not serial.startswith("-")
             and not any(x.isspace() for x in serial),"需要本单独立探索机位")
        self.state=dict(state,serial=serial)
        board=io.load(root,state)
        self.epoch=board.epoch
        self.control=board.data["control"]
        self.root=ws.home(root)/"samples"
        need(self.root.resolve()==self.root and (self.root/"evidence").resolve()==self.root/"evidence",
             "独立机材料目录异常")
        self.check_context()
        (self.root/"evidence").mkdir(mode=0o700,parents=True,exist_ok=True)

    def check_context(self):
        state,specs=m.snapshot(self.lead)
        ws.active(self.lead,state)
        need(scope(state)==scope(self.original) and state["identity"]==self.original["identity"]
             and Queue(self.lead,state,specs).contact(self.thread)==self.assignment,"本单探索授权已变化")
        board=io.load(self.lead,state)
        need(self.epoch==board.epoch and self.control==board.data["control"],"现场或接管状态已变化")

    def observe(self,layout,name):
        self.check_context()
        with ws.edit(self.lead,self.original,"exploration",live=True) as rows:
            rows["scene"]=dict(tree=name,at=m.now(),epoch=self.epoch,serial=self.state["serial"],
                               sha=m.evidence(self.root,name,self.state))

    def prepare(self,rid,op,effects,before,**options):
        self.check_context()
        with ws.edit(self.lead,self.original,"exploration",live=True) as rows:
            need(not rows.get("pending"),"专机有发令效果未明，先 inspect 后核对")
            self.departure(rows,rid)
            ref=secrets.token_hex(12)
            rows.setdefault("ops",{})[ref]=dict(ref=ref,task=rid,method=op,before=before,
                 before_sha=m.evidence(self.root,before,self.state),status="permitted",at=m.now(),
                 epoch=self.epoch,control=self.control,serial=self.state["serial"],**options)
            rows["pending"]=ref
            return ref

    def departure(self,rows,rid):
        """Only a change of work on the device can interrupt an unsent finding.
        Being at a different screen does not prove a method exists.
        """
        ops=sorted((op for op in rows.get("ops",{}).values() if op.get("issued") and
                    op["epoch"]==self.epoch and op["control"]==self.control),
                   key=lambda op:op["issued"],reverse=True)
        if not ops or ops[0]["task"]==rid:
            return
        previous=ops[0]["task"]
        changed=[]
        for op in ops:
            if op["task"]!=previous:
                break
            if can_share(op):
                changed.append(op)
        if not changed:
            return
        last=changed[0]
        ref=last["ref"]
        if ref in rows.get("unshared",{}):
            return
        state=m.snapshot(self.lead)[0]
        b=io.load(self.lead,state)
        needed=needs(b,previous)
        if not needed or any(x["task"] in needed and x["at"]>=last["ended"]
                             for x in b.data["verification"].get("methods",{}).values()):
            return
        queue=Queue(self.lead,state,self.specs)
        urgent=any(e["urgency"]=="urgent" and e["task"].split(".")[0]==rid and
                   not (e.get("expired") or e.get("reply")) for e in queue.rows(b).values())
        if urgent:
            reason="优先处置本题紧急现场"
        else:
            examples="、".join(x["ref"]+" "+str(x.get("target",""))[:16] for x in changed[:3])
            need(self.unshared and self.unshared[0]==ref and m.text(self.unshared[1]),
                 f"切题前先核 {previous}。若试通请先 assist method 交前提、动作、成功标志。"
                 f"没有可交方法，给本次 explore 加 --unshared {ref} '具体原因'。新动作未发。"
                 f"待核 {','.join(needed)[:74]}，最近变化 {examples}")
            reason=self.unshared[1].strip()
        rows.setdefault("unshared",{})[ref]=dict(task=previous,next=rid,reason=reason,
                                                  urgent=urgent,at=m.now(),conditions=list(needed))

    def sending(self,ref):
        self.check_context()
        with ws.edit(self.lead,self.original,"exploration",live=True) as rows:
            op=rows["ops"][ref]
            need(rows["pending"]==ref and op["status"]=="permitted" and
                 m.evidence(self.root,op["before"],self.state)==op["before_sha"],"专机许可已失效")
            op.update(status="uncertain",issued=m.now())

    def complete(self,ref,after,verdict,*,valid=True,reason=None,gesture=None):
        with ws.edit(self.lead,self.original,"exploration") as rows:
            op=rows["ops"][ref]
            if gesture:
                op["gesture"]=gesture
            if op["status"]=="permitted":
                op["status"]="not_sent"
                rows["pending"]=None
            elif valid and after and after!=op["before"]:
                self.check_context()
                op.update(after=after,after_sha=m.evidence(self.root,after,self.state),status="observed",
                          effect=verdict)
                rows["pending"]=None
            op.update(reason=reason,ended=m.now())

    def media(self,events):
        hashes={}
        with ws.edit(self.lead,self.original,"exploration") as rows:
            for ref,files in events.items():
                item=rows["ops"][ref]
                item["media"]=files
                if files.get("video") and not files.get("error"):
                    for name in (files["video"],files["capture"]):
                        if name not in hashes:
                            hashes[name]=m.evidence(self.root,name,self.state)
                    item["sample_hashes"]={name:hashes[name] for name in (files["video"],files["capture"])}

    def frames(self,ref,seconds):
        """The sample never enters the lead's audit packet or evidence inventory."""
        from review_audit import decode
        from review_lane import covers
        from review_origin import receipt
        op=ws.read(self.lead,self.original,"exploration").get("ops",{}).get(ref,{})
        media=op.get("media",{})
        video,capture=media.get("video"),media.get("capture")
        hashes=op.get("sample_hashes",{})
        need(op.get("status")=="observed" and op.get("serial")==self.state["serial"] and
             video and capture and set(hashes)=={video,capture} and
             all(m.evidence(self.root,name,self.state)==h for name,h in hashes.items()),
             "找不到本机本次操作的原片或回执已变化")
        source=self.root/video
        info=m.read(self.root/capture,hashes[capture])
        need(source.with_name("capture.json")==self.root/capture and receipt(self.root,self.state,video) and
             info.get("ready") and info.get("decoded") and permitted_media(info) and info["audio"] is False
             and ref in info["operations"] and covers(info,*info["start_window"],op["issued"]),
             "专机原片未覆盖该动作")
        self.check_context()
        result=decode(source,hashes[video],seconds,self.root)
        self.check_context()
        return dict(result,sample_op=ref,use="仅作专机试路核对，不能替代主评原件")


def can_share(op):
    return (op.get("status")=="observed" and op.get("after_sha")!=op.get("before_sha")
            and op.get("effect") in ("observed","sent"))


def needs(board,rid):
    v=board.data["verification"]
    return {k:t["quote"] for k,t in board.tasks.items() if rid in t["ids"] and k in v["open"]
            and k not in v["audit_due"].values() and not t.get("accepted")}


def share_prompt(root,state,specs,rid,result):
    """Only the explorer can judge whether the observed change is a useful route."""
    if not result.get("attempts") or state.get("closed") or state.get("halt"):
        return
    rows=ws.read(root,state,"exploration").get("ops",{})
    candidates=[]
    for step in result["attempts"]:
        ref=step.get("operation")
        op=rows.get(ref,{})
        if op.get("task")==rid and can_share(op):
            candidates.append(ref)
    if not candidates:
        return
    board=io.load(root,state)
    needed=needs(board,rid)
    if needed:
        result["share"]=dict(needs=needed,ops=candidates[-3:],
             next="核前后原件。试通即 assist method --input - 交接，勿把偶然前序当成必要条件。"
                  f"切题时无新方法可加 --unshared {candidates[-1]} '原因'。")


def method(root,state,specs,thread,item):
    contact=Queue(root,state,specs).contact(thread)
    ws.active(root,state)
    board=io.load(root,state)
    key=item["task"]
    required={"task","op","premise","steps","success","expires"}
    need(set(item)==required and all(m.text(x) for x in item.values()) and key in board.tasks,
         "需条件、专机操作、适用前提、最短方法、成功标志和失效条件")
    data=ws.read(root,state,"exploration")
    op=data.get("ops",{}).get(item["op"])
    need(op and op["status"]=="observed" and op["serial"]==contact.get("assistantSerial")!=state["serial"]
         and op["control"]==board.data["control"] and op["epoch"]==board.epoch
         and op["task"]==board.tasks[key]["ids"][0] and op["effect"] not in ("failed","mismatch","blocked")
         and op["before_sha"]!=op["after_sha"],"须给本题专机的已读回且有变化的真实操作")
    materials={}
    for phase in ("before","after"):
        name="samples/"+op[phase]
        _,h=ws.material(root,state,name)
        need(h==op[phase+"_sha"],"专机原件变化")
        materials[name]=h
    ref=digest([scope(state),thread,item,materials])[:24]
    with ws.edit(root,state,"methods",live=True) as rows:
        rows.setdefault(ref,dict(item,thread=thread,version=ref,epoch=board.epoch,control=op["control"],
                                  target=op.get("target"),action_type=op.get("method"),serial=op["serial"],
                                  condition=board.tasks[key].get("condition"),at=m.now(),evidence=materials))
    return dict(ref=ref,task=key,transmitted=True)


def current_methods(root,state,b):
    v=b.data["verification"]
    v["methods"]={}
    for ref,row in ws.read(root,state,"methods").items():
        key=row["task"]
        if (row["epoch"]!=b.epoch or row["control"]!=b.data["control"] or key not in b.tasks or
            row["condition"] and row["condition"]!=b.tasks[key].get("condition")):
            continue
        try:
            if any(ws.material(root,state,name)[1]!=h for name,h in row["evidence"].items()):
                continue
        except (ValueError,OSError):
            continue
        applied=v["routes"].get(ref,{})
        try:
            if any(m.evidence(root,f,state)!=sha for f,sha in applied.get("basis",{}).items()):
                applied={}
        except (ValueError,OSError):
            applied={}
        v["methods"][ref]=dict(row,**applied)
        if applied.get("decision")=="decline":
            continue
        if key in v["open"]:
            v["open"][key]+=" · 专机路径 "+row["steps"]+"，核对 "+row["success"]
        elif b.tasks[key].get("accepted") and v["claims"][key]["record"]["outcome"] in ("limited","blocked","exempt"):
            v["open"][key]="有可用的专机路径 "+row["steps"]+"，需本机核对或说明具体不适用原因"
        elif b.tasks[key].get("accepted"):
            claim=v["claims"][key]
            ops=[b.data["ops"][name] for name in claim["evidence"]["operations"]]
            if ops:
                # A resolved condition alone says nothing about whether a suggestion was used.
                report=v["methods"][ref]
                report["outcome"]=claim["record"]["outcome"]
                earlier=all(op.get("issued") and op["issued"]<row["at"] for op in ops)
                report["action"]="independent" if earlier else "unattributed"
                usable=linked_operations(row,ops)
                if claim["record"].get("method")==ref and usable:
                    report["action"]=report["outcome"]
                    report["issued"]=[op["issued"] for op in usable]


def linked_operations(row,ops):
    """Require delivery before the associated lead action, with an actual read-back of this target."""
    def same_action(op):
        target=row.get("target")
        if row.get("action_type") and row["action_type"]!=op.get("method"):
            return False
        if not target or op.get("target")==target:
            return True
        # act uses a hashed reference, script uses a selector. Only accept an exact identity.
        selector=target if target.startswith(("id:","desc:","text:")) else "text:"+target
        return op.get("method")=="tap" and selector in op.get("effects",[])
    return [op for op in ops if op.get("status")=="observed" and op.get("issued",0)>=row["at"]
            and row["version"] in op.get("available_methods",[]) and op.get("epoch")==row["epoch"]
            and same_action(op)]


def relevant(b,rid):
    v=b.data.get("verification",{})
    return {ref:row for ref,row in v.get("methods",{}).items()
            if row["task"] in v["open"] and rid in b.tasks[row["task"]]["ids"]
            and row.get("decision")!="decline"}


def readback(root,state,specs,thread,record):
    bridge=Explorer(root,state,specs,thread)
    bridge.check_context()
    with ws.edit(root,state,"exploration",live=True) as rows:
        ref=record["op"]
        op=rows["ops"][ref]
        need(op.get("method")!="launch","启动须用 assist launch adb --check 只读核实")
        scene=rows.get("scene",{})
        result=record.get("result")
        need(rows.get("pending")==ref and op["status"] in ("uncertain","permitted") and
             op["epoch"]==bridge.epoch and op["control"]==bridge.control and
             op["serial"]==scene.get("serial")==bridge.state["serial"] and
             scene.get("epoch")==bridge.epoch and scene["at"]>op.get("issued",op["at"]) and
             scene["tree"]==record["after"]!=op["before"] and
             m.evidence(bridge.root,scene["tree"],bridge.state)==scene["sha"] and
             result in ("confirmed","safe_retry","counterexample") and m.text(record.get("basis")),
             "需专机本次未决之后的最新读回和实际反馈")
        sent=bool(op.get("issued"))
        need(sent or result=="safe_retry","未发出的许可不能记作已生效")
        op.update(resolution=result,basis=record["basis"],ended=m.now(),after=scene["tree"],after_sha=scene["sha"],
                  effect="observed" if result=="confirmed" else "mismatch",status="observed" if sent else "not_sent")
        rows["pending"]=None
    return dict(op=ref,resolution=result,after=scene["tree"])

def handle(b,root,state,payload):
    from review_verification import refresh
    from review_flow_evidence import Proofs
    v=b.data["verification"]
    ref=payload["ref"]
    need(ref in v["methods"] and payload.get("decision")=="decline" and
         all(m.text(payload.get(k)) for k in ("reason","premise","instead")),
         "说明本机前提、不适用的具体差异和替代办法，实际采纳由本机操作判断")
    key=v["methods"][ref]["task"]
    files=Proofs(b,root,state).files(payload.get("evidence",[]),gate=b.tasks[key]["gate"])
    v["routes"][ref]=dict(decision="decline",reason=payload["reason"],premise=payload["premise"],
                          instead=payload["instead"],basis=files,handled=m.now())
    b.history("declined_method",task=key,ref=ref,reason=payload["reason"])
    refresh(b,root,state)
    return dict(task=key,ref=ref,pending=key in v["open"])


def supplement(root,state,specs,thread,item):
    from review_verification import enabled
    from review_requirements import checked
    Queue(root,state,specs).thread(thread)
    ws.active(root,state)
    need(enabled(state) and set(item)=={"id","condition","test","premise"} and
         all(m.text(item.get(k)) for k in ("test","premise")),"列原句、遗漏前提和区分方法")
    board=io.load(root,state)
    v=board.data["verification"]
    rid=item["id"]
    baseline=[t["condition"] for t in board.tasks.values() if rid==t["ids"][0] and t.get("condition")]
    need(baseline and item["condition"].get("tier") in (2,3),"先有独立条件，再补缺口")
    checked(v["source"],dict(reader="现场补充",rubric=state["rubric_sha"],items={rid:baseline+[item["condition"]]}))
    ref=digest([scope(state),thread,item])[:24]
    with ws.edit(root,state,"supplements",live=True) as rows:
        rows.setdefault(ref,dict(item=item,thread=thread,at=m.now()))
    return dict(ref=ref,task=rid)
