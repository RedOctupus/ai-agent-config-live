"""Short, foreground-only action sequences. Receipts are not grades or media attestations."""
from collections import Counter
import json
from pathlib import Path
import re
import tempfile
import time

import mobile_review as m
import review_capture
import review_device
import review_signals
import review_steps
import review_routes as routes
from review_guidance import INVALID
from review_objections import digest, scope
from review_targets import Layout, LIMIT

need=m.need
PART=re.compile(r"part-[a-z0-9_]{8}")


def bound(state):
    return digest([scope(state),(state.get("identity") or {}).get("sha")])


def profile(rows,start,end):
    gaps=[row["gap_ms"] for row in rows if row.get("sent") and "gap_ms" in row]
    return dict(elapsed_s=round(end-start,3),
                actions_by_type=dict(Counter(r["command"] for r in rows if r.get("sent"))),
                largest_gap_ms=max(gaps,default=None))


def compact(rows):
    # Show what happened in order, not the original plan. Keep the first anomalies visible.
    samples=rows
    if len(rows)>16:
        keep={r["line"] for r in rows[:7]+rows[-3:]}
        keep.update([r["line"] for r in rows if r.get("reason")][:6])
        samples=[r for r in rows if r["line"] in keep]
    fields=("line","cycle","op","ref","by","at","to","event","outcome","previous","values","observed","reason","method","gesture")
    return [{k:r[k] for k in fields if k in r} for r in samples]


def guard(root,state):
    if m.user_controls(root):
        raise InterruptedError("用户接管中，停止设备操作")
    if m.manual_stop_pending(root):
        raise InterruptedError("正在停手，停止设备操作")
    if state.get("halt") or state.get("closed") or m.now()>=m.capture_end(state):
        raise InterruptedError("本轮已停止或到期")


def clip_info(root,state,name,device,live):
    """Only explicitly linked recording starts. The wall clock cannot locate video frames."""
    need(isinstance(name,str) and re.fullmatch(r"evidence/clip-[a-z0-9_]+/capture\.json",name),
         "clip 需要本单 evidence/clip-…/capture.json")
    p,info=m.evidence_path(root,name,state)
    need(info.st_size<65536,"录屏回执异常")
    c=m.read(p)
    need(c.get("pkg")==state["pkg"] and c.get("serial")==state["serial"] and
         c.get("device") in (("hdc","window") if device=="hdc" else ("adb",)) and not c.get("stopped"),
         "录屏设备或状态异常")
    if live:
        need(c.get("status") in ("录制中","已发起设备录屏") and c.get("ready",True) is True,
             "关联录屏尚未开始或已停止，保留现场")
        started=c.get("started")
        if started is not None:
            need(state["start"]<=started<=m.now() and m.now()<started+c.get("seconds",180),
                 "关联录屏已到预计时限或起录时间冲突")
    return c


class Session:
    def __init__(self,root,state,specs,device,ids,config,*,gate=False,pinned=None,before_send=None,exception=None):
        self.root,self.state,self.kind,self.ids=root,state,device,ids
        self.before_send=before_send
        self.exception=exception
        self.specs=specs
        self.choices,self.steps=review_steps.validate(root,state,specs,device,ids,config,gate=gate)
        self.flow=None
        if state.get("flow"):
            from review_flow_io import Operation, active
            active(root,state)
            self.flow=Operation(root,state,specs)
            if config.get("repeat",1)>1 and any(s["op"]!="read" for s in self.steps):
                need(state["flow"]=="observe","先在主评本机完成首例，再用 repeat 逐轮核增量")
        self.methods,self.warnings=(pinned if pinned is not None else
                                    routes.available(root,state,specs,ids,pin=True,device=device))
        # Bind the actual validated instructions, never a recorded coordinate or live clip.
        self.example = None
        if (state.get("batch_checks") and not gate and pinned is None and config.get("repeat",1)==1):
            self.example = {k:v for k,v in config.items() if k!="clip"}
        self.max_gap=config.get("max_gap_ms")
        self.first_shot=config.get("before_shot",False)
        self.clip=config.get("clip")
        self.clip_started=None
        self.since=None
        self.sent=self.reads=self.finished=0
        self.records=[]
        self.files={}
        self.issues=[]
        self.layout=self.tree=None
        self.index=root/"review"/"segments"
        need(self.index.resolve()==self.index and not self.index.is_symlink(),"分段回执目录异常")
        self.index.mkdir(mode=0o700,exist_ok=True)
        self.folder=Path(tempfile.mkdtemp(prefix="part-",dir=root/"evidence"))
        self.log=self.folder/"events.jsonl"
        self.device=review_device.Device(device,state,self.check)
        from review_verification import enabled
        self.capture=None
        if enabled(state):
            from review_lane import Capture
            need(not self.clip,"本版自动限定应用并按业务段录制，不接受整屏录制")
            self.capture=Capture(self)
        if ids:
            from review_task_time import change
            change(root,state,specs,ids)
        self.started=m.now()

    def check(self):
        guard(self.root,self.state)
        if self.flow:
            self.flow.check_context()

    def video(self):
        if self.clip is not None:
            c=clip_info(self.root,self.state,self.clip,self.kind,True)
            started=c.get("started")
            need(type(started) in (float,int) and started<=self.started and
                 self.clip_started in (None,started),"录屏起点不明或已变化")
            self.clip_started=started

    def keep(self,name):
        self.files[name]=m.evidence(self.root,name,self.state)

    def inspect(self,step,shot=False):
        self.check()
        if not self.reads and self.capture and any(s["op"]!="read" for s in self.steps):
            from review_rebind import ensure
            ensure(self.root,self.state,self.device,self.check)
        self.reads+=1
        step["sample_started"]=m.now()
        if shot and not (self.capture and self.capture.projector):
            snap=review_capture.capture(self.root,self.state,self.kind,photo=True,tree=True,label="分段取证，待核")
            self.check()
            if snap.get("image") and snap.get("status")=="待核图":
                step["image"]=snap["image"]
                self.keep(snap["image"])
            need(snap.get("status")=="待核图" and snap.get("tree"),"同次截图或树采集失败，核回执")
            name=snap["tree"]
        else:
            p=self.folder/("step%03d"%self.reads+(".xml" if self.kind=="adb" else ".json"))
            self.device.inspect(p)
            name=str(p.relative_to(self.root))
        self.check()
        p,info=m.evidence_path(self.root,name,self.state)
        need(info.st_size<=LIMIT,"界面树过大")
        self.keep(name)
        step.update(after=name,sample_end=m.now())
        current=Layout(p.read_text(encoding="utf-8-sig"),self.state["pkg"])
        need(current.device==self.kind,"当前界面树格式与设备不匹配")
        current.foreground(self.state["pkg"])
        self.layout=current
        self.tree=name
        if self.flow:
            self.flow.observe(current,name)

    def node(self,ref,*,action=False,stable=False):
        return self.layout.resolve(self.choices[ref],action=action,stable=stable)

    def measure(self,conditions,*,prerequisite=False,before=None):
        result=[]
        for ref,field,want in conditions:
            # A reused option slot can stay checked after its meaning changed.
            # An explicit text/description comparison supplies its own expected value.
            stable=prerequisite and field not in ("text","desc")
            choice=self.choices[ref]
            if (before is not None and self.layout.device=="hdc" and field in ("text","desc")
                    and choice.key[0]==field and not self.layout.index.get(choice.key)):
                actual=self.layout.read_changed_label(before,choice,field)
            else:
                actual=self.node(ref,stable=stable).value(field)
            need(actual is not None,"当前读不到 "+field)
            result.append(actual)
        return result

    def selection(self,refs):
        nodes=[self.node(ref,action=True) for ref in refs]
        need(len({id(n) for n in nodes})==len(nodes),"多项实际指向同一对象")
        need(all(n.value("checkable") is True and n.value("checked") is not None for n in nodes),
             "勾选状态不可核实")
        return [n.value("checked") for n in nodes]

    def append(self,step):
        step["end"]=m.now()
        if self.flow and step.get("operation"):
            if self.capture:
                self.capture.after(step)
            after=step.get("after")
            self.flow.complete(step["operation"],after,step["outcome"],reason=step.get("reason"),
                               gesture=step.get("gesture"),returned=step.get("sent"),valid=after is not None and self.tree==after and after!=step.get("before"))
        if self.capture:
            # The projection lane creates its own files after the tree read.
            # Include both in the same index used by bundle, replay and repeat.
            for field in ("before_image","image"):
                if step.get(field):
                    self.keep(step[field])
        step["line"]=len(self.records)+1
        with self.log.open("a",encoding="utf-8") as out:
            out.write(json.dumps(step,ensure_ascii=False,separators=(",",":"))+"\n")
        self.records.append(step)

    def touch(self,step,op,source,destination=None,argument=None):
        self.device.focus()
        self.video()
        self.check()
        if self.flow:
            effects=[k+":"+v for k,v in source.keys() if k!="text" or op!="input"]
            if destination is not None:
                effects.extend(k+":"+v for k,v in destination.keys())
            batch=self.before_send is not None
            step["operation"]=self.flow.prepare(step["ids"][0],op,effects,self.tree,
                 target=step.get("object"),premise=self.files[self.tree],
                 mode="batch" if batch else "single",calibrated=batch,exception=self.exception)
        if self.capture:
            self.capture.before(step)
            def unchanged():
                self.node(step["page"],stable=True)
                if "preserve" in step:
                    need(self.protected(step["preserve"],before=True)==step["protected_before"],"授权后保护对象变化")
                if "requires" in step:
                    need(self.measure(step["requires"],prerequisite=True)==step["found"],"授权后执行前提变化")
                if "members" in step:
                    need(self.selection(step["members"])==step["previous"],"授权后勾选变化")
            self.capture.confirm([source,destination] if destination is not None else [source],unchanged)
        if self.before_send and not self.sent:
            # Use the exact tree that resolved the first input, including any leading reads.
            self.before_send(self.layout,self.tree,self.files[self.tree])
        tick=time.monotonic()
        if self.since is not None:
            gap=round(1000*(tick-self.since),3)
            step["gap_ms"]=gap
            need(self.max_gap is None or gap<=self.max_gap,"实测发令间隔已超限，勿按计划节奏计轮")
        self.since=tick
        step.update(at=source.center(),command=op,requested=m.now())
        if destination is not None:
            step["to"]=destination.center()
        if self.flow:
            self.flow.sending(step["operation"])
            step["issued"]=m.now()
        result=self.device.send(op,step["at"],step.get("to"),argument)
        receipt=review_device.motion_receipt(op,step["at"],step.get("to"),argument,result)
        if receipt:
            step["gesture"]=receipt
        self.sent+=1
        step.update(sent=m.now())
        self.check()

    def run_step(self,row,num):
        op=row["op"]
        members=row[op] if isinstance(row[op],list) else [row[op]]
        group=op in ("ensure","only")
        goal=([row["checked"]] if op=="ensure" else [s==row.get("select") for s in members])
        # A group can require multiple changes. Never send the same change twice.
        attempted=set()
        while True:
            step=dict(step=num,cycle=row["cycle"],ids=row["ids"],op=op,page=row["page"],begin=m.now())
            if "event" in row:
                step["event"]=row["event"]
            try:
                prev=self.records[-1] if self.records else {}
                # Different fields on the same screen can share an observation. A repeated
                # measurement, a new cycle or an explicit refresh samples the device again.
                new_read=(op=="read" and prev.get("op")=="read" and
                          (row["cycle"]!=prev.get("cycle") or (row["read"]==prev.get("ref")
                           and row.get("field","text")==prev.get("field"))))
                if self.tree is None or (row.get("refresh") and not attempted) or new_read:
                    self.inspect(step,(self.tree is None and self.first_shot) or (op=="read" and row.get("shot")))
                    step["pre_sample"]=step.pop("after")
                    if "image" in step:
                        step["before_image"]=step.pop("image")
                step["before"]=self.tree
                anchor=self.node(row["page"],stable=True)
                if row.get("preserve"):
                    step["preserve"]=row["preserve"]
                    step["protected_before"]=self.protected(row["preserve"],before=True)
                if not attempted and row.get("require"):
                    step["requires"]=row["require"]
                    step["found"]=self.measure(row["require"],prerequisite=True)
                    need(step["found"]==[c[2] for c in row["require"]],"执行前提与现场不符")
                if group:
                    step["members"]=members
                    actual=self.selection(members)
                    step.update(previous=actual,expected=goal)
                    if actual==goal:
                        step.update(outcome="already",observed=actual,after=self.tree)
                        if row.get("shot") and not step.get("before_image"):
                            self.inspect(step,True)
                            self.node(row["page"],stable=True)
                            step["observed"]=self.selection(members)
                            need(step["observed"]==goal,"截图相邻状态已变化，重新核对现场")
                        self.verify_effects(step,row)
                        self.append(step)
                        return
                    idx=next((i for i,v in enumerate(goal) if v and not actual[i]),None)
                    if idx is None:
                        idx=next(i for i,v in enumerate(goal) if v!=actual[i])
                    need(idx not in attempted,"准备条件再次失效，不能反复切换")
                    attempted.add(idx)
                else:
                    idx=0
                target=members[idx]
                if self.flow and op=="input":
                    from review_flow_io import input_precondition
                    issue=input_precondition(self.layout,self.choices[target])
                    if issue:
                        self.flow.remember_block(step["ids"][0],issue,method="input",
                            target=self.choices[target].identifier,premise=issue,before=self.tree)
                        raise ValueError(issue)
                obj=self.node(target,stable=op!="read")
                need(obj is not anchor,"页面锚点与操作对象重合")
                choice=self.choices[target]
                step.update(ref=target,object=choice.object_key(),by=list(choice.key))
                before=None
                if op=="read":
                    key=row.get("field","text")
                    value=obj.value(key)
                    need(value is not None,"无法读取该属性")
                    step.update(outcome="read",field=key,observed=[value],after=self.tree)
                    if row.get("shot") and not step.get("before_image"):
                        self.inspect(step,True)
                        self.node(row["page"],stable=True)
                        step["observed"]=[self.node(target).value(key)]
                        need(step["observed"][0] is not None,"截图时属性不可读取")
                else:
                    end=None
                    argument=None
                    if op in ("swipe","drag"):
                        end=self.node(members[1],stable=True)
                    method=routes.choose(self.methods,self.layout,row,anchor,obj,end)
                    if method:
                        rule=method["rule"]
                        step["method"]=dict(name=rule["name"],version=method["version"],result=rule["result"])
                    if not method or not rule.get("label"):
                        self.node(target,action=True)
                    if end:
                        need(end is not anchor and end.enabled is True and end.center()!=obj.center(),"手势终点异常")
                        step["destination"]=members[1]
                        argument=rule["ms"] if method else row.get("ms",600)
                        step["duration_ms"]=argument
                    elif op=="input":
                        need(obj.value("type") in ("android.widget.EditText","TextInput","TextArea") and
                             obj.value("focused") is True and obj.text=="","仅支持已聚焦的空白非敏感输入框")
                        argument=row["value"]
                    before=self.layout
                    self.touch(step,"tap" if group else op,obj,end,argument)
                    self.inspect(step,row.get("shot",False))
                    step["outcome"]="sent"
                    if method:
                        step["method"]["matched"]=routes.matches(self.layout,rule["result"])
                        need(step["method"]["matched"],"本包方法结果未命中，保留首次结果，核对工具与业务")
                    if group:
                        self.node(row["page"],stable=True)
                        actual=self.selection(members)
                        step["observed"]=actual
                        need(actual[idx]==goal[idx],"勾选变化未生效，保留首次结果")
                        if actual!=goal:
                            self.verify_effects(step,row,intermediate=True)
                            step.update(outcome="adjusted")
                            self.append(step)
                            continue
                        step.update(outcome="prepared")
                    elif op=="input":
                        actual=self.node(target).text
                        step.update(observed=[actual],expected=[argument])
                        if actual!=argument:
                            raise Mismatch("实际输入与目标字符串不符")
                        step["outcome"]="observed"
                self.verify_effects(step,row,before=before)
                self.append(step)
                return
            except Mismatch as exc:
                step.update(outcome="mismatch",reason=str(exc))
                self.issues.append(dict(step=num,reason=str(exc)))
                self.append(step)
                if row.get("independent"):
                    return
                raise
            except (InterruptedError,)+INVALID as exc:
                step.update(outcome="interrupted" if isinstance(exc,InterruptedError) else "blocked",
                            reason=str(exc)[:300])
                self.append(step)
                raise

    def protected(self,pairs,*,before=False):
        values=[]
        for ref,field in pairs:
            obj=self.node(ref,stable=before or field not in ("text","desc"))
            value=obj.value(field)
            need(value is not None,"无法核实保护字段 "+field)
            values.append(value)
        return values

    def verify_effects(self,step,row,*,intermediate=False,before=None):
        if row.get("preserve"):
            step["protected_after"]=self.protected(row["preserve"])
            changed=[i for i,(a,b) in enumerate(zip(step["protected_before"],step["protected_after"])) if a!=b]
            if changed:
                step["unexpected_change"]=[row["preserve"][i] for i in changed]
                raise Mismatch("受保护字段变化，先保留前后原值，核对象和副作用")
        if not intermediate and row.get("expect"):
            step["conditions"]=row["expect"]
            values=self.measure(row["expect"],before=before if step.get("sent") else None)
            expected=[condition[2] for condition in row["expect"]]
            step.update(values=values)
            if expected!=values:
                raise Mismatch("观察结果与预期不符，保留首次结果")
            if step["outcome"]=="sent":
                step["outcome"]="observed"

    def run(self):
        reason=None
        interrupted=False
        tooling=False
        try:
            self.video()
            for i,row in enumerate(self.steps,1):
                self.check()
                self.run_step(row,i)
                self.finished=i
        except (InterruptedError,)+INVALID as exc:
            reason=str(exc)[:300]
            interrupted=isinstance(exc,InterruptedError)
            tooling=not (interrupted or isinstance(exc,Mismatch))
        if reason and (not self.records or self.records[-1]["step"]<=self.finished):
            self.append(dict(step=self.finished+1,ids=self.steps[self.finished]["ids"],
                             outcome="interrupted" if interrupted else "blocked",reason=reason))
        last=self.records[-1]
        index=last["step"]
        if last["outcome"]=="mismatch" or last.get("requested") is not None:
            # A lost command response is never a safe reason to issue the input twice.
            self.finished=index
        if reason and last["outcome"]!="mismatch":
            self.issues.append(dict(step=index,reason=reason))
        log=str(self.log.relative_to(self.root))
        self.files[log]=m.sha(self.log)
        report=dict(part=self.folder.name,ids=self.ids,device=self.kind,log=log,
                    started=self.started,ended=m.now(),sent=self.sent,reads=self.reads,steps=len(self.steps),
                    remaining=len(self.steps)-self.finished,issues=self.issues,interrupted=interrupted)
        if self.capture:
            report["media"]=self.capture.finish()
        report["profile"]=profile(self.records,report["started"],report["ended"])
        if self.warnings:
            report["method_warning"]=self.warnings
        if self.methods:
            report["pinned_methods"]={x["rule"]["name"]:x["version"] for x in self.methods}
        if reason:
            report["reason"]=reason
            report["pending"]=[dict(step=i,op=r["op"],target=r[r["op"]],ids=r["ids"],cycle=r["cycle"])
                               for i,r in enumerate(self.steps,1) if i>self.finished]
            if last.get("requested") is not None and last.get("sent") is None:
                report["uncertain"]=index
        if self.clip:
            report["clip"]=self.clip
            report["clip_started"]=self.clip_started
        receipt=dict(report,scope=bound(self.state),files=self.files)
        if self.flow:
            receipt["epoch"]=self.flow.epoch
        if self.example and not self.issues and self.finished==len(self.steps):
            receipt["example"]=self.example
            if self.sent:
                report["repeat_hint"]=f"repeat --id {self.ids[0]} --part {self.folder.name} 生成可编辑首例，多步用 --last 步段数"
        need(self.index.resolve()==self.index,"分段回执目录已变")
        m.write(self.index/(self.folder.name+".json"),dict(receipt,checksum=digest(receipt)))
        report["actions"]=compact(self.records)
        report["omitted_lines"]=len(self.records)-len(report["actions"])
        report.update(last=last,hint="sent 仅为发令返回。no_expect_lines 没有单步预期，另查 read_lines 与原件。missing 只对照已标记的顺序。核实业务对象、效果、连续性和轮次。bundle 按题取候选。")
        try:
            from review_bundle import summary
            report["summary"]=summary(self.state,self.specs,self.ids,self.records)
        except INVALID:
            report["warning"]="查漏暂不可用，按原量表和本段原件继续。勿重复发送动作。"
        if tooling or any(r.get("unexpected_change") for r in self.records):
            try:
                report["reported"]=review_signals.update(self.root,self.state,rid=self.ids[0],kind="检查异常",
                    details=dict(tool="segment",actual=reason or "受保护字段变化",expected="按已确认对象与前提完成本段",
                                 evidence=log,impact=self.ids,fallback="核对首个异常，勿自动重试被测动作"))
            except INVALID:
                report["tool_warning"]="未能记录工具偏差，请在交回时说明"
        return report


class Mismatch(ValueError):
    """The expectation did not match. Never 'fix' a measured outcome."""


def invoke(root,state,specs,device,ids,config):
    guard(root,state)
    m.clock(state)
    need(state.get("workflow")=="2.11" and state.get("audit_version") and state.get("identity"),
         "分段操作仅用于已绑定安装件的本单日常复核")
    need(not m.unmet_gates(state,specs,root=root),"先实测通过本单硬门槛")
    return Session(root,state,specs,device,ids,config).run()
