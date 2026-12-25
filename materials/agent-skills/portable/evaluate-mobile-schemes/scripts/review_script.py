"""One-use host broker. Only structured requests can reach a case-scoped controller."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile

from mobile_review import need


# Import everything before the one-way OS sandbox. No user code or request is read before installation.
CHILD=r"""
import ctypes, encodings.idna, io, json, math, os, re, socket, subprocess, sys, time
err=ctypes.c_char_p()
policy=b"(version 1)(deny default)(allow sysctl-read)"
if ctypes.CDLL("/usr/lib/libsandbox.1.dylib").sandbox_init(policy,0,ctypes.byref(err))!=0:
    raise SystemExit(83)
def emit(name,value):
    sys.__stdout__.write(json.dumps([name,value],ensure_ascii=False,allow_nan=False)+"\n")
    sys.__stdout__.flush()
def rpc(op,**data):
    emit("request",dict(op=op,**data))
    return json.loads(sys.__stdin__.readline())
def inspect(target=None,*,photo=False):
    args={} if target is None else {"target":target}
    if photo: args["photo"]=True
    return rpc("inspect",**args)
def touch(target,*,bounds,at,context,to=None,ms=None,drag=False,hold_ms=None,via=None,second=None,expect=None,require=None,protect=(),leave=False):
    return rpc("touch",target=target,bounds=bounds,at=at,context=context,to=to,ms=ms,drag=drag,hold_ms=hold_ms,via=via,second=second,
               expect=expect,require=require,protect=protect,leave=leave)
def tap(target,*,expect=None,protect=(),require=None,leave=False,context=None):
    return rpc("tap",target=target,expect=expect,protect=protect,require=require,leave=leave,context=context)
def enter(target,value,*,expect=None,protect=()):
    return rpc("input",target=target,value=value,expect=expect,protect=protect)
def swipe(target,to,*,expect=None,ms=400,protect=()):
    return rpc("swipe",target=target,to=to,ms=ms,expect=expect,protect=protect)
def toggle(target,*,file,field,start,protect):
    return rpc("toggle",target=target,file=file,field=field,start=start,protect=protect,ms=0)
def pulse(target,*,file,field,start,protect,ms=0):
    return rpc("pulse",target=target,file=file,field=field,start=start,protect=protect,ms=ms)
def snapshot(file,*,fields):
    return rpc("snapshot",file=file,fields=fields)
def batch(target,*,field,values,protect):
    return rpc("batch",target=target,field=field,values=list(values),protect=protect)
emit("ready",True)
program=json.loads(sys.__stdin__.readline())
sys.stdout=sys.stderr=io.StringIO()
try:
    env=dict(inspect=inspect,tap=tap,enter=enter,swipe=swipe,touch=touch,batch=batch,pulse=pulse,toggle=toggle,snapshot=snapshot)
    exec(compile(program,"<本单脚本>","exec"),env)
    emit("done",sys.stdout.getvalue()[:4000])
except BaseException as exc:
    emit("error",type(exc).__name__+": "+str(exc)[:300])
"""


def isolate(program,dispatch,guard):
    """No file descriptors except pipes. Abort on host failure before the child gets a reply."""
    need(sys.platform=="darwin","本机无已验证的受限 Python 环境，改用操作入口")
    need(isinstance(program,str) and 0<len(program.encode())<=128*1024,"只接收本单短脚本")
    guard()
    process=[str(Path(sys.executable).resolve()),"-I","-S","-B","-u","-c",CHILD]
    with tempfile.TemporaryDirectory() as cwd, subprocess.Popen(
            process,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            close_fds=True,cwd=cwd,env={"LANG":"en_US.UTF-8"},start_new_session=True) as child:
        with selectors.DefaultSelector() as streams:
            streams.register(child.stdout,selectors.EVENT_READ)
            pending=b""
            ready=False
            try:
                while True:
                    guard()
                    if b"\n" not in pending:
                        if not streams.select(.1):
                            continue
                        more=os.read(child.stdout.fileno(),65536)
                        need(more,"脚本受限进程未就绪或意外退出，未确认的动作不得重发")
                        pending+=more
                        need(len(pending)<=256*1024,"脚本请求过大")
                        continue
                    raw,pending=pending.split(b"\n",1)
                    kind,data=json.loads(raw)
                    if not ready:
                        need(kind=="ready" and data is True,"未确认隔离，拒绝执行")
                        reply=program
                        ready=True
                    elif kind=="done":
                        need(isinstance(data,str),"脚本输出异常")
                        return dict(output=data[:4000])
                    elif kind=="error":
                        raise ValueError("脚本中断 "+str(data)[:320])
                    else:
                        need(kind=="request" and isinstance(data,dict),"仅支持受管操作")
                        reply=dispatch(data)
                    guard()
                    raw=(json.dumps(reply,ensure_ascii=False,allow_nan=False)+"\n").encode()
                    need(len(raw)<256*1024,"回执过大，请缩小单次读取范围")
                    # A child that stops reading must not hold the writer after a takeover.
                    fd=child.stdin.fileno()
                    os.set_blocking(fd,False)
                    streams.register(fd,selectors.EVENT_WRITE)
                    try:
                        import select
                        while raw:
                            guard()
                            if select.select([],[fd],[],.1)[1]:
                                raw=raw[os.write(fd,raw[:4096]):]
                    finally:
                        streams.unregister(fd)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=3)


def gesture(layout,node,request):
    """Coordinates only within a freshly re-identified control, under the same capture guard."""
    import mobile_review as m
    from review_targets import rect,flag
    box=rect(node.attrs.get("bounds"))
    need(layout.device in ("adb","hdc") and node.enabled is True and not node.private and box and
         box==request.get("bounds") and all(type(n) is int for n in request["bounds"]),
         "目标范围变化或不可用，先按本机 inspect 核对控件边界")
    need(node.value("clickable") or flag(node.attrs.get("long-clickable")) or
         flag(node.attrs.get("scrollable")) or node.value("type") in ("android.view.SurfaceView","android.view.View") or
         (layout.device=="hdc" and node.value("type") in ("Canvas","XComponent","Stack")),
         "该对象没有可验证的触控区域")
    need(m.text(request.get("context")) and len(request["context"])<=240,
         "指出画面中的实际对象和要验证的结果")
    def within(point):
        need(isinstance(point,list) and len(point)==2 and all(type(n) is int for n in point)
             and box[0]<point[0]<box[2] and box[1]<point[1]<box[3],"触点须在同一实际控件内部")
        return tuple(point)
    start=within(request["at"])
    end=within(request["to"]) if request.get("to") is not None else None
    ms=request.get("ms")
    drag=request.get("drag",False)
    need(type(drag) is bool and (not drag or end and end!=start),"拖放须有同区域的不同落点")
    hold=request.get("hold_ms")
    need(hold is None or (drag and type(hold) is int and 500<=hold<=2500),
         "hold_ms 仅适用于 drag=True，按住 500–2500 毫秒")
    via,second=request.get("via"),request.get("second")
    extra=via if via is not None else second
    path=[start,end or start]
    op="drag" if drag else "swipe" if end or ms is not None else "tap"
    tracks=[path]
    if extra is not None:
        from review_gestures import shape
        need(end and not drag and (via is None or second is None) and isinstance(extra,list),
             "连续拖动或双指只能选一项，必须有终点，不和长按混用")
        need((1<=len(extra)<=6 if via is not None else len(extra)==2),"连续轨迹需 1–6 个拐点，第二指需起落两点")
        extra=tuple(within(p) for p in extra)
        shape(start,end,extra if via is not None else None,extra if second is not None else None)
        if via is not None:
            path[1:1]=extra
            op="path"
        else:
            tracks.append(extra)
            op="pinch"
    if end and ms is None:
        ms=700 if extra or (drag and layout.device=="hdc") else 400
    if ms is not None:
        minimum=100 if extra else 500 if not end or end==start or drag and layout.device=="hdc" else 80
        need(type(ms) is int and minimum<=ms<=2500,f"手势时长需在 {minimum}–2500 毫秒范围内")
        end=end or start
    for i,other in enumerate(layout.nodes):
        if other is node or i in node.parents:
            continue
        area=rect(other.attrs.get("bounds"))
        if area and any(all(min(p,q)<area[n+2] and max(p,q)>=area[n]
                            for n,(p,q) in enumerate(zip(a,b)))
                        for track in tracks for a,b in zip(track,track[1:])):
            need(False,"手势经过另一控件，先核对遮挡及应用区域")
    return op,start,end,((ms,extra) if extra else ms)


class Controller:
    """Re-identify every target and check every promised change on the assigned device."""
    def __init__(self,root,state,specs,rid,kind,*,assistant=None,unshared=None):
        from review_flow_io import Operation,active
        from review_verification import enabled
        from review_lane import Capture
        import review_device
        import mobile_review as m
        need(enabled(state) and rid in specs and state.get("identity"),"需要本轮受管题号及已核安装件")
        active(root,state)
        self.lead=root
        self.assistant=assistant
        self.root=root
        self.state=state
        self.specs=specs
        self.ids=[rid]
        self.rid=rid
        self.kind=kind
        self.flow=Operation(root,state,specs)
        if assistant:
            from review_explore import Explorer
            self.flow=Explorer(root,state,specs,assistant,unshared=unshared)
            self.state=self.flow.state
            self.root=self.flow.root
        else:
            need(m.hard(specs[rid]) or not m.unmet_gates(state,specs,root=root),"先验证硬门槛")
            from review_task_time import change
            change(root,state,specs,self.ids)
        self.device=review_device.Device(kind,self.state,self.check)
        self.capture=Capture(self)
        self.folder=Path(tempfile.mkdtemp(prefix="script-",dir=self.root/"evidence"))
        self.layout=self.tree=None
        self.records=[]
        self.reads=0
        self.confirmed=0
        self.first=None
        self.batch=None
        self.left=None
        self.grouped=False

    def check(self):
        from review_segment import guard
        guard(self.lead,self.state)
        self.flow.check_context()

    def read(self):
        from review_targets import Layout,LIMIT
        self.check()
        self.device.focus()
        self.reads+=1
        out=self.folder/(str(self.reads)+(".xml" if self.kind=="adb" else ".json"))
        self.device.inspect(out)
        self.check()
        self.device.focus()
        need(out.resolve()==out and out.stat().st_size<=LIMIT,"现场采样异常")
        data=Layout(out.read_text(encoding="utf-8-sig"),self.state["pkg"])
        need(data.device==self.kind,"机位类型不符")
        data.foreground(self.state["pkg"])
        self.layout=data
        self.tree=str(out.relative_to(self.root))
        self.flow.observe(data,self.tree)
        return dict(tree=self.tree,nodes=[dict(node.keys()) for node in data.nodes
                    if node.keys() and not node.private and (not data.require_focus or node.window==data.focused[0])][:100])

    def target(self,selector,action=False):
        need(isinstance(selector,str) and 0<len(selector)<256,"使用唯一的控件文字、id:… 或 desc:…")
        name,sep,key=selector.partition(":")
        if not sep or name not in ("id","text","desc"):
            name,key="text",selector
        hits=self.layout.index.get((name,key),[])
        need(len(hits)==1,f"当前定位命中 {len(hits)} 项，保留现场")
        return self.layout.resolve(self.layout.choice(hits[0]),action=action,stable=True)

    def field(self,selector):
        if selector.startswith("prefix:"):
            value=selector[7:]
            candidates=[n for n in self.layout.nodes if not n.private and n.text and n.text.startswith(value)
                        and (not self.layout.require_focus or n.window==self.layout.focused[0])]
            need(value and len(candidates)==1,"观察对象的文字前缀不唯一")
            return candidates[0].text
        return self.target(selector).text

    def single(self,request):
        import mobile_review as m
        from review_objections import digest
        from review_flow_io import input_gaps
        from review_device import motion_receipt
        op=request["op"]
        target=request["target"]
        expect=request.get("expect") or {}
        before=request.get("require") or {}
        stable=request.get("protect",[])
        need(isinstance(expect,dict) and isinstance(before,dict) and isinstance(stable,list)
             and all(m.text(k) for k in [*stable,*expect,*before])
             and all(m.text(x) for x in [*expect.values(),*before.values()]),"逐轮检查应给出可读字段和期望值")
        need(type(request.get("leave",False)) is bool,"离开现场使用布尔值")
        if not self.records:
            from review_rebind import ensure
            ensure(self.root,self.state,self.device,self.check)
        self.read()
        visual_touch=op=="touch"
        node=self.target(target,action=op not in ("swipe","touch"))
        start=node.center()
        effects=[k+":"+v for k,v in node.keys()]
        endpoint=arg=None
        if visual_touch:
            op,start,endpoint,arg=gesture(self.layout,node,request)
            target+=f"@{start[0]},{start[1]}"
            if endpoint:
                target+=f"→{endpoint[0]},{endpoint[1]}/{arg}"
            if op=="drag":
                hold=request.get("hold_ms") or 650
                target+=f"/hold={hold}"
                if request.get("hold_ms") is not None:
                    arg=(arg,hold)
        elif op=="swipe":
            other=self.target(request["to"])
            endpoint=other.center()
            effects.extend(k+":"+v for k,v in other.keys())
            arg=request["ms"]
            need(type(arg) is int and 80<=arg<=2500,"拖动时间超出范围")
        if op=="input":
            arg=request["value"]
            need(node.value("type") in ("android.widget.EditText","TextInput","TextArea") and
                 not input_gaps(node.text,node.value("focused")) and m.text(arg),"先核空白、可编辑且已聚焦的目标")
        for key,value in before.items():
            need(self.field(key)==value,"前提不成立 "+key)
        protected={k:self.field(k) for k in stable}
        prior={k:self.field(k) for k in expect}
        signature=digest([target,op,sorted(expect),sorted(stable),node.value("type"),node.value("id")])
        calibrated=bool(self.first and self.first==signature and expect)
        if calibrated and not self.assistant and self.state.get("workflow_release")=="3.3.1":
            from review_priorities import before_repeat
            from review_flow_io import load
            before_repeat(load(self.root,self.state),self.rid,target)
        if calibrated:
            previous=self.records[-1]
            need(previous["actual"]==prior and previous["preserved"]==protected,
                 "轮间前提变化，未向变化后的对象发令。核对上次末态及当前读回")
        if self.records and self.records[-1]["target"]==target and not calibrated:
            need(m.text(request.get("context")) and self.records[-1].get("context")!=request["context"],
                 "同一对象重复操作先核首例增量，分支不同请注明新前提")
        if expect:
            need(any(prior[k]!=v for k,v in expect.items()),"目标已经满足，未发令。不能把未变的值计作新一轮")
        if calibrated:
            need(stable,"重复同一操作需给保护对象，或先核新的分支前提")
            self.grouped=True
            self.batch="已开始"
        self.check()
        premise=digest([effects,prior,protected,before,endpoint,arg])
        ref=self.flow.prepare(self.rid,op,effects,self.tree,mode="batch" if calibrated else "single",
                              target=target,premise=premise,calibrated=calibrated,leave=request.get("leave",False))
        step=dict(operation=ref,before=self.tree,target=target,expected=next(iter(expect.values()),None),
                  context=request.get("context"),require=before,inputs=expect,prior=prior,protected=protected,
                  signature=signature,calibrated=calibrated)
        self.records.append(step)
        try:
            self.capture.before(step)
            def unchanged():
                for key,value in {**before,**protected,**prior}.items():
                    need(self.field(key)==value,"授权后现场变化，未发令")
                if visual_touch:
                    gesture(self.layout,self.target(request["target"]),request)
            self.capture.confirm([node,other] if op=="swipe" and not visual_touch else [node],unchanged)
            if visual_touch:
                need(step.get("before_image"),"图上手势须先取得本机当次授权图像，未发令")
                step["bounds"]=request["bounds"]
            if op=="pinch" or (op in ("path","drag") and self.kind=="hdc"):
                from review_gestures import ready
                if self.kind=="adb":
                    from review_lane import source
                    self.device.pinch_sha=source(self.root,self.state).get("pinch_sha")
                ready(self.device,op)
            self.device.focus()
            self.flow.sending(ref)
            step["issued"]=m.now()
            transport=self.device.send(op,start,endpoint,arg)
            gesture_record=motion_receipt(op,start,endpoint,arg,transport)
            if gesture_record:
                step["gesture"]=gesture_record
            step["sent"]=m.now()
            current=self.read()
            step["after"]=self.tree
            actual={k:self.field(k) for k in expect}
            fixed={k:self.field(k) for k in stable}
            step.update(actual=actual,value=next(iter(actual.values()),None),preserved=fixed)
            need(fixed==protected,"保护对象变化，保留首个异常")
            need(actual==expect,"实际结果不符，未执行余项")
            if op=="input":
                need(self.field(target)==arg,"输入内容未生效")
            self.first=None
            if expect:
                need(prior!=actual,"结果没有业务变化，不能作为首例")
                self.confirmed+=1
                self.first=signature
                self.batch="已核" if calibrated else "首例已核"
            step["outcome"]="observed" if expect else "sent"
            return dict(current,operation=ref,observed=actual,**({"gesture":gesture_record} if gesture_record else {}))
        except Exception as ex:
            outcome="mismatch" if "after" in step else ("uncertain" if "issued" in step else "blocked")
            step.update(outcome=outcome,reason=str(ex))
            self.batch="暂停"
            raise
        finally:
            self.capture.after(step)
            stalled=bool(expect and step.get("actual")==prior and step.get("preserved")==protected)
            self.flow.complete(ref,step.get("after"),step.get("outcome","unknown"),
                               valid=bool(step.get("after")),reason=step.get("reason"),gesture=step.get("gesture"),
                               **({} if self.assistant else {"no_delta":stalled,"returned":step.get("sent")}))
            with (self.folder/"events.jsonl").open("a") as stream:
                stream.write(json.dumps(step,ensure_ascii=False)+"\n")

    def dispatch(self,request):
        op=request.get("op")
        if op=="inspect":
            seen=self.read()
            if "target" in request:
                from review_targets import rect
                node=self.target(request["target"])
                seen=dict(tree=self.tree,bounds=rect(node.attrs.get("bounds")),enabled=node.enabled,
                          target=request["target"],kind=node.value("type"))
            if request.get("photo"):
                image=self.capture.preview(self.tree)
                if not self.assistant:
                    from review_context_media import selected
                    selected(self.root,self.state,image["image"])
                return dict(image=image["image"],**seen)
            return seen
        if op in ("pulse","toggle"):
            from review_live import pulse
            return pulse(self,request)
        if op=="snapshot":
            from review_live import read
            fields=request["fields"]
            need(isinstance(fields,list) and 1<=len(fields)<=20 and all(isinstance(x,str) for x in fields),
                 "列出所需的公开字段")
            result=read(self,request["file"])
            return dict(file=result["file"],values={k:result["data"][k] for k in fields})
        if op=="batch":
            target,field,values=request["target"],request["field"],request["values"]
            need(isinstance(values,list) and values and all(isinstance(v,str) for v in values) and
                 len(values)==len(set(values)) and request.get("protect"),"批量须提供每轮变化和保护字段")
            self.grouped=len(values)>1
            self.left=len(values)
            for v in values:
                previous=len(self.records)
                try:
                    result=self.single(dict(op="tap",target=target,expect={field:v},protect=request["protect"]))
                finally:
                    if len(self.records)>previous and self.records[-1].get("issued"):
                        self.left-=1
            return result
        extras={"bounds","at","drag","hold_ms","via","second"} if op=="touch" else set()
        need(op in ("tap","swipe","input","touch") and set(request)-extras<={"op","target","expect","require",
             "protect","to","ms","value","leave","context"},"受限脚本只能发出受管的操作请求")
        return self.single(request)

    def run(self,source):
        import mobile_review as m
        from review_guidance import INVALID
        result={}
        try:
            result.update(isolate(source,self.dispatch,self.check))
        except INVALID as exc:
            result["reason"]=str(exc)[:420]
            result["stopped_at"]=len(self.records) or 0
            if self.grouped:
                self.batch="暂停"
        finally:
            result["media"]=self.capture.finish()
        result.update(id=self.rid,attempts=self.records,reads=self.reads,confirmed=self.confirmed,
                      remaining=self.left,batch=self.batch,tree=self.tree,
                      log=str((self.folder/"result.json").relative_to(self.root)))
        if any(r.get("gesture") and not r.get("expected") for r in self.records):
            result["gesture_note"]="confirmed 只计字段校验。自绘手势核 media.video 和对应前后图，sent 只表示发出。"
        m.write(self.folder/"result.json",result)
        if not self.assistant and self.records:
            from review_batch import script_log
            script_log(self,result)
        if os.environ.get("MOBILE_REVIEW_FULL")!="1" and len(self.records)>5:
            # Retain the first calibration, the end of the successful prefix, and any exception.
            kept=[self.records[0],*self.records[-2:]]
            result.update(attempts=kept,more_attempts=len(self.records)-len(kept))
            if result.get("media") and result["media"].get("operations"):
                visible={x["operation"] for x in kept}
                result["media"]=dict(result["media"],operations={
                    k:v for k,v in result["media"]["operations"].items() if k in visible})
        return result



def program(root,path):
    if str(path)=="-":
        return sys.stdin.read(131073)
    candidate=path.absolute()
    need(candidate.resolve()==candidate and candidate.is_relative_to(root) and
         candidate.suffix==".py" and 0<candidate.stat().st_size<=128*1024,
         "脚本须在本角色目录内，或通过标准输入提交")
    return candidate.read_text()
