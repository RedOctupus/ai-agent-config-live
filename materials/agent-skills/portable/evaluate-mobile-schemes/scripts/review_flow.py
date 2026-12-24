"""Scene scheduler for one round. No device I/O, no scoring and no product rules."""
from copy import deepcopy

from mobile_review import hard, need, text
from review_objections import digest
from review_requirements import strings


def material_id(hashes):
    """Compare the complete set, independent of name, order and duplicate files."""
    return digest(sorted(set(hashes)))


TRANSITIONS = {
    "pending": {"preparing","exploring","testing"},
    "preparing": {"exploring","testing","waiting","blocked"},
    "exploring": {"testing","checking","waiting","preparing","blocked"},
    "testing": {"checking","waiting","exploring","preparing","blocked"},
    "waiting": {"preparing","blocked"},
    "checking": {"done","gap"},
    "gap": {"preparing","exploring","testing","checking","blocked"},
    "blocked": {"preparing"},
    "done": {"checking"},
}
DEFER_REASONS = {"external","conflict","prerequisite","permission","counterexample"}
EXCEPTION_REASONS = DEFER_REASONS | {"equivalent","not_repeatable","unstable"}
PRIORITIES = ("保留即将失去的现场","就地验证三档","尚缺初判依据","补三档前提","低把握探索")


def input_gaps(value,focused):
    return [s for s,missing in (("已有内容",bool(value)),("未聚焦",focused is not True)) if missing]


def overlaps(a,b):
    return bool(a and b and ("*" in a or "*" in b or set(a).intersection(b)))


def decision(reason="",level="conditional",**more):
    return dict(level=level,reason=reason,**more)


def exception_ok(row):
    return (isinstance(row,dict) and row.get("reason") in EXCEPTION_REASONS
            and text(row.get("why")) and text(row.get("resume"))
            and strings(row.get("evidence")) and bool(row["evidence"]))


def check_graph(tasks):
    seen=set()
    todo=set()

    def visit(k):
        need(k in tasks,f"缺少依赖 {k}")
        need(k not in todo,f"依赖成环 {k}，拆分辨别动作后再试")
        if k in seen:
            return
        todo.add(k)
        for dep in tasks[k]["after"]:
            visit(dep)
        todo.remove(k)
        seen.add(k)
    for key in tasks:
        visit(key)


def task(rid,goal,level,*,gate=False,rounds=1,**attrs):
    return dict(ids=[rid],goal=goal,level=level,gate=gate,rounds=rounds,
                after=[],locks=[],status="pending",**attrs)


class Board:
    def __init__(self,data):
        self.data=data
        self.tasks=data["tasks"]

    @classmethod
    def new(cls,specs,plan):
        tasks={}
        for rid,row in specs.items():
            anchors=row.get("anchors",{})
            tasks[rid]=task(rid,row["rubric"],2,gate=hard(row),quote=anchors.get("2"))
            if anchors.get("3"):
                policy=plan.get(rid,{})
                tasks[rid+".3"]=task(rid,anchors["3"],3,gate=hard(row),quote=anchors["3"],
                                     strategy=policy.get("method"),rounds=policy.get("rounds",1))
        return cls(dict(tasks=tasks,epoch=0,revision=0,focus=None,grades={},deferred={},
                        events={},failures={},facts={},observations={},attempts={},ops={},
                        receipts={},pending=None,samples={},readings={},applications={},
                        scene={},advice={},history=[],changes=[],batch={},notices={}))

    @property
    def epoch(self):
        return self.data["epoch"]

    def history(self,kind,**info):
        self.data["history"].append(dict(kind=kind,epoch=self.epoch,**info))

    def plan(self,changes):
        need(isinstance(changes,dict) and changes,"请给依赖或共享取证任务")
        tasks=deepcopy(self.tasks)
        for key,fields in changes.items():
            need(isinstance(fields,dict) and fields.keys()<={"after","ids","strategy","expensive","uses"},
                 "只可调整路径与依赖，不能改动量表")
            need(key in tasks,"未知任务")
            for name in ("after","ids","uses"):
                if name in fields:
                    need(strings(fields[name]),f"{name} 需列表")
            if "ids" in fields:
                need(set(tasks[key]["ids"])<=set(fields["ids"])<=set(tasks) and
                     all(tasks[r]["level"]==2 and tasks[r]["gate"]==tasks[key]["gate"]
                         for r in fields["ids"]),"共享取证须保留原题，不能跨越硬门槛")
                # Sharing a capture must not reassign the task to the first extra question.
                owner=tasks[key]["ids"][0]
                fields=dict(fields,ids=[owner]+[rid for rid in fields["ids"] if rid!=owner])
            need("expensive" not in fields or type(fields["expensive"]) is bool,"探索成本需布尔值")
            need("strategy" not in fields or text(fields["strategy"]),"需给出替代策略")
            tasks[key].update(fields)
            if "after" in fields:
                tasks[key]["after"]=list(dict.fromkeys(tasks[key].get("required",[])+fields["after"]))
        check_graph(tasks)
        self.tasks.update(tasks)
        self.history("plan",changes=changes)

    def apply(self,reading):
        """Attach a late independent reading without retiring open locks or inventing answers."""
        tasks=deepcopy(self.tasks)
        prior=self.data["readings"].get("approved",{})
        need(all(reading["approved"].get(k)==v for k,v in prior.items()),
             "复核与本轮已采用的条件不一致，保留原件和分歧，交主会话核实")
        for rid,conditions in reading["approved"].items():
            if rid in prior:
                continue
            # Lower anchors are retained for judging, never scheduled as mandatory failures.
            active=[c for c in conditions if c["tier"]>=2]
            groups={2:[],3:[]}
            for c in active:
                groups[c["tier"]].append(c)
            lookup={}
            whole={}
            for level,items in groups.items():
                parent=rid if level==2 else rid+".3"
                base=tasks[parent]
                first=items[0]
                # The existing put contract can still cover the one original, unsplit anchor.
                whole[level]=(len(items)==1 and first["quote"]==base.get("quote") and
                    first.get("field","anchors")=="anchors" and first.get("rounds",1)<=base["rounds"] and
                    not any(first.get(k) for k in ("requires","alternative","when","exception")))
                keep_prior=not whole[level] and (base["status"]=="done" or base.get("proofs")
                                                or base.get("via")=="put")
                for i,c in enumerate(items):
                    lookup[c["key"]]=(parent if not i and not keep_prior else
                                      rid+"."+str(level)+"."+c["key"])
            for c in active:
                key=lookup[c["key"]]
                level=c["tier"]
                base=tasks[rid if level==2 else rid+".3"]
                new=tasks.get(key) or task(rid,c["goal"],level,gate=base["gate"],strategy=base.get("strategy"))
                new.update(goal=c["goal"],quote=c["quote"],condition=c,whole_anchor=whole[level],
                           rounds=c.get("rounds",base["rounds"] if len(groups[level])==1 else 1))
                new["required"]=[lookup[x] for x in c.get("requires",[])]
                new["after"]=list(dict.fromkeys(new["required"]+tasks.get(key,{}).get("after",[])))
                if c.get("alternative"):
                    new["alternatives"]=[lookup[item["key"]] for item in groups[level] if
                                         item.get("alternative")==c["alternative"] and item!=c]
                tasks[key]=new
        check_graph(tasks)
        self.tasks.update(tasks)
        self.data["readings"]=reading

    def move(self,key,status,**why):
        t=self.tasks[key]
        src=t["status"]
        need(status in TRANSITIONS[src], f"{src} 不能直达 {status}")
        if status=="blocked":
            need(text(why.get("reason")) and why.get("evidence"),"受阻需已核限制及原件")
            t["blocker"]=deepcopy(why)
        if status=="waiting":
            need(why.get("wait"),"等待需事件和对象")
        if status=="checking":
            need(why.get("proofs") or why.get("conflict"),"缺拟引原件")
        if status=="done":
            need(why.get("answer") and why.get("verified"),"必须由主评核对已有材料并回答条件")
        if src=="blocked":
            need(why.get("changed"),"恢复需新前提")
            t.pop("blocker",None)
        t["status"]=status
        self.history("transition",task=key,previous=src,status=status,details=why)

    def scene(self,key,**info):
        t=self.tasks[key]
        need(not info.keys()-{"locks","window","onsite","next_step","unclear","basis","uses","expensive"},
             "未知现场字段")
        for field in ("locks","uses"):
            need(field not in info or strings(info[field]),"保护对象需列表")
        for field in ("window","onsite","unclear","expensive"):
            need(field not in info or type(info[field]) is bool,"现场标记需布尔值")
        need("next_step" not in info or text(info["next_step"]),"下一动作不能为空")
        need(not t.get("wait") and t["status"]!="done","等待或已完成的现场不可覆盖")
        need(not t.get("window") or (info.get("window",True) and
             set(t["locks"])<=set(info.get("locks",t["locks"]))),"先核对、保留或说明离开原因")
        t.update(info)
        self.history("scene",task=key,details=info)

    def defer(self,key,*,reason,missing,resume,evidence):
        need(reason in DEFER_REASONS and exception_ok(dict(reason=reason,why=missing,resume=resume,evidence=evidence)),
             "转场须说明客观缺口、恢复点和原件")
        t=self.tasks[key]
        need(not t.get("wait") and t["status"]!="done","不可解除等待锁")
        self.data["deferred"][key]=dict(reason=reason,missing=missing,resume=resume,
                                         evidence=evidence,epoch=self.epoch)
        t.update(window=False,onsite=False,locks=[])
        self.history("defer",task=key,details=self.data["deferred"][key])

    def wait(self,key,target,event,locks):
        need(text(target) and text(event) and strings(locks) and locks,"缺异步对象、事件或保护锁")
        t=self.tasks[key]
        wait=dict(target=target,event=event,epoch=self.epoch)
        if t["status"] in ("pending","gap"):
            self.move(key,"preparing",target=target)
        self.move(key,"waiting",wait=wait)
        t.update(wait=wait,wait_started=self.data.get("now"),prior_locks=t["locks"],
                 locks=sorted(set(t["locks"]+locks)))

    def wake(self,key,target,event,epoch,*,actual=None,evidence=None):
        t=self.tasks[key]
        need(t.get("wait")==dict(target=target,event=event,epoch=epoch) and epoch==self.epoch,
             "事件、对象或现场已变，先核实")
        need(actual is None or (text(actual) and evidence),"等待遇到意外结果时，请给当前对象的新原件")
        self.move(key,"preparing",event=actual or event)
        t.pop("wait")
        t.pop("wait_started",None)
        t["locks"]=t.pop("prior_locks",t["locks"] if t.get("window") else [])
        if actual and actual!=event:
            t["next_step"]=f"等待中断，{actual}。先核原因与当前对象，勿自动重试"
        self.history("wake",task=key,target=target,expected=event,actual=actual or event,evidence=evidence)
        self.data["focus"]=key

    def grade(self,rid,tier,confirmed=False):
        # The grade is always supplied by mobile_review. Never infer it from task progress.
        self.data["grades"][rid]=dict(tier=tier,status="confirmed" if confirmed else "open")
        self.history("grade",rid=rid,tier=tier,confirmed=confirmed)

    def blocker(self,key,reason,files,*,resume=None,premise=None):
        stamp=material_id(files.values())
        first=self.data.setdefault("block_sources",{}).setdefault(stamp,dict(task=key,epoch=self.epoch))
        record=dict(reason=reason,evidence=list(files),material=stamp,epoch=first["epoch"])
        if resume:
            record["resume"]=resume
        if self.tasks[first["task"]]["ids"][0]!=self.tasks[key]["ids"][0]:
            record["shared"]=first["task"]
        previous=self.tasks[key].get("blocker",{})
        if previous.get("material")==stamp and previous["reason"]==reason and previous.get("premise"):
            record.update(epoch=previous["epoch"],premise=previous["premise"])
        if premise is not None:
            need(text(premise),"请说明本题仍适用的前提")
            record.update(premise=premise,epoch=self.epoch)
        return record

    def block_review(self,key):
        t=self.tasks[key]
        if t["status"]!="blocked":
            return None
        record=t["blocker"]
        if record.get("epoch",self.epoch)!=self.epoch:
            why="现场已变"
        elif record.get("shared") and not record.get("premise"):
            why="与 "+record["shared"]+" 复用整组受阻原件"
        else:
            return None
        return f"{key} {why}。同条件用 flow block 补 premise，条件变了用 flow restore 做最小验证。"

    def protected(self):
        return {k:t for k,t in self.tasks.items() if t["status"]!="done" and
                (t["locks"] or t.get("window") or t.get("onsite") and t["level"]==3)}

    def answered(self,key):
        """Allow an explicitly equivalent success, without claiming we tried its siblings."""
        t=self.tasks[key]
        if t["status"]=="done" or t.get("not_applicable",{}).get("epoch")==self.epoch:
            return True
        if (t.get("wait") or t.get("locks") or t.get("window") or
                key in self.data.get("verification",{}).get("claims",{}) or
                (t.get("onsite") and t["level"]==3)):
            return False
        if self.data.get("verification"):
            from review_verification import accepted
            return any(accepted(self,k,"verified") for k in t.get("alternatives",[]))
        return any(self.tasks[k]["status"]=="done" and not self.tasks[k].get("counterexample")
                   for k in t.get("alternatives",[]))

    def protection(self,key):
        task=self.tasks[key]
        wait=task.get("wait")
        msg=(f"等待 {wait['target']} {wait['event']}" if wait else task.get("next_step")
             or "先保存基线并做一次能区分结果的验证")
        return f"保护 {key}，{msg}"

    def next(self,*,gates=None):
        protected=self.protected()
        audits=set(self.data.get("verification",{}).get("audit_due",{}).values())
        eligible=[]
        for i,(key,t) in enumerate(self.tasks.items()):
            if gates and t["ids"][0] not in gates:
                continue
            if key in audits and key not in protected:
                continue
            if (self.answered(key) or t["status"] in ("blocked","waiting") or key in self.data["deferred"] or
                    t.get("suspended") or any(not self.answered(d) for d in t["after"])):
                continue
            if any(overlaps(t.get("uses",[]),other["locks"]) for k,other in protected.items() if k!=key):
                continue
            rank=(0 if t.get("window") else 1 if t.get("onsite") and t["level"]==3 else
                  4 if t.get("expensive") else 3 if t["level"]==3 else 2)
            unlock=sum(1 for x in self.tasks.values() if key in x["after"] and x["status"]!="done")
            from review_priorities import priority
            eligible.append((priority(self,key,rank),key not in protected,key!=self.data["focus"],-unlock,i,rank,key))
        if not eligible:
            if audits:
                return dict(task=None,goal="原助手核当版原件，保留现场，先处理其他缺口",reason="等待独立核查")
            return dict(task=None,goal="核实等待事件、外部前提或交当版",reason="暂无可执行项")
        *_,rank,key=min(eligible)
        t=self.tasks[key]
        p=self.data.get("paths",{}).get(key)
        if p and rank>=2:
            return dict(task=key,goal=p["difference"],reason="优先验证单位时间内最可能改判的事实",
                        next_step=p["step"])
        return dict(task=key,goal=t["goal"],reason=PRIORITIES[rank],
                    next_step=("先辨认对象与可能丢失的前提" if t.get("unclear") else
                               t.get("next_step") or t.get("strategy") or "结合画面与树核实可辨别结果"))

    def policy(self,key,*,effects=(),leave=False,mode="single",exception=None,probe=False,
               ambiguous=False,conflict=False,unfamiliar=False,occluded=False,visual=False,
               target=None,method=None,premise=None,calibrated=False,**other):
        need(key in self.tasks and strings(list(effects)), "未知任务或受影响对象")
        t=self.tasks[key]
        if any((ambiguous,conflict,unfamiliar,occluded,visual,t.get("unclear"))):
            if not (probe and not effects and not leave and mode=="single"):
                return decision("定位有歧义，先看画面和树，或仅做安全探测")
        for k,p in self.protected().items():
            if overlaps(effects,p["locks"]) or leave and (p.get("window") or p.get("onsite")):
                return decision(self.protection(k),protect=k)
        if t["status"]=="blocked" or t.get("wait") or key in self.data["deferred"]:
            return decision("等待恢复事件或新前提")
        if any(not self.answered(d) for d in t["after"]):
            return decision("依赖尚未核实")
        if mode=="batch" and not calibrated:
            return decision("先在主评本机验证首例、每轮变化和安全停点")
        if mode=="single" and calibrated and not exception_ok(exception):
            return decision("本题已有可复用首例，使用批量或说明本次不适用依据")
        f=self.data["failures"].get(digest([key,target,premise,self.epoch]))
        if f and (f["suspended"] or f["counts"].get(method,0)>=2):
            return decision("同法无新增信息，请换路或求助。新前提到达后恢复")
        return decision(level="allow")

    def event(self,key,kind,problem,*,source="auto",urgency="normal",context=None,obstacle=None):
        need(key in self.tasks and text(problem) and urgency in ("urgent","important","normal"),"事件缺题号、问题或优先级")
        default=[kind," ".join(problem.split())]
        group=[key,kind] if kind=="estimate" else [key,obstacle or default,self.epoch]
        ref=digest([self.data.get("scope"),group])[:24]
        e=self.data["events"].setdefault(ref,dict(ref=ref,task=key,kind=kind,epoch=self.epoch,
            urgency=urgency,problem=problem,contexts=[],sources=[],created=self.data.get("now")))
        for field,value in (("contexts",context),("sources",source)):
            if value and value not in e[field]:
                e[field].append(value)
        if urgency=="urgent" or urgency=="important" and e["urgency"]=="normal":
            e["urgency"]=urgency
        return ref

    def attempt(self,key,target,method,premise,*,outcome,basis=None,observations=None):
        need(outcome in ("step","waiting","progress","empty"),"未知尝试结果")
        if outcome in ("step","waiting"):
            return {}
        need(all(map(text,(target,method,premise))),"需对象、方法和前提")
        k=digest([key,target,premise,self.epoch])
        failures=self.data["failures"]
        t=self.tasks[key]
        if outcome=="progress":
            need(text(basis),"需说明可核实的变化")
            t.pop("suspended",None)
            failures.pop(k,None)
            if t["status"] in ("pending","preparing","gap","testing"):
                self.move(key,"exploring",basis=basis)
            self.history("progress",task=key,basis=basis)
            return {}
        f=failures.setdefault(k,dict(task=key,target=target,premise=premise,epoch=self.epoch,
                                     counts={},count=0,suspended=False))
        count=f["counts"][method]=f["counts"].get(method,0)+1
        f["count"]+=1
        if f.get("change") and f["change"]!=method:
            f["suspended"]=t["suspended"]=True
        if count>=2:
            f["change"]=method
        if f.get("change"):
            self.event(key,"stalled","尝试没有新增信息，请给出可区分结果的新方法",urgency="important",
                       context=dict(deepcopy(f),**(observations or {})),obstacle=k)
        self.history("attempt",task=key,method=method,result=outcome,count=count)
        return f

    def invalidate(self,reason):
        """Drop live premises without erasing the evidence or resending a pending operation."""
        need(reason in ("restart","reinstall","source","external","handoff","data","resume"),
             "请给出现场变化类型")
        self.data["epoch"]+=1
        self.data["batch"].clear()
        self.data["scene"].clear()
        if reason!="restart":
            self.data["samples"].clear()
        for key,t in self.tasks.items():
            if t.get("wait"):
                self.move(key,"preparing",changed=reason)
                t.pop("wait")
                t.pop("wait_started",None)
                t.pop("prior_locks",None)
            if t.get("window") or t.get("onsite") or t["locks"]:
                t["recheck"]=reason
            t.update(window=False,onsite=False,locks=[])
            t.pop("suspended",None)
        self.history("invalidate",reason=reason)
