"""Round-local durable ledger and one-use permits for managed device operations."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import secrets
import tempfile

import mobile_review as m
from review_flow import Board, input_gaps, overlaps
from review_objections import digest,scope
from review_requirements import freeze,strings

need=m.need
VERSION="mobile-flow/3"


def atomic(path,data):
    need(not path.is_symlink() and path.parent.resolve()==path.parent,"流程路径异常")
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,delete=False) as out:
        json.dump(dict(data,checksum=digest(data)),out,ensure_ascii=False,separators=(",",":"),allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name,path)


def load(root,state):
    path=root/"review/flow.json"
    need(state.get("flow") and path.resolve()==path and path.is_file(),"无本轮状态机，请核对开工记录")
    data=m.read(path)
    need(data.pop("checksum",None)==digest(data) and data["version"]==VERSION and
         data["scope"]==scope(state) and data["mode"]==state["flow"] and
         data["root"]==str(root),"流程版本、轮次、身份或内容有变化，禁止重建空白状态")
    board=Board(data)
    from review_verification import enabled, refresh
    if enabled(state) and not data.get("seal"):
        refresh(board,root,state)
    return board


def start(root,state,specs,mode,*,board=None):
    need(mode in ("enforce","observe"),"选择受管或旁路观察")
    freeze(specs,state["rubric_sha"])
    path=root/"review/flow.json"
    need(not path.exists() and not path.is_symlink(),"已有流程记录")
    from review_technical import RELEASE
    state.update(flow=mode,workflow_release=RELEASE)
    b=board or Board.new(specs,state.get("tier3_plan",{}))
    b.data.update(root=str(root),scope=scope(state),version=VERSION,mode=mode,
                  now=m.now(),watch={},control=0,seal=None,start=state["start"],deadline=state["deadline"])
    from review_verification import enabled, setup
    if enabled(state):
        setup(b,state,specs)
    atomic(path,b.data)


@contextmanager
def edit(root,state):
    folder=root/"review"
    need(folder.resolve()==folder and str(root)==state["root"],"工作区有变化")
    fd=os.open(folder/".flow.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        b=load(root,state)
        b.data["now"]=m.now()
        yield b
        b.data["revision"]+=1
        atomic(folder/"flow.json",b.data)


def active(root,state,*,allow_unbound=False):
    need(not (state.get("closed") or state.get("halt") or state.get("gate_pending")
         or m.manual_stop_pending(root) or m.user_controls(root)),"已停手、用户接管或门槛待核")
    need(m.clock(state)[0]>0,"已到原截止，交当版")
    need(allow_unbound or state.get("identity"),"操作前核实机位并绑定安装件")


def authorized(root,state,*,allow_unbound=False):
    current,specs=m.snapshot(root)
    need(scope(current)==scope(state) and current.get("flow")==state["flow"] and
         current["start"]==state["start"] and current["deadline"]==state["deadline"] and
         current.get("identity")==state.get("identity"),"委托或安装件已经变化")
    active(root,current,allow_unbound=allow_unbound)
    return current,specs


def handoff(root,state,release):
    with edit(root,state) as b:
        b.data["control"]+=1
        b.invalidate("handoff")
        b.history("release" if release else "takeover")
        pending=b.data["pending"]
        if pending and b.data["ops"][pending]["status"]=="permitted":
            b.data["ops"][pending]["status"]="not_sent"
            b.data["pending"]=None


def target_task(b,rid):
    current=b.next()["task"]
    if current and rid in b.tasks[current]["ids"]:
        return current
    focus=b.data["focus"]
    if focus and rid in b.tasks[focus]["ids"] and b.tasks[focus]["status"]!="done":
        return focus
    return next((k for k,t in b.tasks.items() if t["ids"][0]==rid and t["status"]!="done"),rid)


def notice(b,key,reason,protect=None,*,kind="local"):
    ref=digest([key,reason,protect])[:16]
    b.data["notices"][ref]=dict(task=key,reason=reason,protect=protect,epoch=b.epoch,kind=kind)
    return ref


def watch(b,key,when,locks,next_step,window=True,onsite=False):
    need(key in b.tasks and isinstance(when,list) and when and strings(locks) and locks and m.text(next_step),
         "按本包实测给出触发条件、保护对象和下一步")
    for c in when:
        need(isinstance(c,dict) and c.keys()<={"field","equals","prefix","min"} and
             c["field"] in ("id","text","desc") and ("equals" in c)!=("prefix" in c) and
             m.text(c.get("equals") or c.get("prefix")) and type(c.get("min",1)) is int and c.get("min",1)>0,
             "需字段、唯一的匹配条件和正数目标数")
    need(type(window) is bool and type(onsite) is bool,"现场标签应为布尔值")
    b.tasks[key].pop("preserved",None)
    b.data["watch"][key]=dict(when=when,locks=locks,next_step=next_step,window=window,onsite=onsite)


def matches(layout,c):
    def match(node):
        if node.private or layout.require_focus and node.window!=layout.focused[0]:
            return False
        value=node.value(c["field"])
        return bool(value and (value==c["equals"] if "equals" in c else value.startswith(c["prefix"])))
    return sum(match(n) for n in layout.nodes)>=c.get("min",1)


def observe(b,layout,name):
    b.data["scene"]=dict(tree=name,epoch=b.epoch,at=m.now())
    for key,rule in b.data["watch"].items():
        t=b.tasks[key]
        if (b.answered(key) or t["status"] in ("waiting","blocked") or key in b.data["deferred"]
                or t.get("preserved",{}).get("epoch")==b.epoch):
            continue
        if all(matches(layout,c) for c in rule["when"]):
            attrs={k:v for k,v in rule.items() if k!="when"}
            if any(t.get(k)!=v for k,v in attrs.items()):
                b.scene(key,basis=name,**attrs)
            t.pop("recheck",None)


def input_precondition(layout,choice):
    # Re-identify by a stable id only. Never expose the stale string or sensitive fields.
    ident=choice.identifier
    nodes=layout.index.get(("id",ident),[]) if ident else []
    if len(nodes)==1 and not layout.nodes[nodes[0]].private:
        n=layout.nodes[nodes[0]]
        if n.value("type") in ("android.widget.EditText","TextInput","TextArea"):
            gaps=input_gaps(n.text,n.value("focused"))
            if gaps:
                fix=("先核旧值的结果，恢复空框和焦点后再试" if n.text else "先点空框，读回已聚焦再输入")
                return "输入未发令，"+"、".join(gaps)+"。"+fix
    return None


class Operation:
    """Write intent before transport. A lost response leaves a durable readback barrier."""
    def __init__(self,root,state,specs):
        self.root,self.state,self.specs=root,state,specs
        b=load(root,state)
        self.control=b.data["control"]
        self.epoch=b.epoch
        self.mode=state["flow"]
        self._snapshot=None
        self.last=None

    def guard(self,b,*,unbound=False):
        current,specs=authorized(self.root,self.state,allow_unbound=unbound)
        need(b.data["control"]==self.control and b.epoch==self.epoch and
             b.data["deadline"]==current["deadline"] and b.data["start"]==current["start"],
             "旧许可或现场已失效，重新核对机位、时限和现场")
        return current,specs

    def check_context(self):
        # Handoff and release may both occur between two bridge calls. Inspect the
        # durable generation before touching the device, including readback and cleanup.
        files=[(self.root/"review"/name).lstat() for name in ("flow.json","state.sha256")]
        stamp=tuple((f.st_ino,f.st_mtime_ns,f.st_size) for f in files)
        if stamp!=self._snapshot:
            self.guard(load(self.root,self.state))
            self._snapshot=stamp

    def observe(self,layout,name):
        with edit(self.root,self.state) as b:
            self.guard(b)
            observe(b,layout,name)
            if b.data["pending"]:
                b.data["scene"].update(op=b.data["pending"],sha=m.evidence(self.root,name,self.state))

    def capture(self,result,device):
        """Observe only a verified foreground tree from this capture. Keep other windows as raw material."""
        from review_targets import sample
        try:
            tree=result["tree"]
            layout,_=sample(self.root,self.state,tree)
            need(layout.device==device,"界面树平台不符")
            layout.foreground(self.state["pkg"])
            self.observe(layout,tree)
        except (ValueError,OSError,KeyError,TypeError,AttributeError) as exc:
            result["flow_warning"]="保留采集原件，未更新现场。"+str(exc)

    def prepare(self,rid,method,effects,before,*,mode="single",target=None,exception=None,
                leave=False,calibrated=False,unbound=False,semantic=None,premise=None):
        need(strings(effects) and m.text(method),"缺操作范围")
        ref=secrets.token_hex(12)
        blocked=None
        with edit(self.root,self.state) as b:
            current,specs=self.guard(b,unbound=unbound)
            need(rid in specs and (m.hard(specs[rid]) or not m.unmet_gates(current,specs,root=self.root)),
                 "先核实门槛")
            d=b.data
            need(not d["pending"],"上次操作可能已发，先读回核实，禁止重复提交")
            key=target_task(b,rid)
            base=m.evidence(self.root,before,current) if before else None
            batch=d["batch"].get(rid)
            if mode=="single" and batch and batch["epoch"]==b.epoch and batch["status"]!="完成":
                first=batch["actions"][0]
                calibrated=method==first["op"] and any(k+":"+v in effects for k,v in first["targets"])
            if exception is not None and method!="external":
                from review_flow_evidence import Proofs
                need(calibrated and mode=="single","只有本题可复用的已校准动作才需要单次例外")
                hashes=Proofs(b,self.root,current).files(exception["evidence"],gate=b.tasks[key]["gate"])
                exception=dict(exception,hashes=hashes)
            v=b.policy(key,effects=effects,leave=leave,method=method,target=target,premise=premise,
                       mode=mode,exception=exception,calibrated=calibrated,**(semantic or {}))
            op=dict(task=key,ids=b.tasks[key]["ids"],method=method,effects=effects,before=before,
                    before_sha=base,epoch=b.epoch,control=self.control,decision=v,at=m.now(),mode=mode,
                    target=target,premise=premise,serial=current["serial"],unbound=unbound,
                    leave=leave,calibrated=calibrated)
            if "verification" in d:
                from review_explore import relevant
                op["available_methods"]=list(relevant(b,rid))
            if exception:
                op["exception"]=exception
            if v["level"]!="allow":
                protected=v.get("protect")
                if protected and any(n.get("protect")==protected and n["epoch"]==b.epoch and
                                     not n.get("resolved") for n in d["notices"].values()):
                    b.event(protected,"window","连续操作会破坏重要现场，查保留办法和替代路径",
                            obstacle=["window",protected,b.tasks[protected].get("basis")],urgency="urgent",
                            context=dict(task=key,method=method,tree=before,reason=v["reason"]))
                notice(b,key,v["reason"],v.get("protect"),kind="batch" if calibrated else "local")
                if self.mode=="enforce":
                    blocked=v["reason"]
                else:
                    op["would_block"]=v["reason"]
            op["status"]="not_sent" if blocked else "permitted"
            d["ops"][ref]=op
            d["last_op"]=self.last=ref
            if not blocked:
                if method=="input":
                    for n in d["notices"].values():
                        if n["task"]==key and n.get("kind")=="input" and n.get("target") in effects:
                            n["resolved"]=True
                d["pending"]=ref
                d["focus"]=key
                if b.tasks[key]["status"] in ("pending","gap","preparing"):
                    b.move(key,"exploring")
        need(not blocked,blocked)
        return ref

    def sending(self,ref):
        with edit(self.root,self.state) as b:
            d=b.data
            op=d["ops"][ref]
            current,_=self.guard(b,unbound=op["unbound"])
            need(d["pending"]==ref and op["status"]=="permitted" and op["epoch"]==b.epoch and
                 op["control"]==self.control and op["serial"]==current["serial"],"许可已使用、已过期或机位变化")
            if op["before"]:
                need(m.evidence(self.root,op["before"],current)==op["before_sha"],"放行后前提原件已变")
            decision=b.policy(op["task"],effects=op["effects"],leave=op.get("leave",False),
                              mode=op["mode"],exception=op.get("exception"),calibrated=op.get("calibrated"),
                              method=op["method"],target=op["target"],premise=op["premise"])
            if decision["level"]!="allow":
                need(self.mode=="observe",decision["reason"])
                op["would_block"]=decision["reason"]
            op.update(status="uncertain",issued=m.now())

    def complete(self,ref,after,verdict,*,reason=None,valid=True,no_delta=False,gesture=None,returned=None):
        with edit(self.root,self.state) as b:
            d=b.data
            op=d["ops"][ref]
            if op["status"] in ("observed","not_sent") or d["pending"]!=ref:
                return op
            if returned and op.get("issued") and op["issued"]<=returned<=m.now():
                op["returned"]=returned
            if gesture:
                op["gesture"]=gesture
            if op["status"]=="permitted":
                op["status"]="not_sent"
                d["pending"]=None
            elif (valid and after and op["epoch"]==b.epoch and not m.user_controls(self.root)
                  and not m.manual_stop_pending(self.root) and m.now()<self.state["deadline"]):
                sha=m.evidence(self.root,after,self.state)
                need(after!=op["before"],"需发令后原件")
                op.update(after=after,after_sha=sha,status="observed",effect=verdict,
                          changed=sha!=op["before_sha"])
                d["pending"]=None
                d["scene"]=dict(tree=after,epoch=b.epoch,at=m.now())
                if ("verification" in d and verdict=="mismatch" and (no_delta or not op["changed"])
                    and m.text(op.get("target")) and m.text(op.get("premise"))):
                    b.attempt(op["task"],op["target"],op["method"],op["premise"],outcome="empty",
                              observations=dict(operation=ref,before=op["before"],after=after,
                                                result=str(reason or verdict)[:240]))
            if reason:
                op["reason"]=str(reason)[:240]
            op.update(ended=m.now())
            return op

    def resolve(self,ref,after,basis,result="confirmed"):
        need(m.text(basis) and result in ("confirmed","safe_retry","counterexample"),"需读回结论及依据")
        with edit(self.root,self.state) as b:
            d=b.data
            op=d["ops"][ref]
            self.guard(b,unbound=op.get("unbound",False) and b.tasks[op["task"]]["gate"])
            need(ref==d["pending"] and op["status"] in ("permitted","uncertain"),"无此待核操作")
            need(op.get("method")!="launch","启动仅用 launch adb --check 核前台")
            superseded=op["epoch"]!=b.epoch or op.get("control")!=b.data["control"]
            need(not superseded or result=="safe_retry","旧现场已变，不能用新现场证明旧动作。按新前提独立核实可否重试")
            path,stat=m.evidence_path(self.root,after,self.state)
            need(after.startswith("evidence/") and after!=op["before"] and stat.st_mtime>=op.get("issued",op["at"]),
                 "须用发令后新读回的原件")
            m.origin.check(self.root,self.state,after,b.tasks[op["task"]]["gate"])
            sha=m.sha(path)
            if op["method"]!="external":
                # A valid reread may be byte-identical to the baseline. Trust the managed
                # capture and its generation, never the file timestamp alone.
                scene=d["scene"]
                dismissals=op.get("dismissals",[])
                last=dismissals[-1]["at"] if dismissals else op.get("issued",op["at"])
                need(scene.get("op")==ref and scene.get("tree")==after and scene.get("epoch")==b.epoch
                     and scene.get("sha")==sha and scene["at"]>=last and stat.st_mtime>=last,
                     "需要本次操作后当前本包的最新读回，用 act --inspect 或 shot --tree")
            op.update(status="observed" if op["status"]=="uncertain" else "not_sent",
                      resolution=result,basis=basis,after=after,after_sha=sha,ended=m.now())
            d["pending"]=None

    def remember_block(self,rid,reason,*,method,target,premise,before):
        with edit(self.root,self.state) as b:
            if b.epoch!=self.epoch or b.data["pending"] or m.user_controls(self.root):
                return
            self.guard(b)
            key=target_task(b,rid)
            b.attempt(key,target,method,premise,outcome="empty")
            reported=notice(b,key,reason,kind=method)
            b.data["notices"][reported]["target"]="id:"+target
            ref=secrets.token_hex(12)
            b.data["ops"][ref]=dict(task=key,ids=b.tasks[key]["ids"],method=method,target=target,
                before=before,before_sha=m.evidence(self.root,before,self.state),reason=reason,at=m.now(),
                status="not_sent",epoch=b.epoch,control=self.control,serial=self.state["serial"])
            b.data["last_op"]=self.last=ref

def select(root,state,rid):
    if rid and state.get("flow"):
        with edit(root,state) as b:
            need(rid in b.tasks,"未知题号")
            b.data["focus"]=target_task(b,rid)


def register_example(root,state,rid,path,actions,checks,matched):
    """Only a first case whose own delta is confirmed is eligible for reuse."""
    if not state.get("flow"):
        return
    with edit(root,state) as b:
        need(not b.data["pending"],"上次发令效果待核，先核实再生成")
        if matched and actions:
            b.data["batch"][rid]=dict(path=path.name,epoch=b.epoch,actions=actions,checks=checks,
                                      status="首例已核",confirmed=0,first=1)
        elif actions:
            b.history("candidate",task=rid,path=path.name,matched=matched)


def run_permit(root,state,specs,args):
    """A raw subprocess is opaque. Only an unchanged first-case template is managed end to end."""
    import shutil
    import sys
    from review_template import usage
    active(root,state,allow_unbound=True)
    need(args.id and args.cmd,"受管命令需给 --id 和本次命令")
    rid=args.id[0]
    b=load(root,state)
    if not state.get("identity") and b.data.get("readiness"):
        need(b.data["readiness"]["ready"],"系统尚未就绪，先执行 ready 核实")
    need(not b.data["pending"],"尚有已发未核动作，先读回")
    from review_verification import enabled
    if enabled(state):
        need(not getattr(args,"external",False),"本版外部命令不能替代逐步回读，用 script 执行自写 Python")
    cmd=args.cmd
    pos=2 if cmd[1:2]==["-B"] else 1
    script=cmd[pos] if pos<len(cmd) else ""
    python=shutil.which(cmd[0])
    direct=bool(python and Path(python).resolve()==Path(sys.executable).resolve())
    meta=usage(root,state,rid,script) if direct and script else {}
    if meta.get("kind")=="example" and not meta.get("edited"):
        need(meta.get("epoch")==b.epoch,"首例现场已变，重新验证主评本机首例")
        return None
    need(not enabled(state),"仅放行已验原样模板。自写动作请使用 script")
    if Path(cmd[0]).name in ("hdc","adb"):
        selector="-t" if Path(cmd[0]).name=="hdc" else "-s"
        need(cmd[1:3]==[selector,state["serial"]] and selector not in cmd[3:],
             "外部首例机位与本单不符")
    need(all(m.hard(specs[k]) for k in args.id) or
         (state.get("identity") and not m.unmet_gates(state,specs,root=root)),
         "未绑定或硬门槛未通过，只允许准备本单硬门槛")
    if state["flow"]=="observe":
        with edit(root,state) as current:
            current.history("would_block",task=rid,reason="未纳入受管子步的命令")
        return None
    need(getattr(args,"external",False) and m.text(args.manual_reason),
         "未覆盖的命令不会按批量放行。首选 act、segment、repeat。确需独立单次操作用 --external 与 --manual-reason，之后先读回")
    # This is a declared exception, never a global sandbox for an arbitrary shell.
    operation=Operation(root,state,specs)
    ref=operation.prepare(rid,"external",["*"],None,leave=True,unbound=not state.get("identity"),
                          target=digest(cmd),premise="host_launch",exception={"why":args.manual_reason})
    operation.sending(ref)
    return ref


def not_launched(root,state,ref):
    """Only a failed Popen proves that the external program never ran."""
    with edit(root,state) as b:
        op=b.data["ops"][ref]
        if b.data["pending"]!=ref or op["status"]!="uncertain":
            return
        op.update(status="not_sent",reason="外部程序未启动，未发令",ended=m.now())
        b.data["pending"]=None
        if op["epoch"]==b.epoch:
            b.attempt(op["task"],op["target"],op["method"],op["premise"],outcome="empty")


def checkpoint(root,state,rid,latest):
    with edit(root,state) as b:
        batch=b.data["batch"].get(rid)
        if batch and latest:
            batch.update({k:latest[k] for k in ("confirmed","unconfirmed","status","node","reason","attempted")
                          if k in latest})
            if latest.get("status")=="暂停":
                notice(b,rid,"批量在首次差异处暂停，保留已核前缀。核原件后再恢复",kind="batch")
            if latest.get("status")=="完成":
                for n in b.data["notices"].values():
                    if n.get("kind")=="batch" and rid in b.tasks[n["task"]]["ids"]:
                        n["resolved"]=True

def ready(root,state,device):
    """Cold boot may expose HDC long before the package manager has an active user."""
    import re
    from review_device import Device
    active(root,state,allow_unbound=True)
    generation=load(root,state).data["control"]
    def guard():
        authorized(root,state,allow_unbound=True)
        need(load(root,state).data["control"]==generation,"已交机，停止就绪检查")
    bridge=Device(device,state,guard)
    boot=user=False
    reason=""
    try:
        if device=="hdc":
            boot=bridge.shell("param","get","bootevent.boot.completed").strip()==b"true"
            if boot:
                user=bool(re.search(rb"(?m)^ID:\s*\d+:",bridge.shell("bm","dump","-a")))
        else:
            boot=bridge.shell("getprop","sys.boot_completed").strip()==b"1"
            if boot:
                user=bridge.shell("am","get-current-user").strip().isdigit()
    except (OSError,RuntimeError) as exc:
        reason=str(exc)[:160]
    guard()
    data=dict(ready=boot and user,boot=boot,user=user,device=device,serial=state["serial"],at=m.now())
    if not data["ready"]:
        data["reason"]=reason or "启动或用户尚未就绪，先核系统状态，暂不安装或判产品失败"
    with edit(root,state) as b:
        b.data["readiness"]=data
        b.history("readiness",**data)
    return data

def dismiss(root,state,specs,args):
    """Allow a verified Cancel and then a distinct Exit without replaying the input."""
    from review_device import Device
    from review_targets import Layout,LIMIT
    op=Operation(root,state,specs)
    need(args.package!=state["pkg"] and args.device=="hdc","只处理本包以外的临时窗口")
    def guard():
        b=load(root,state)
        op.guard(b)
        need(b.data["pending"]==args.op,"未决动作已变化")
    def target(name):
        path,info=m.evidence_path(root,name,state)
        need(name.startswith("evidence/") and info.st_size<=LIMIT,"只接受本机新树")
        layout=Layout(path.read_text(encoding="utf-8-sig"),args.package)
        need(layout.device=="hdc","需要 HarmonyOS 原件")
        layout.foreground(args.package)
        indexes=layout.index.get(("id",args.control),[])
        need(len(indexes)==1,"无法唯一定位取消按钮")
        choice=layout.choice(indexes[0])
        allowed=("退出应用","Exit app") if prior else ("取消","Cancel")
        need(choice and choice.label in allowed,"只允许先取消再退出，不同意授权")
        return layout.resolve(choice,action=True).center(),choice.label
    def previous(record):
        if "dismissals" in record:
            return record["dismissals"]
        return [record["dismissal"]] if record.get("dismissal") else []
    guard()
    original=load(root,state).data["ops"][args.op]
    prior=previous(original)
    need(original.get("status")=="uncertain" and len(prior)<2 and
         (not prior or (prior[0]["status"]=="sent" and prior[0]["package"]==args.package and
                        prior[0]["control"]!=args.control)) and
         m.evidence_path(root,args.tree,state)[1].st_mtime>=(prior[-1]["at"] if prior else original["issued"]),
         "须核发令后弹窗原件，禁止重复关闭")
    expected=target(args.tree)
    bridge=Device(args.device,state,guard)
    folder=Path(tempfile.mkdtemp(prefix="overlay-",dir=root/"evidence"))
    path=folder/"fresh.json"
    bridge.inspect(path)
    name=str(path.relative_to(root))
    actual=target(name)
    need(actual==expected,"弹窗位置已变，重新核查")
    with edit(root,state) as b:
        op.guard(b)
        record=b.data["ops"][args.op]
        need(b.data["pending"]==args.op and previous(record)==prior,"禁止重复关闭")
        record["dismissals"]=prior+[dict(tree=name,package=args.package,control=args.control,
                                          label=actual[1],at=m.now(),status="uncertain")]
        record.pop("dismissal",None)
    bridge.send("tap",actual[0])
    with edit(root,state) as b:
        b.data["ops"][args.op]["dismissals"][len(prior)].update(status="sent")
    return dict(sent=1,tree=name,reason="已请求取消弹窗，待核原动作。请先读回本包对象")
