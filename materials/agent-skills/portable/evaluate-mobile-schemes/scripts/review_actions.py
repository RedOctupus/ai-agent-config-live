"""One explicit action, same target validation and evidence trail as a segment."""
from pathlib import Path
import tempfile

import mobile_review as m
import review_device
import review_segment as segment
import review_targets as targets
from review_timeline import context

need=m.need


def arguments(parser):
    parser.add_argument("device",choices=("adb","hdc"))
    parser.add_argument("--id",action="append")
    parser.add_argument("--tree",help="本单已有界面树，可直接用 id:…、desc:… 或 text:…")
    parser.add_argument("--page",help="已手操首例的独立页面锚点")
    ops=parser.add_mutually_exclusive_group(required=True)
    ops.add_argument("--inspect",action="store_true",help="只读本包可见树和定位候选")
    for op in ("tap","read","input","ensure"):
        ops.add_argument("--"+op,metavar="REF")
    for op in ("swipe","drag"):
        ops.add_argument("--"+op,metavar=("FROM","TO"),nargs=2)
    parser.add_argument("--match",help="仅筛选 --inspect 输出")
    parser.add_argument("--field",help="--read 的字段，默认为 text")
    parser.add_argument("--value",help="--input 输入值或 --ensure 的 true/false")
    parser.add_argument("--ms",type=int)
    parser.add_argument("--require",action="append",nargs=3,metavar=("REF","FIELD","VALUE"))
    parser.add_argument("--expect",action="append",nargs=3,metavar=("REF","FIELD","VALUE"))
    parser.add_argument("--preserve",action="append",nargs=2,metavar=("REF","FIELD"),
                        help="前后对照本应不变的同一对象字段，变化即保留并停下")
    parser.add_argument("--shot",action="store_true")
    parser.add_argument("--before-shot",action="store_true")
    parser.add_argument("--clip",help="本单正在录制的 capture.json")
    parser.add_argument("--event",help="本题原文动作短语")
    parser.add_argument("--exception",type=Path,help="已校准动作改为单次操作时的本轮例外依据 JSON")


def inspect(root,state,specs,args,ids):
    flow=None
    if state.get("flow"):
        from review_flow_io import Operation
        flow=Operation(root,state,specs)
    def check():
        segment.guard(root,state)
        if flow:
            flow.check_context()
    check()
    dev=review_device.Device(args.device,state,check)
    folder=Path(tempfile.mkdtemp(prefix="inspect-",dir=root/"evidence"))
    path=folder/("layout.xml" if args.device=="adb" else "layout.json")
    at=m.now()
    dev.focus()
    dev.inspect(path)
    check()
    name=str(path.relative_to(root))
    layout,_=targets.sample(root,state,name)
    need(layout.device==args.device,"界面树平台不符")
    layout.foreground(state["pkg"])
    if flow:
        flow.observe(layout,name)
    out=targets.catalog(root,state,name,args.match or "")
    if ids:
        from review_timeline import mark
        out.update(observation=mark(root,state,specs,
                                    "单步读树",ids,[name])["marker"])
    return dict(out,started=at,ended=m.now(),issues=[],sent=0)


def literal(field,value):
    if field in ("text","desc","id","type"):
        return value
    need(value in ("true","false"),"布尔状态填 true 或 false")
    return value=="true"


def config(root,state,args):
    need(args.page,"动作需要 --page，请用独立、稳定的页面锚点")
    choices=None
    if args.tree:
        choices=targets.catalog(root,state,args.tree)["targets"]

    def ref(value):
        if targets.REF.fullmatch(value):
            return value
        name,_,key=value.partition(":")
        need(choices is not None and name in ("text","id","desc") and 0<len(key)<128,
             "请提供本单 ref，或用 --tree 加精确 id: / text: / desc:")
        matched=[row for row in choices if row.get(name)==key]
        need(len(matched)==1 and matched[0].get("ref"),"首例选择器匹配不唯一或不可用")
        return matched[0]["ref"]

    step={}
    for op in ("tap","read","input","ensure","swipe","drag"):
        value=getattr(args,op)
        if value is not None:
            step[op]=[ref(x) for x in value] if isinstance(value,list) else ref(value)
    if "ensure" in step:
        step["checked"]=literal("checked",args.value)
    elif args.value is not None:
        step["value"]=args.value
    for key in ("require","expect"):
        if getattr(args,key):
            step[key]=[[ref(r),field,literal(field,v)] for r,field,v in getattr(args,key)]
    if args.preserve:
        step["preserve"]=[[ref(r),field] for r,field in args.preserve]
    for key in ("field","event","ms"):
        if getattr(args,key) is not None:
            step[key]=getattr(args,key)
    if args.shot:
        step["shot"]=True
    payload=dict(page=ref(args.page),steps=[step],before_shot=args.before_shot)
    if args.clip:
        payload["clip"]=args.clip
    return payload


def invoke(root,state,specs,args):
    ids=context(specs,args.id)
    if state.get("flow"):
        from review_flow_io import active,load
        active(root,state)
        load(root,state)
    segment.guard(root,state)
    m.clock(state)
    need(state.get("identity") and state.get("workflow")=="2.11" and state.get("audit_version"),
         "单步操作需先绑定安装件")
    waiting=m.unmet_gates(state,specs,root=root)
    gate=bool(ids) and all(m.hard(specs[k]) for k in ids)
    need(not state.get("gate_pending") and (not waiting or gate),
         "先核待复核门槛。门槛阶段只可指定硬门槛题号")
    exception=None
    if getattr(args,"exception",None):
        from review_flow import exception_ok
        need(state.get("flow") and not (args.inspect or args.read) and args.exception.is_file(),
             "例外只适用于本轮单次动作，请给文件")
        exception=m.read(args.exception)
        need(exception_ok(exception),"例外需原因、原件、解释及恢复点")
    if args.inspect:
        need(not any([args.tree,args.page,args.field,args.value,args.ms,args.require,args.expect,args.preserve,
                      args.shot,args.before_shot,args.clip,args.event]),"--inspect 仅取树，不接受动作参数")
        if ids:
            from review_task_time import change
            change(root,state,specs,ids)
        return inspect(root,state,specs,args,ids)
    need(not args.match and ids,"单步动作给 --id。--match 只用于读树")
    payload=config(root,state,args)
    return segment.Session(root,state,specs,args.device,ids,payload,gate=gate,exception=exception).run()
