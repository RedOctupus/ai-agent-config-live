"""Keep an observation separate from a claim, a tested condition, and a grade."""
import math
from pathlib import Path

import mobile_review as m
import review_origin as origin
import review_visual as visual
from review_objections import digest
from review_requirements import strings

need=m.need
FIELDS={"subject","action","effect","series","form","interval","same_capture"}
LEVELS={"hypothesis","observed","verified"}


def form(name,root=None,state=None):
    if name.startswith("source/"):
        return "source"
    suffix=Path(name).suffix.lower()
    if suffix in visual.MOVIES:
        return "video"
    if suffix in visual.STILLS:
        return "image"
    if root is not None and suffix in (".json",".xml",".uitree"):
        from review_targets import Layout,LIMIT
        path=root/name
        try:
            if path.stat().st_size<=LIMIT and Layout(path.read_text(encoding="utf-8-sig"),state["pkg"]).nodes:
                return "tree"
        except (OSError,ValueError):
            pass
    return "file"


def duration(root,state,name,sha):
    from review_frames import lookup
    path=(root/name).parent/"capture.json"
    if path.is_file() and path.resolve()==path:
        data=m.read(path)
        if data.get("video")==name:
            return data.get("duration")
    return (lookup(root,state,name,sha) or {}).get("duration")


def span(root,name,kind,interval):
    """Local time narrows possible matches. It cannot prove what the image shows."""
    path=root/name
    receipt=path.parent/"capture.json"
    if receipt.is_file() and receipt.resolve()==receipt:
        raw=m.read(receipt)
        at=raw.get("started")
        if raw.get(kind)==name and isinstance(at,(float,int)):
            if kind=="video" and (interval or raw.get("duration")):
                lo,hi=interval or [0,raw["duration"]]
                return [at+lo,at+hi]
            if kind=="image" and raw.get("frame_window"):
                return raw["frame_window"]
            if kind=="tree" and raw.get("tree_started") and raw.get("tree_at"):
                return [raw["tree_started"],raw["tree_at"]]
            if kind in ("image","tree") and raw.get("ended"):
                return [at,raw["ended"]]
    if kind in ("image","tree"):
        stamp=path.stat().st_mtime
        return [stamp,stamp]
    return None


class Proofs:
    def __init__(self,board,root,state):
        self.board=board
        self.d=board.data
        self.facts=self.d["facts"]
        self.root,self.state=root,state

    def files(self,names,*,interval=None,gate=False,external=None):
        need(strings(names) and names,"缺原件")
        hashes={}
        for name in names:
            sha=m.evidence(self.root,name,self.state)
            origin.check(self.root,self.state,name,gate,external)
            need(not origin.capture_receipt(self.root,{},name),"采集回执不是业务变化原件")
            hashes[name]=sha
            if interval is not None:
                need(form(name)=="video" and len(names)==1 and isinstance(interval,list) and len(interval)==2
                     and all(type(x) in (int,float) and math.isfinite(x) for x in interval)
                     and 0<=interval[0]<interval[1],"片段须给一份录像及起止秒数")
                seconds=duration(self.root,self.state,name,sha)
                need(seconds and interval[1]<=seconds,"片段越界或时长未核，先查录屏回执或 frames")
        return hashes

    def current(self,ref):
        f=self.facts[ref]
        return (f["epoch"]==self.board.epoch and not f.get("conflict") and f["level"]=="verified"
                and f["delivery"]=="observed" and self.intact(f)
                and all(self.current(parent) for parent in f["depends"]))

    def intact(self,f):
        try:
            return (all(m.evidence(self.root,k,self.state)==h for k,h in f["files"].items())
                    and all(origin.receipt(self.root,self.state,k,record)
                            for k,record in f.get("receipts",{}).items()))
        except (ValueError,OSError,KeyError,TypeError):
            return False

    def backed(self,ref):
        f=self.facts[ref]
        return (not f.get("conflict") and self.intact(f) and f["level"]=="verified" and
                f["delivery"]=="observed" and all(self.backed(k) for k in f["depends"]))

    def add(self,task,files,subject,action,effect,*,level="observed",series=None,interval=None,
            depends=(),delivery="observed",op=None,external=None):
        need(task in self.board.tasks and level in LEVELS and
             all(map(m.text,(subject,action,effect))),"需条件、对象、动作、观测和可信程度")
        need(delivery in ("not_sent","unknown","observed"),"发令状态未知")
        need(series is None or m.text(series),"采集批次需为单一名称")
        need(isinstance(depends,(list,tuple)) and all(k in self.facts for k in depends),"依赖事实不存在")
        if op:
            record=self.d["ops"].get(op)
            need(record and record["epoch"]==self.board.epoch and record.get("status")=="observed"
                 and record.get("after") in files,"只可关联本次已读回的操作与原件")
        if level=="verified":
            need(all(self.current(k) for k in depends),"依赖已失效或尚未核实")
        hashes=self.files(files,interval=interval,gate=self.board.tasks[task]["gate"],external=external)
        if op:
            need(hashes[record["after"]]==record["after_sha"],"操作读回原件已变化")
        kinds={x:form(x,self.root,self.state) for x in files}
        forms=set(kinds.values())
        receipts={x:r for x in files if x.startswith("evidence/") and
                  (r:=origin.receipt(self.root,self.state,x))}
        times={x:span(self.root,x,kind,interval) for x,kind in kinds.items()}
        item=dict(task=task,files=hashes,interval=interval,subject=subject,action=action,
                  effect=effect,level=level,series=series,form=next(iter(forms)) if len(forms)==1 else "mixed",
                  op=op,delivery=delivery,depends=list(depends),epoch=self.board.epoch,
                  times=times,receipts=receipts)
        ref=digest(item)[:20]
        self.facts.setdefault(ref,item)
        return ref

    def cite(self,task,refs,claim,*,answer=None,live=False,counterexample=False):
        need(task in self.board.tasks and isinstance(claim,dict) and claim and claim.keys()<=FIELDS
             and strings(refs) and refs and all(k in self.facts for k in refs),"需明确主张和本单原件")
        need(answer is None or m.text(answer),"请写主评核实的结果")
        need(type(live) is bool and type(counterexample) is bool and
             all(m.text(v) for k,v in claim.items() if k not in ("interval","same_capture")),
             "核对范围须明确，live 和 counterexample 用布尔值")
        if "same_capture" in claim:
            need(claim["same_capture"] is True,"同次核对须明确为 true")
        if "interval" in claim:
            v=claim["interval"]
            need(isinstance(v,list) and len(v)==2 and all(type(x) in (float,int) and math.isfinite(x)
                 for x in v) and 0<=v[0]<v[1],"核对片段需给起止秒数")
        t=self.board.tasks[task]
        wrong,unknown=set(),set()
        counted=set()
        used=set()
        spans=[]
        for ref in refs:
            f=self.facts[ref]
            if not all(self.backed(k) for k in f["depends"]):
                unknown.add("dependency")
            if not self.intact(f):
                wrong.add("file")
            if f["delivery"]=="not_sent":
                wrong.add("delivery")
            elif f["delivery"]!="observed":
                unknown.add("delivery")
            if f.get("conflict"):
                unknown.add("conflict")
            if f["level"]!="verified":
                unknown.add("level")
            if live and not self.current(ref):
                unknown.add("epoch")
            for k,v in claim.items():
                if k=="same_capture":
                    spans.extend(f.get("times",{}).get(x) for x in f["files"])
                elif f[k] is None:
                    unknown.add(k)
                elif k=="interval":
                    if not (isinstance(v,list) and len(v)==2 and f[k][0]<=v[0]<v[1]<=f[k][1]):
                        wrong.add(k)
                elif f[k]!=v:
                    wrong.add(k)
            # A different caption, output path or receipt for one operation is not a second trial.
            identities=set(f["files"].values())
            if not identities.intersection(used):
                counted.add(f["op"] or digest(sorted(identities)))
                used.update(identities)
        if spans:
            if len(spans)<2 or not all(spans):
                unknown.add("same_capture")
            elif max(a for a,b in spans)>min(b for a,b in spans)+1:
                wrong.add("same_capture")
            elif len({self.facts[r].get("series") for r in refs})>1:
                unknown.add("series")
        fit="mismatch" if wrong else "uncertain" if unknown else "yes"
        rounds=len(counted) if fit=="yes" else 0
        missing=max(0,t["rounds"]-rounds) if not counterexample else int(not rounds)
        status=dict(task=task,refs=refs,fit=fit,claim=claim,answer=answer,wrong=sorted(wrong),
                    unknown=sorted(unknown),rounds=rounds,missing=missing,counterexample=counterexample,
                    next="换引用或收窄主张" if wrong else "只核相关原件" if unknown else
                    "补缺少的验证轮次" if missing else "适用性核对结束")
        self.d["applications"][digest(status)[:20]]=status
        if answer and fit=="yes" and t["status"]!="done":
            need(all(self.board.answered(k) for k in t["after"]),"待核依赖")
            if t["status"] in ("pending","preparing"):
                self.board.move(task,"exploring")
            if t["status"]!="checking":
                self.board.move(task,"checking",proofs=refs)
            if missing:
                self.board.move(task,"gap",missing=missing)
            else:
                self.board.move(task,"done",answer=answer,verified=refs)
                t.update(locks=[],window=False,onsite=False,answer=answer,counterexample=counterexample)
                self.d["deferred"].pop(task,None)
            t["proofs"]=refs
        return status

    def not_applicable(self,task,refs,basis):
        t=self.board.tasks[task]
        condition=t.get("condition",{})
        need((condition.get("when") or condition.get("exception")) and not t.get("wait") and
             t["status"]!="done" and not self.d["pending"],"只处理原量表中的明确条件分支")
        need(m.text(basis) and strings(refs) and refs and
             all(ref in self.facts and self.current(ref) for ref in refs),"需要当前已核前提和不适用的原文依据")
        t["not_applicable"]=dict(epoch=self.board.epoch,refs=refs,basis=basis)
        t.update(window=False,onsite=False,locks=[])
        self.board.history("not_applicable",task=task,details=t["not_applicable"])

    def preserve(self,task,refs,basis):
        """Discharge just the protected opportunity, without answering the whole condition."""
        t=self.board.tasks[task]
        need(task in self.board.protected() and not t.get("wait") and not self.d["pending"],
             "需当前受保护且无等待、未决动作的现场")
        need(m.text(basis) and strings(refs) and refs and all(ref in self.facts and
             self.facts[ref]["task"]==task and self.current(ref) for ref in refs),
             "保留现场要给本条件当前已核实的 flow fact 编号，refs 不能填文件路径")
        t["preserved"]=dict(refs=refs,epoch=self.board.epoch,basis=basis)
        self.board.history("preserved",task=task,details=t["preserved"],locks=t["locks"])
        t.update(locks=[],window=False,onsite=False)
        t.pop("next_step",None)

    def challenge(self,ref,reason):
        need(ref in self.facts and m.text(reason),"缺事实或冲突依据")
        affected={ref}
        for k,row in self.facts.items():  # Dependencies must already exist at insertion.
            if affected.intersection(row["depends"]):
                affected.add(k)
        for k in affected:
            self.facts[k]["conflict"]=reason
        impacted=[]
        for key,t in self.board.tasks.items():
            if affected.intersection(t.get("not_applicable",{}).get("refs",[])):
                t.pop("not_applicable")
                t["recheck"]="不适用的前提被质疑"
            if affected.intersection(t.get("preserved",{}).get("refs",[])):
                t.pop("preserved")
                t["recheck"]="原保护依据被质疑"
            if affected.intersection(t.get("proofs",[])):
                if t["status"]=="done":
                    self.board.move(key,"checking",conflict=reason)
                for rid in t["ids"]:
                    if rid in self.d["grades"]:
                        self.d["grades"][rid]["status"]="review"
                impacted.append(key)
        self.board.history("conflict",refs=sorted(affected),reason=reason,tasks=impacted)
        if impacted:
            self.board.event(self.facts[ref]["task"],"conflict","已采信的事实受到质疑，核对影响和最短复核方法",
                             urgency="important",obstacle="conflict:"+ref,
                             context=dict(ref=ref,reason=reason,tasks=impacted,files=list(self.facts[ref]["files"])))
        return impacted

    def sample(self,chain,name,checks,files):
        need(chain in ("business","official") and m.text(name) and isinstance(checks,dict) and
             checks.keys()<={"responds","readable","discriminates"} and
             all(type(x) is bool for x in checks.values()),"区分官方链和业务样本")
        ready=(checks.get("readable") is True and checks.get("discriminates") is True)
        entry=dict(name=name,checks=checks,ready=ready,files=self.files(files,gate=True),epoch=self.board.epoch)
        self.d["samples"][chain]=entry
        self.board.history("sample",chain=chain,details=entry)
        return entry

    def restore(self):
        ident=self.state.get("identity") or {}
        return dict(serial=self.state["serial"],pkg=self.state["pkg"],artifact=ident.get("sha"),
                    epoch=self.board.epoch,**{k:r["name"] for k,r in self.d["samples"].items()
                    if (k=="official" or r["ready"]) and self.intact(r)})
