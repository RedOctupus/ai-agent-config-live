"""Supervised business-effect loop for generated steps or a lead's own callable.

Use under review_mobile run --id RID --node NAME -- python3 -B FILE --go.
No support code is imported. Only the operator's own explicitly run script can supply a callable.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import mobile_review as m
import review_checkpoints as checkpoints
import review_device as devices
import review_effects as effects
import review_routes as routes
import review_segment as segment
import review_steps as steps
import review_targets as targets
import review_task_time as timing
import review_template as template
import review_timeline as timeline
from review_objections import digest

need = m.need


def options(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--go",action="store_true",help="已核本包动作、输入、预期和副作用，明确执行")
    p.add_argument("--resume",action="store_true",help="核上次进度和当前现场后续跑")
    p.add_argument("--verified",type=int,help="手核未决动作后，连续已生效的累计项数")
    p.add_argument("--retry",action="store_true",help="已核未确认后缀均未生效，允许再次发送")
    p.add_argument("--stop-after",type=int,help="在本次新增 N 个核实项后交还控制")
    p.add_argument("--batch",type=int,default=10,help="每批上限 1–20。逐次核实用 1")
    p.add_argument("--settle-ms",type=int,default=0,help="末次动作到回读的已校准等待，0–10000 毫秒")
    p.add_argument("--clip",help="本次正在录制的回执")
    p.add_argument("--check",action="append",help=effects.HELP)
    p.add_argument("--cap",type=int,help="实际列表上限，需要 count 和 latest")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--times",type=int)
    group.add_argument("--values",nargs="+")
    a = p.parse_args(argv)
    need(a.go, "尚未启动。核实模板和结果条件后加 --go")
    need(1<=a.batch<=20 and 0<=a.settle_ms<=10000 and
         (a.stop_after is None or 1<=a.stop_after<=1000), "批量、等待或本次上限异常")
    need(a.resume or a.verified is None and not a.retry, "未决项仅可在 --resume 时核对")
    need(not a.retry or a.verified is not None, "重发须先显式给出 --verified，禁止猜测进度")
    if a.times is not None:
        need(1<=a.times<=1000, "--times 范围 1–1000")
        a.values = list(range(1,a.times+1))
    return a


def materialize(action, value, clip):
    config = deepcopy(action)
    need("clip" not in config, "录屏用 --clip 传入，不写死在模板中")
    if clip:
        config["clip"] = clip
    for step in config["steps"]:
        if step.get("value")=="$input":
            need(m.text(value),"模板需要非空文本输入，使用 --values 给新输入")
            step["value"] = value
        for name in ("require","expect"):
            for test in step.get(name,[]):
                if test[2]=="$input":
                    test[2] = value
    return config


def context():
    raw = os.environ.get("MOBILE_REVIEW_RUN")
    need(raw, "请用 review_mobile run --id 题号 --node 节点名 -- python3 -B 脚本 --go")
    ctx = json.loads(raw)
    need(os.getppid()==ctx["pid"] and m.now()<ctx["until"], "须由本轮 run 直接启动，禁止脱离看护")
    root = Path(ctx["root"])
    need(root.resolve()==root and all(not (root/d).is_symlink() for d in ("review","evidence",".review.lock")),
         "本单目录异常")
    return ctx,root


def check_trees(before, after, *, check, value=None, cap=None):
    """Attach a single local observation to a supervised script. No device calls or automatic retry."""
    ctx,root = context()
    rid = ctx["id"]
    state,specs = m.snapshot(root,deep=True)
    template.eligible(root,state,specs,rid)
    need(before!=after and (value is None or isinstance(value,str) and 0<len(value)<=512),
         "提供本轮两个不同的原件路径和可选的单个非敏感输入")
    need(m.evidence_path(root,before,state)[1].st_mtime_ns<=m.evidence_path(root,after,state)[1].st_mtime_ns,
         "操作前后的原件顺序不符")
    rules = effects.parse(check,cap)
    pair = [targets.sample(root,state,f) for f in (before,after)]
    need(pair[0][0].device==pair[1][0].device,"两份树的平台不符")
    proof = {info["source"]:info["sha256"] for _,info in pair}
    result = dict(id=rid,node=ctx["node"],checks=check,proof=proof,matched=False)
    try:
        for layout,_ in pair:
            layout.foreground(state["pkg"])
        one,two = [effects.observe(layout,rules) for layout,_ in pair]
        result.update(before=one,after=two)
        effects.ready(rules,one,[value],cap)
        gaps = effects.compare(rules,one,two,[value],cap)
        result.update(gaps=gaps,matched=not gaps)
    except ValueError as exc:
        result.update(reason=str(exc)[:260])
    segment.guard(root,state)
    need(all(m.evidence(root,f,state)==h for f,h in proof.items()),"核对期间原件变化")
    path = Path(tempfile.mkdtemp(prefix="effect-",dir=root/"evidence"))/"check.json"
    m.write(path,result)
    result["last"] = str(path.relative_to(root))
    tag = "条件命中" if result["matched"] else "差异待核"
    result["marker"] = timeline.mark(root,state,specs,"单次核对 "+tag,[rid],[result["last"],*proof])["marker"]
    return result


class Loop:
    def __init__(self,action,inputs,checks,device,args,*,cap,rid,binding,sources,needs_clip,grouped):
        self.args = a = args
        self.ctx,self.root = context()
        self.rid = self.ctx["id"]
        self.state,self.specs = m.snapshot(self.root,deep=True)
        template.eligible(self.root,self.state,self.specs,self.rid)
        self.flow=None
        if self.state.get("flow"):
            from review_flow_io import Operation
            self.flow=Operation(self.root,self.state,self.specs)
        need(device in ("adb","hdc") and (rid is None or rid==self.rid),"题号或平台不符")
        need(binding is None or binding==template.binding(self.state,self.rid),"模板不属于当前题、安装件或时间窗")
        need(not needs_clip or a.clip,"首例含录屏，请显式给本次 --clip")
        self.device = device
        self.action = action
        self.custom = callable(action)
        usage = template.usage(self.root,self.state,self.rid,sys.argv[0])
        if self.state.get("flow")=="enforce":
            need(not self.custom and sources and usage.get("kind")=="example" and not usage.get("edited"),
                 "受管批量须关联本机首例，并逐个确认操作效果")
        need(usage.get("kind")!="blank" or usage.get("edited"), "请先在空模板中填入单次动作")
        self.grouped = grouped
        need(self.custom or isinstance(action,dict) and not grouped,"给单次函数或已验证的步骤")
        self.inputs = a.values if a.values is not None else list(inputs)
        self.checks = a.check or checks
        self.cap = a.cap if a.cap is not None else cap
        self.rules = effects.parse(self.checks,self.cap)
        if any(op=="cycle" for op,*_ in self.rules):
            need(sources and not self.custom and usage.get("kind")=="example" and not usage.get("edited"),
                 "往返只用本机已核分段原样执行")
        self.protected = {}
        if sources:
            original,cfg,_,versions,_,before,after = template.example(
                self.root,self.state,self.specs,self.rid,list(sources))
            need(original==device and versions==sources,"首例回执变化，先核对本轮原件")
            first = template.trial(before,after,self.checks,self.cap,cfg,
                                   refs=targets.References(self.root,self.state,device))
            need(first["matched"],"首例未能证实拟用条件，先核对选择范围、对象与条件。"+
                 str(first.get("reason") or first.get("gaps"))[:260])
            for op,obj,field,_ in self.rules:
                if op in ("same","cycle"):
                    key = obj+"@"+field
                    self.protected[key] = first["after"][key]
        need(1<=len(self.inputs)<=1000 and all(type(v) is int or
             isinstance(v,str) and v.isprintable() and 0<len(v)<=512 for v in self.inputs),
             "给 1–1000 个非敏感的短文本或整数输入，可用 --times 或 --values")
        if any(op=="latest" for op,*_ in self.rules):
            need(all(m.text(v) for v in self.inputs), "latest 需真实输入值，不能用循环序号")
            if any(op=="count" for op,*_ in self.rules):
                need(len(set(self.inputs))==len(self.inputs),"增长和重复词重排分开核实")
        if not self.custom:
            config = materialize(action,self.inputs[0],a.clip)
            need(config.get("repeat",1)==1 and all(not s.get("independent") for s in config["steps"]),
                 "每次只给一轮，不允许忽略异常")
            steps.validate(self.root,self.state,self.specs,device,[self.rid],config)
            if any(s.get("value")=="$input" for s in action["steps"]):
                import re
                need(all(isinstance(v,str) and re.fullmatch(r"[a-zA-Z0-9 _.]{1,160}",v) and
                     (device=="adb" or " " not in v) for v in self.inputs),"通用输入范围不符，请按本包校准")
        self.pinned = routes.available(self.root,self.state,self.specs,[self.rid],pin=True,device=device)
        self.clip_start = None
        self.guard()
        self.bridge = devices.Device(device,self.state,self.guard)
        plan = digest([device,self.inputs,self.checks,self.cap,sources,needs_clip,
                       "callback" if self.custom else self.action,self.grouped])
        self.journal = checkpoints.Journal(self.root,self.state,self.specs,self.rid,
                                            self.ctx["node"],plan,len(self.inputs),a.resume)
        self.data = self.journal.data
        self.data.update(clip=a.clip)
        self.data["mode"] = ("callback" if self.custom else "steps")
        self.data["template"] = usage
        self.sequence = 0
        self.pre_send = None
        self.drift = []
        self.parts = []
        self.raw = None
        self.input_event = self.input_trace = None
        self.sources = {}

    def guard(self):
        segment.guard(self.root,self.state)
        if self.flow:
            self.flow.check_context()
        need(os.getppid()==self.ctx["pid"] and m.now()<self.ctx["until"], "受管时限已到或看护已退出")
        if self.args.clip:
            info = segment.clip_info(self.root,self.state,self.args.clip,self.device,True)
            start = info.get("started")
            need(start is not None and self.clip_start in (None,start),"录屏起点变化")
            self.clip_start = start

    def sample(self, reuse=None):
        self.guard()
        self.raw = None
        if reuse is None:
            self.sequence += 1
            ext = ".xml" if self.device=="adb" else ".json"
            folder = self.journal.directory
            need(folder.resolve()==folder, "批量原件目录异常")
            path = folder/("tree-%04d"%self.sequence + ext)
            need(not path.is_symlink() and not path.exists(),"读树目标冲突")
            self.bridge.focus()
            self.bridge.inspect(path)
            self.guard()
            name = str(path.relative_to(self.root))
        else:
            name = reuse
        self.raw = dict(tree=name,sha=m.evidence(self.root,name,self.state))
        layout, source = targets.sample(self.root,self.state,name)
        need(source["sha256"]==self.raw["sha"] and layout.device==self.device,"本次回读平台或原件异常")
        layout.foreground(self.state["pkg"])
        self.input_trace = effects.input_state(layout,self.input_event)
        values = effects.observe(layout,self.rules)
        return dict(self.raw,values=values)

    def before_send(self, layout, tree, sha):
        """Do not credit a change already visible when locating the first input."""
        self.raw = dict(tree=tree,sha=sha)
        fresh = effects.observe(layout,self.rules)
        self.pre_send = dict(self.raw,values=fresh)
        baseline = self.data["baseline"]["values"]
        self.drift = [dict(field=key,check="before",before=old,expected=old,actual=fresh[key])
                      for key,old in baseline.items() if fresh[key]!=old]
        if self.drift:
            raise segment.Mismatch("发令前现场已变，本轮未发令。核对差异，恢复上次确认状态后再继续")
        self.guard()
        self.journal.intent(self.data["confirmed"]+1)

    def perform(self, value):
        self.guard()
        if self.custom:
            # No inferred success from exit code, True, stdout, taps or loop counters.
            try:
                result = self.action(value)
            except Exception as exc:
                raise ValueError(f"自写动作抛出 {type(exc).__name__}，检查是否已发令") from exc
            need(result is not False, "自写动作报告失败，先核现场，禁止盲重发")
            return None
        config = materialize(self.action,value,self.args.clip)
        session = segment.Session(self.root,self.state,self.specs,self.device,[self.rid],config,
                                  pinned=self.pinned,before_send=self.before_send)
        result = session.run()
        self.parts.append(result["part"])
        self.sources.update(session.files)
        self.input_event = next((e for e in reversed(session.records) if e.get("op")=="input"),None)
        need(not result["issues"] and not result["remaining"] and not result.get("uncertain"),
             result.get("reason") or "分段异常，原件待核")
        need(result["sent"]>0, "未见实际发令，核对是否已满足准备条件")
        return result["last"]["after"]

    def measure(self, reuse):
        if self.args.settle_ms:
            self.guard()
            time.sleep(self.args.settle_ms/1000)
            reuse = None
        return self.sample(reuse)

    def record(self, result, before, after, *, gaps=None, key=False, note=None):
        data = self.data
        row = dict(result=result,checks=self.checks,actions=self.parts,clip=self.args.clip,
                   before=before and before.get("values"),after=after and after.get("values"),gaps=gaps or [])
        if note:
            row["note"] = note
        if self.input_trace:
            row["input_trace"] = data["input_trace"] = self.input_trace
        else:
            data.pop("input_trace",None)
        self.journal.log(row,[before,after],mark=key,sources=self.sources)
        data["gaps"] = gaps or []
        clock = timing.brief(self.root,self.state,self.specs,[self.rid])
        data["task"] = {k:clock[k] for k in ("current","pressure","remaining_s","hint") if k in clock}

    def reconcile(self, sample):
        d,a = self.data,self.args
        base = d.get("baseline")
        known, pending = d["confirmed"],d["pending"]
        if not base:
            need(a.verified is None, "无未决进度可核实")
            d["baseline"] = sample
            return
        if pending==known:
            need(a.verified is None and sample["values"]==base["values"], "现场与上次确认点不符，先还原或核查")
            return
        need(a.verified is not None and known<=a.verified<=pending,
             "存在未决动作。核原件后用 --verified 给出已核实连续前缀总数")
        n = a.verified
        need((n<pending)==a.retry,"仅在核实其后均未生效时加 --retry。未确认的项不会自行重发")
        if n==known:
            need(sample["values"]==base["values"], "现场已变化，不能按未生效恢复")
        else:
            values = self.inputs[known:n]
            effects.ready(self.rules,base["values"],values,self.cap)
            gaps = effects.compare(self.rules,base["values"],sample["values"],values,self.cap)
            d["gaps"] = gaps
            need(not gaps, "现场不支持声明的已生效前缀")
        self.record("主评已核实连续前缀",base,sample,key=True,note=dict(verified=n,retry=a.retry))
        d.update(confirmed=n,pending=n,baseline=sample)
        self.journal.save("已核对",reason="未决项已核对")

    def run(self):
        data = self.data
        before = after = None
        try:
            before = self.sample()
            for field,expected in self.protected.items():
                need(before["values"][field]==expected, field+" 已与首例保护对象不符，发令前先核对当前页面")
            self.reconcile(before)
            data.update(reason="",gaps=[])
            start = data["confirmed"]
            stop = min(len(self.inputs),start+(self.args.stop_after or len(self.inputs)))
            streak = 0
            while data["confirmed"]<stop:
                self.guard()
                lo = data["confirmed"]
                # Generated steps already have a fresh after-tree. Use it on every iteration.
                limit = self.args.batch if self.custom else 1
                size = effects.window(self.rules,before["values"],stop-lo,streak,limit,self.cap)
                values = self.inputs[lo:lo+size]
                effects.ready(self.rules,before["values"],values,self.cap)
                self.parts = []
                self.input_event = self.input_trace = None
                self.sources = {}
                self.raw = after = None
                self.pre_send, self.drift = None, []
                reuse = None
                work = [values] if self.grouped else values
                for i, value in enumerate(work,1):
                    self.guard()
                    if self.custom:
                        self.journal.intent(lo+size if self.grouped else lo+i)
                    try:
                        reuse = self.perform(value)
                    except Exception:
                        # A custom action may have sent input before failing. Preserve one
                        # guarded observation without advancing or retrying the action.
                        if self.custom:
                            try:
                                after = self.sample()
                            except Exception:
                                pass
                        raise
                if not self.custom:
                    before = self.pre_send
                after = self.measure(reuse)
                gaps = effects.compare(self.rules,before["values"],after["values"],values,self.cap,
                                       verified_steps=not self.custom)
                self.record("差异待核" if gaps else "条件命中",before,after,gaps=gaps,
                            key=bool(gaps) or not streak or lo+size==stop or (self.cap is not None and size==1))
                if gaps:
                    self.journal.save("暂停",reason="业务变化与预期不符，核对对象、输入、实际结果及受保护字段")
                    return checkpoints.summary(data)
                data.update(confirmed=lo+size,baseline=after)
                if "first_verified_s" not in data:
                    data["first_verified_s"] = round(m.now()-data["started"],3)
                    if data["template"]:
                        data["template_to_first_s"] = round(m.now()-data["template"]["created"],3)
                self.journal.save("已核对")
                before,after = after,None
                streak += 1
            done = data["confirmed"]==len(self.inputs)
            self.journal.save("完成" if done else "分段暂停",reason="已核声明条件，仍需主评核证" if done else "达到本次操作上限")
        except Exception as exc:
            # No device cleanup or extra probe once the user has taken control.
            why = str(exc)[:260] or type(exc).__name__
            if not m.user_controls(self.root) and not m.manual_stop_pending(self.root):
                try:
                    if self.drift:
                        self.record("发令前差异",data["baseline"],self.pre_send,gaps=self.drift,key=True,note=why)
                    else:
                        self.record("待核",self.pre_send or data.get("baseline"),after or self.raw,key=True,note=why)
                except Exception:
                    why += "。检查记录不完整，保留已有原件"
            self.journal.save("暂停",reason=why)
        return checkpoints.summary(data)


def repeat(action, inputs, *, check, device, cap=None, grouped=False, rid=None, binding=None,
           sources=None, needs_clip=False, argv=None):
    """Pass a single-action function or a bounded group function (grouped=True), without a private loop."""
    try:
        args = options(argv)
        runner = Loop(action,inputs,check,device,args,cap=cap,rid=rid,binding=binding,
                      sources=sources,needs_clip=needs_clip,grouped=grouped)
        result = runner.run()
    except (ValueError,RuntimeError,KeyError,OSError,TypeError,AttributeError,IndexError) as exc:
        result = dict(status="未启动",reason=str(exc)[:260])
    print(json.dumps(result,ensure_ascii=False),flush=True)
    if result["status"]=="未启动":
        raise SystemExit(1)
    # Status 3 stops shell chains even when the journal cannot be read. Only the
    # private one-byte notification exempts this particular exit from tool failures.
    if result["status"]!="完成":
        if "pause_fd" in runner.ctx:
            try:
                os.write(runner.ctx["pause_fd"],b"P")
            except OSError:
                pass
        raise SystemExit(3)
    return result
