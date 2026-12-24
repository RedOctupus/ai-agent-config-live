"""Case-scoped event exchange with the original delegated assistant.

The review process owns R. The listener only reads R and writes A. A single wait ends
with one event or the original deadline. It never sends T3 messages or creates agents.
"""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import fcntl
import os
import time

import mobile_review as m
import review_flow_io as io
import review_task_time as timing
import review_workspace as book
from review_objections import scope

need=m.need
PRIORITY={"urgent":0,"important":1,"normal":2}
HANDOFF="已走通就给前提、最短动作和成功标志，注明环境差异。涉及别题用该题黄色 alert。"


def stopped(root,state,at):
    return bool(state.get("closed") or state.get("halt") or state.get("gate_pending") or
                m.user_controls(root) or m.manual_stop_pending(root) or at>=state["deadline"])


def overdue(root,state,specs,at,b=None):
    if not timing.enabled(state):
        return {}
    data=timing.read(root,state,specs)
    result={}
    for rid,row in data["rows"].items():
        if not row["visits"]:
            continue
        seconds=row["elapsed"]
        if rid==data["active"]:
            seconds+=max(0,timing._end(root,state,at)-data["since"])
        if seconds>row["estimate_s"]:
            if state.get("workflow_release")=="3.3.0":
                from review_priorities import guidance,recent_ops
                b=b or io.load(root,state)
                plan=next((p for k,p in b.data.get("paths",{}).items() if k in b.tasks and
                           b.tasks[k]["ids"][0]==rid and p.get("epoch")==b.epoch and p.get("limit")), {})
                if not guidance(plan,row["estimate_s"],seconds,recent_ops(b,rid))["redirect"]:
                    continue
            result[rid]=row["estimate_s"]
    return result


def add_due(b,rows,at):
    for rid,target in rows.items():
        ref=b.event(rid,"estimate","累计首次超过单题原预估，核有无风险。无风险记下后等待",
                    context={"estimate_s":target})
        item=b.data["events"][ref]
        if not item.get("created"):
            item["created"]=at


RISK_HINT="本题只看主评 lead。clear 的 basis 引 lead.anchor 和观察依据。仍有风险给办法或报 unresolved，专机仅供指路。"


def lead_observation(b,rid,spec,at):
    """Expose operational facts, never a grade, target, business result, or free text."""
    d=b.data
    ops=[(ref,o) for ref,o in d["ops"].items() if rid in o.get("ids",[]) and
         o["epoch"]==b.epoch and o.get("control")==d.get("control")]
    sent=[(ref,o) for ref,o in ops if o.get("issued")]
    last,op=max(sent,key=lambda p:p[1]["issued"],default=("主评未发令",{}))
    waiting=any(r==d.get("pending") and o.get("status")=="uncertain" for r,o in sent)
    risks=[]
    if waiting:
        risks.append("发令待核")
    tasks=[k for k,t in b.tasks.items() if rid in t["ids"]]
    if any(b.tasks[k].get("suspended") for k in tasks):
        risks.append("同一前提连续受阻")
    media=op.get("media") or {}
    if media.get("gap") or media.get("error"):
        from review_visual import media_rules
        rules=media_rules(spec)
        extra=(b.tasks.get(op.get("task"),{}).get("condition") or {}).get("media",[])
        if (any((rules[k] or k in extra) and not media.get(k) for k in ("image","video"))
                or rules["pair"] and not media.get("before_image")
                or rules["either"] and not (media.get("image") or media.get("video"))):
            risks.append("最近操作必采材料有缺口")
    return dict(at=at,epoch=b.epoch,anchor=last,issued=len(sent),
                read_back=sum(o["status"]=="observed" for _,o in sent),
                latest=op.get("status"),unissued=sum(o["status"]=="not_sent" for _,o in ops),
                open=sum(k in d["verification"].get("open",{}) for k in tasks),
                protected=any(b.tasks[k].get("window") for k in tasks),risks=risks)


def lease_path(root):
    return book.home(root)/".waiting.lock"


def listening(root):
    path=lease_path(root)
    if not path.exists():
        return False
    need(path.is_file() and not path.is_symlink(),"助手等候锁异常")
    with path.open("r") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


class Queue:
    def __init__(self,root,state,specs):
        need(state.get("flow"),"本单没有状态机")
        self.root,self.state,self.specs=root,state,specs

    def fresh(self):
        s,_=m.snapshot(self.root)
        need(scope(s)==scope(self.state) and s["start"]==self.state["start"] and
             s["deadline"]==self.state["deadline"],"轮次或时限有变，请从原委托核实")
        return s

    def contact(self,thread=None):
        path=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        need(path.is_file() and path.resolve()==path,"本单无原助手联络回执，待主会话转交")
        contact=m.read(path)
        original=contact.get("threadId")
        need(contact["root"]==str(self.root) and m.text(original) and
             (thread is None or thread==original),"联络回执与原助手不一致")
        previous=book.read(self.root,self.state,"requests").get("recipient")
        need(previous in (None,original),"本单已绑定其他收件人，交主会话核实")
        pinned=io.load(self.root,self.fresh()).data.get("recipient")
        need(pinned in (None,original),"本单原助手定位已变化，禁止重定向")
        return contact

    def thread(self,thread=None):
        return self.contact(thread)["threadId"]

    def tick(self):
        """Called by the existing deadline process, independently of lead activity."""
        s=self.fresh()
        at=m.now()
        if stopped(self.root,s,at):
            return
        exceeded=overdue(self.root,s,self.specs,at)
        if exceeded:
            existing=io.load(self.root,s).data["events"]
            done={e["task"] for e in existing.values() if e["kind"]=="estimate"}
            if set(exceeded)-done:
                with io.edit(self.root,s) as b:
                    if not stopped(self.root,self.fresh(),m.now()):
                        add_due(b,exceeded,at)

    def rows(self,b=None,at=None,*,state=None):
        at=m.now() if at is None else at
        # A single wait may span several put/verify calls. Recompute the audit
        # from the grade snapshot of this tick, never the one at listener start.
        state=state or (self.state if b is not None else self.fresh())
        b=b or io.load(self.root,state)
        # No writes to R on the assistant side. The same deterministic ref is used by both processes.
        events=deepcopy(b.data["events"])
        if not stopped(self.root,state,at):
            from review_flow import Board
            virtual=Board(dict(b.data,events=events,now=at))
            add_due(virtual,overdue(self.root,state,self.specs,at,b),at)
        v=b.data.get("verification",{})
        pending={ref:entry["task"] for ref,entry in v.get("look_due",{}).items()}
        pending.update(v.get("audit_due",{}))
        if v and (pending or "sweep" in v.get("open",{})):
            from review_objections import digest
            ref=digest([b.data["scope"],sorted(pending),v.get("sweep"),b.epoch])[:24]
            events[ref]=dict(ref=ref,kind="audit",task=next(iter(pending.values()),next(iter(b.tasks))),
                             epoch=b.epoch,created=b.data.get("now",at),urgency="important",contexts=[],
                             problem="用 inspect 核本版原件，完成后继续 wait")
        # Until there is a first observation, ordinary lead commentary stays
        # queued behind the original materials. An urgent live scene never waits.
        first=set()
        if v.get("audit_due"):
            observations=book.read(self.root,self.state,"audits")
            first={b.tasks[key]["ids"][0] for ref,key in v["audit_due"].items() if ref not in observations}
        saved=book.read(self.root,self.state,"requests")
        out={}
        for ref in sorted(set(events)|{r for r in saved if r!="recipient"}):
            receipt=saved.get(ref,{})
            item=events.get(ref,receipt.get("event"))
            if not item:
                continue
            details=b.data["advice"].get(ref,{})
            merged=dict(item,**{k:v for k,v in receipt.items() if k!="event"},**details)
            if v and item["kind"]=="estimate" and not merged.get("reply"):
                merged.update(lead=lead_observation(b,item["task"],self.specs[item["task"]],at),hint=RISK_HINT)
            if item["kind"]=="audit" and ref not in events:
                merged["expired"]=True
            if ((item["kind"]!="estimate" or merged.get("accepted")) and
                    merged.get("accepted_epoch",item["epoch"])!=b.epoch):
                merged["expired"]=True
            if (first and item["kind"] not in ("audit","estimate") and
                    not merged.get("delivered") and item["urgency"]!="urgent" and
                    item["task"].split(".")[0] in first):
                merged["after_observation"]=True
            out[ref]=merged
        return out

    def inbox(self):
        """Reading a queue is not a delivery. Free text is available only via a logged receipt."""
        rows=self.rows()
        from review_verification import enabled
        if not enabled(self.state):
            return rows
        for item in rows.values():
            item.pop("receipt",None)
            if not item.get("delivered") and item["kind"] not in ("audit","estimate"):
                item["problem"]="先核原件，随后 wait 取件" if item.get("after_observation") else "wait 取件"
                item["contexts"]=[]
        return rows

    def row(self,ref):
        rows=self.rows()
        need(ref in rows,"未知事件")
        return rows[ref]

    def details(self,b,task=None,*,active=False):
        """Read the decision and its limits without consuming a message or copying routing data."""
        fields=("task","kind","epoch","problem","urgency","created","delivery","delivered","accepted",
                "replied","reply","note","basis","expires","expired","late","ack","ack_at")
        return {ref:{name:item[name] for name in fields if name in item}
                for ref,item in self.rows(b).items() if (not task or item["task"]==task) and
                not (active and (item.get("expired") or item.get("late") or
                                 item.get("reply")=="clear" or item.get("ack")))}

    def available(self,at,*,state=None):
        state=state or self.fresh()
        if stopped(self.root,state,at):
            return []
        rows=self.rows(at=at,state=state)
        return sorted((item for item in rows.values() if not any(item.get(k) for k in
                      ("accepted","expired","reply","after_observation"))),
                      key=lambda e:(PRIORITY[e["urgency"]],bool(e.get("delivered")),e.get("created") or 0,e["ref"]))

    def summary(self,b=None):
        rows=list(self.rows(b).values())
        live=not stopped(self.root,self.fresh(),m.now())
        waiting=listening(self.root) if live else False
        pending=[x for x in rows if not x.get("accepted") and not x.get("expired")]
        unbound=False
        try:
            self.thread()
        except (ValueError,OSError,KeyError):
            unbound=True
        human=[{k:x.get(k) for k in ("ref","task","note","basis","expires","late","expired")}
               for x in rows if x.get("reply")=="human"]
        return dict(events=len(rows),pending=len(pending) if live else 0,waiting=waiting,
                    delivered=sum(bool(x.get("delivered") or x.get("delivery") in
                                       ("started","steered","queued")) for x in rows),
                    accepted=sum(bool(x.get("accepted")) for x in rows),
                    replied=sum(bool(x.get("reply")) for x in rows),
                    clear=sum(x.get("reply")=="clear" for x in rows),
                    human=human,
                    late=sum(bool(x.get("late")) for x in rows),
                    expired=sum(bool(x.get("expired")) or not live and not x.get("reply") for x in rows),
                    route="已停手，不再通知" if not live else "待登记原助手" if unbound else
                          "原助手等候中" if waiting else "无独立等候，待原助手接续",
                    escalate=[x["ref"] for x in rows if (x.get("reply")=="human" and live
                              and not (x.get("expired") or x.get("late"))) or
                              live and x in pending and (x.get("delivery") in ("failed","unknown") or
                              unbound or not waiting and not x.get("delivery") and not x.get("delivered"))])

    def delivery(self,ref,result,basis):
        need(result in ("started","steered","queued","failed","unknown") and m.text(basis),"须记录真实平台回执或失败原因")
        item=self.row(ref)
        need(item.get("prepared") or not (item.get("reply") or item.get("accepted")),
             "助手已独立收件，未生成平台请求")
        with io.edit(self.root,self.state) as b:
            io.active(self.root,self.fresh(),allow_unbound=True)
            row=b.data["advice"].setdefault(ref,{})
            if row.get("delivery")==result and row.get("receipt")==basis:
                return
            need(row.get("delivery") not in ("started","steered","queued"),"平台已受理")
            row.update(delivery=result,receipt=basis)
            b.history("delivery",ref=ref,result=result,basis=basis)

    def ack(self,ref,result):
        from review_verification import enabled
        if enabled(self.state):
            need(ref not in book.read(self.root,self.state,"methods"),
                 "这是方法号。实机复验后在 flow verify 填 method，拒用给 flow handle。ack 仅接收求助事件号")
        item=self.row(ref)
        need(item.get("reply") in ("advice","unresolved") and not (item.get("expired") or item.get("late"))
             and result in ("seen","verified","not_applicable"),
             "建议存在后才可记录展示、核实或不适用")
        with io.edit(self.root,self.state) as b:
            io.active(self.root,self.fresh(),allow_unbound=True)
            row=b.data["advice"].setdefault(ref,{})
            need(row.get("ack") not in ("verified","not_applicable"),"已核结")
            row.update(ack=result,ack_at=m.now())

    def advice(self,key,b=None,*,rid=None):
        if stopped(self.root,self.state,m.now()):
            return []
        def relevant(x):
            if x["task"]==key or x["urgency"]!="normal":
                return True
            return rid and b and x["task"] in b.tasks and b.tasks[x["task"]]["ids"][0]==rid
        return sorted((x for x in self.rows(b).values() if x.get("reply") in ("advice","unresolved")
                and not (x.get("expired") or x.get("ack") or x.get("late")) and relevant(x)),
                key=lambda x:(PRIORITY[x["urgency"]],x["replied"]))

    def receive(self,thread):
        self.thread(thread)
        available=self.available(m.now())
        if not available:
            return None
        with book.edit(self.root,self.state,"requests",live=True) as rows:
            need(rows.setdefault("recipient",thread)==thread,"须沿用同批原助手")
            for item in available:
                ref=item["ref"]
                row=rows.setdefault(ref,{})
                if row.get("accepted"):
                    continue
                item.pop("receipt",None)
                row.setdefault("event",item)
                row.setdefault("delivered",m.now())
                return dict(item,root=str(self.root),recipient=thread,delivered=row["delivered"])
        return None

    def accept(self,thread,ref):
        self.thread(thread)
        item=self.row(ref)
        need(not item.get("expired"),"失效事件只读")
        if item["kind"]=="audit":
            return dict(ref=ref,accepted=False,hint="请直接 inspect 核原件，observe 后 audit 或 sweep，完成后继续 wait")
        with book.edit(self.root,self.state,"requests",live=True) as rows:
            need(rows.get("recipient")==thread and rows.get(ref,{}).get("delivered"),"原助手需先收件")
            row=rows[ref]
            row.setdefault("accepted_epoch",io.load(self.root,self.state).epoch)
            row.setdefault("accepted",m.now())
            if item["kind"]=="estimate" and item.get("lead"):
                row.setdefault("lead_at_accept",item["lead"])
                return dict(ref=ref,accepted=row["accepted"],lead=item["lead"],hint=RISK_HINT)
            return dict(ref=ref,accepted=row["accepted"],hint=HANDOFF)

    def reply(self,thread,ref,result,note,*,basis=None,expires=None):
        self.thread(thread)
        item=self.row(ref)
        need(result in ("clear","advice","human","unresolved") and m.text(note),"需要明确的处理结果")
        need(result=="clear" or m.text(basis) and m.text(expires),"需原件依据和适用前提")
        with book.edit(self.root,self.state,"requests") as rows:
            row=rows.get(ref,{})
            need(rows.get("recipient")==thread and row.get("accepted") and not row.get("reply"),
                 "本单原助手受理后只答复一次")
            late=bool(stopped(self.root,self.fresh(),m.now()) or item.get("expired"))
            if item["kind"]=="estimate" and item.get("lead"):
                lead=item["lead"]
                if result=="clear" and not late:
                    need(not lead["risks"],"主评仍有"+"、".join(lead["risks"])+"。查 queue，给办法或报未解决")
                    anchors={lead["anchor"]}
                    prior=row.get("lead_at_accept")
                    if prior and prior["epoch"]==lead["epoch"] and prior["issued"]:
                        anchors.add(prior["anchor"])
                    need(m.text(basis) and any(ref_id in basis for ref_id in anchors),
                         "请按本题主评现场给 basis，引用 lead.anchor。用 queue 核当前进展，专机不能替代")
                row["lead"]=lead
            row.update(reply=result,note=note,basis=basis,expires=expires,late=late,replied=m.now())
            return dict(ref=ref,reply=result,late=late,escalate=result=="human")

    @contextmanager
    def listen(self,thread):
        self.thread(thread)
        path=lease_path(self.root)
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"r+") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield


def wait(queues,thread,seconds=None):
    """One bounded, interruptible wait for all of the assistant's assigned products."""
    need(seconds is None or 0<=seconds<=10800,"等待不可超过原交稿线")
    until=min(max(q.state["deadline"] for q in queues),m.now()+seconds if seconds is not None else float("inf"))
    with ExitStack() as stack:
        for q in queues:
            stack.enter_context(q.listen(thread))
        while True:
            available=[]
            live=[]
            at=m.now()
            for q in queues:
                s=q.fresh()
                if not stopped(q.root,s,at):
                    live.append(q)
                    choices=q.available(at,state=s)
                    if choices:
                        e=choices[0]
                        available.append((PRIORITY[e["urgency"]],e["created"] or at,str(q.root),q))
            if available:
                event=min(available)[-1].receive(thread)
                if event:
                    return dict(event=event,waiting=False)
            if not live:
                return dict(event=None,waiting=False,resume_wait=False,reason="到点或停手")
            if m.now()>=until:
                return dict(event=None,waiting=False,resume_wait=True,
                            reason="本次等待已退出，当前没有监听，委托仍在进行",
                            next="空闲时在原会话前台继续 assist wait。无法保持等候就说明原因，不能报仍在监听。")
            time.sleep(max(0,min(.5,until-m.now())))

def route(root,state,specs,ref,*,retry=None):
    """Generate at most one host request. A host must separately confirm T3's reply."""
    q=Queue(root,state,specs)
    info=dict(event=ref,help_status="已登记，原助手正在等候。无需重复发消息")
    try:
        thread=q.thread()
        item=q.row(ref)
        if stopped(root,state,m.now()) or item.get("expired"):
            return dict(info,help_status="已停手或过期，不再通知")
        if item.get("delivered") or item.get("accepted") or (item.get("delivery") and not retry):
            return dict(info,help_status="本事件已有回执，不重复发送")
        if listening(root):
            return info
        with io.edit(root,state) as b:
            io.authorized(root,state,allow_unbound=True)
            need(b.data.setdefault("recipient",thread)==thread,"助手定位有变，停止转交")
            row=b.data["advice"].setdefault(ref,{})
            if retry:
                need(m.text(retry) and row.get("delivery") in ("failed","unknown"),"只可恢复确认未送达的请求")
                b.history("retry",ref=ref,prior=row.pop("delivery"),receipt=row.pop("receipt"),basis=retry)
            elif row.get("prepared"):
                return dict(info,help_status="曾生成同号参数，未证实送达请主会话核实")
            row.update(prepared=m.now(),recipient=thread)
        from review_technical import DUAL_QWEN
        role="探索求助" if state.get("workflow_release") in DUAL_QWEN else "技术支持"
        message=(f"原委托{role}或风险观察。R={root}，事件 {ref}。仅限本单授权。"
                 "review_support.py --root R 用 wait --thread 原会话号 --seconds 0 取件，"
                 f"accept 原号后 answer，附依据和失效条件。{HANDOFF}"
                 "接管、门槛待核、停手、到点或封稿禁触机。不改判，不转派。")
        if item["kind"]=="audit" or item.get("after_observation"):
            message=(f"原委托待核原件。R={root}，事件 {ref}。仅限本单授权。"
                     "先用 assist inspect 核当版原件、登记所见并对照。audit 无需 accept。"
                     "随后继续 wait 接收求助。接管、停手、到点或封稿即停。不改判，不转派。")
        info.update(help_status="原助手未等候，请调用一次所附 T3 参数并记录真实回执。继续测评，无须等候。",
                    t3_thread_send=dict(threadId=thread,mode="auto",clientRequestId="mobile-flow-"+ref,message=message))
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
        info.update(help_status="待主会话转交。"+str(exc))
    return info


def offer(root,state,specs,out):
    """One fallback for an idle recipient. Never consume an event on a status read."""
    if "event" in out or "t3_thread_send" in out:
        return
    try:
        queue=Queue(root,state,specs)
        if stopped(root,state,m.now()) or listening(root):
            return
        for event in queue.available(m.now()):
            if not (event.get("delivery") or event.get("prepared") or event.get("delivered")):
                out.update(route(root,state,specs,event["ref"]))
                return
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
        out["help_status"]="支持事件未能核实，保留本次结果，交主会话核查。"+str(exc)


def reported(root,state,specs,rid,report):
    if stopped(root,state,m.now()):
        return dict(help_status="已停手，保留主动报告")
    import review_technical
    if state.get("workflow_release") in review_technical.DUAL_QWEN:
        try:
            ticket=review_technical.prepare(root,state,rid,report)
            return dict(technical=ticket,help_status=ticket.get("note") or
                        "技术支持由主评按需调用一次，按编号 flow tech 登记回执。勿转发给探索助手")
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
            return dict(help_status="技术报告已保存，派单待主会话核查。"+str(exc))
    with io.edit(root,state) as b:
        io.authorized(root,state,allow_unbound=True)
        key=io.target_task(b,rid)
        active=next((k for k,x in b.data["failures"].items() if x["task"]==key and
                     x.get("epoch")==b.epoch and x.get("change")),None)
        ref=b.event(key,"technical","主评主动技术求助，请核本单回报",source="lead",
                    obstacle=active or report,context={"report":report},urgency="important")
    return route(root,state,specs,ref)
