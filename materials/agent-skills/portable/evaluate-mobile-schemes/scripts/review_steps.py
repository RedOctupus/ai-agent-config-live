"""Validate a complete bounded action plan before a device command can be issued."""
import re

from mobile_review import hard, need
from review_guidance import excerpt
from review_targets import FIELDS, References

OPS={"tap","ensure","only","read","swipe","drag","input"}
COMMON={"event","ids","page","require","expect","shot","independent","refresh","preserve"}
EXTRA={"ensure":{"checked"},"only":{"select"},"read":{"field"},
       "swipe":{"ms"},"drag":{"ms"},"input":{"value"}}


def integer(value,lo,hi):
    return type(value) is int and lo<=value<=hi


def validate(root,state,specs,device,ids,payload,*,gate=False):
    need(isinstance(ids,list) and ids and all(k in specs and hard(specs[k])==gate for k in ids)
         and len(set(ids))==len(ids),"请指定本单硬门槛通过后的业务题，不重复题号")
    need(isinstance(payload,dict) and not set(payload)-{"page","steps","repeat","max_gap_ms","before_shot","clip"},
         "只支持 page、steps、repeat、max_gap_ms、before_shot 和 clip")
    repeat=payload.get("repeat",1)
    steps=payload.get("steps")
    need(integer(repeat,1,100) and isinstance(steps,list) and
         1<=len(steps)*repeat<=300,"本段需要 1–300 步，repeat 1–100")
    need(type(payload.get("before_shot",False)) is bool,"before_shot 填布尔值")
    if "clip" in payload:
        need(isinstance(payload["clip"],str) and payload["clip"],"clip 应为本次录屏回执路径，不用时省略")
    need("max_gap_ms" not in payload or integer(payload["max_gap_ms"],1,180000),"max_gap_ms 需为正整数毫秒")
    cache=References(root,state,device)
    refs={}

    def bind(ref):
        if not isinstance(ref,str):
            raise ValueError("请使用 targets 给出的对象引用")
        if ref not in refs:
            refs[ref]=cache.get(ref)
        return refs[ref]

    if "page" in payload:
        bind(payload["page"])
    validated=[]
    for pos,row in enumerate(steps,1):
        need(isinstance(row,dict) and len(OPS.intersection(row))==1,f"第 {pos} 步需要一个受支持的动作")
        op,=OPS.intersection(row)
        need(set(row)<=(COMMON|{op}|EXTRA.get(op,set())),f"第 {pos} 步参数不符")
        members=row.get("ids",ids)
        need(isinstance(members,list) and members and set(members)<=set(ids) and
             len(set(members))==len(members),"步骤题号须是本段题号的非空子集")
        if "event" in row:
            need(any(excerpt(specs[k],row["event"]) for k in members),"event 请摘取对应题目的原文短语")
        for flag in ("shot","refresh","independent"):
            need(type(row.get(flag,False)) is bool,flag+" 填布尔值")
        need(not row.get("independent") or (row.get("expect") and op in ("tap","drag","swipe","read")),
             "independent 仅用于有观察条件的独立动作")
        page=row.get("page",payload.get("page"))
        parent=bind(page)
        target=row[op]
        if op in ("swipe","drag","only"):
            size=(2,32) if op=="only" else (2,2)
            need(isinstance(target,list) and size[0]<=len(target)<=size[1],"需要目标对象列表")
            choices=[bind(ref) for ref in target]
            need(len(set(c.object_key() for c in choices))==len(target),"同组对象重复")
            if op=="only":
                need(row.get("select") in target,"select 须在本组选项中")
            else:
                need(integer(row.get("ms",600),50,3000),"手势时长须为 50–3000 毫秒")
                need(op!="drag" or device=="adb","hdc 请单独校准拖动，勿拿滑动代替")
        else:
            choices=[bind(target)]
        need(all(c.object_key()!=parent.object_key() for c in choices),"请另选独立页面锚点")
        if op=="ensure":
            need(type(row.get("checked")) is bool,"ensure 需要布尔值 checked")
        if op=="read":
            need(row.get("field","text") in FIELDS,"观察属性不支持")
        if op=="input":
            value=row.get("value")
            need(isinstance(value,str) and re.fullmatch(r"[a-zA-Z0-9 _.]{1,160}",value) and
                 (device=="adb" or " " not in value),"只填短 ASCII，含空格限 adb。其他输入走本包方法")
        if "preserve" in row:
            protected=row["preserve"]
            need(isinstance(protected,list) and 1<=len(protected)<=32 and not row.get("independent"),
                 "副作用检查需给同一现场的保护字段，不可略过变化")
            for pair in protected:
                need(isinstance(pair,list) and len(pair)==2 and pair[1] in FIELDS,
                     "preserve 用 [[ref,字段]]")
                bind(pair[0])
        for key in ("require","expect"):
            if key not in row:
                continue
            conditions=row[key]
            need(isinstance(conditions,list) and 1<=len(conditions)<=32,"观察条件用非空数组")
            for condition in conditions:
                need(isinstance(condition,list) and len(condition)==3,"条件使用 [ref,字段,值]")
                ref,field,want=condition
                bind(ref)
                need(field in FIELDS and
                     ((field in ("text","desc","id","type") and isinstance(want,str) and len(want)<=512)
                      or (field not in ("text","desc","id","type") and type(want) is bool)),
                     "条件的字段或值类型不符")
        validated.append(dict(row,op=op,page=page,ids=members))
    return refs,[dict(node,cycle=i+1) for i in range(repeat) for node in validated]
