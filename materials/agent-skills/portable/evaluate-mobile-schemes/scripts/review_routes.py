"""Case-specific action adapters. Data only, validated at publication and pinned once per segment."""
import re

import mobile_review as m
import review_workspace as store
from review_guidance import INVALID
from review_objections import digest,scope
from review_targets import FIELDS,LIMIT,Layout,sample

need=m.need
NAME=re.compile(r"[a-z][a-z0-9_-]{0,47}")
TRIAL=("before","after","variant","counter")
BOOL=set(FIELDS)-{"text","id","desc","type"}


def key(selector):
    need(isinstance(selector,str) and selector.isprintable() and len(selector)<=132,"方法须给精确可见锚点")
    k,sep,v=selector.partition(":")
    need(sep and k in ("id","desc","text") and v.strip(),"方法锚点只用 id:、desc: 或 text:")
    return k,v


def select(layout,selector,*,allow_absent=False):
    indices=layout.index.get(key(selector),[])
    if not indices and allow_absent:
        return None
    need(len(indices)==1,"本包方法锚点不再唯一，请核实现场")
    choice=layout.choice(indices[0])
    return layout.resolve(choice,stable=True)


def matches(layout,rule):
    selector,field,value=rule
    obj=select(layout,selector,allow_absent=True)
    return obj is not None and obj.value(field)==value


def identity(node):
    return [node.value(f) for f in ("id","text","desc","type","clickable","enabled")]


def ready(layout,rule):
    page=select(layout,rule["page"])
    obj=select(layout,rule["target"])
    need(page is not obj and obj.enabled is True,"页面锚点重合或目标未启用")
    label=rule.get("label",False)
    need(obj.value("clickable") is (not label),"可点击状态与方法不符")
    if label:
        need(obj.text or obj.value("desc"),"标签打法须有稳定文字")
    nodes=[page,obj]
    if rule["op"]!="tap":
        end=select(layout,rule["to"])
        need(end is not page and end.enabled is True and end.center()!=obj.center(),"方法手势终点无效")
        nodes.append(end)
    need(not matches(layout,rule["result"]),"动作前已符合预期，请先核对对象和前提")
    return nodes


def schema(state,specs,rule):
    required={"name","ids","device","op","page","target","result","tests","serial","artifact"}
    need(isinstance(rule,dict) and required<=set(rule)<=required|{"to","ms","label"},"方法字段缺失或不支持")
    need(isinstance(rule["name"],str) and NAME.fullmatch(rule["name"]),"方法名用短英文")
    ids=rule["ids"]
    need(isinstance(ids,list) and ids and len(set(ids))==len(ids) and
         all(k in specs and not m.hard(specs[k]) for k in ids),"方法仅作用于本包明确业务题")
    device,op=rule["device"],rule["op"]
    need(device in ("adb","hdc") and (op in ("tap","swipe") or op=="drag" and device=="adb"),
         "只支持已校准的本平台动作")
    if op=="tap":
        need(type(rule.get("label",False)) is bool and "ms" not in rule and "to" not in rule,
             "点击只可增设标签命中")
    else:
        need("label" not in rule and "to" in rule and type(rule.get("ms")) is int and 50<=rule["ms"]<=3000,
             "手势需给终点和校准时长")
        key(rule["to"])
    key(rule["page"])
    key(rule["target"])
    cond=rule["result"]
    need(isinstance(cond,list) and len(cond)==3 and cond[1] in FIELDS and
         (type(cond[2]) is bool if cond[1] in BOOL else isinstance(cond[2],str) and len(cond[2])<=512),
         "需要结果 [精确锚点, 字段, 目标值]")
    key(cond[0])
    samples=rule["tests"]
    need(isinstance(samples,dict) and set(samples)==set(TRIAL) and
         all(isinstance(v,str) for v in samples.values()),"需要动作前后、变化场景和反例四棵树")
    independent=rule["serial"]!=state["serial"]
    prefix="samples/" if independent else "evidence/"
    need(isinstance(rule["serial"],str) and rule["serial"].strip() and
         all(v.startswith(prefix) for v in samples.values()),"本单和独立机位样本不得混用")
    need(state.get("identity") and rule["artifact"]==state["identity"]["sha"],"本包安装件摘要不符")


def validate(root,state,specs,rule):
    schema(state,specs,rule)
    layouts={}
    hashes={}
    for name,source in rule["tests"].items():
        if source.startswith("evidence/"):
            layout,info=sample(root,state,source)
            hashes[name]=info["sha256"]
        else:
            from review_probe import validate as check_probe
            path,sha=check_probe(root,state,source,serial=rule["serial"],device=rule["device"])
            need(path.stat().st_size<=LIMIT,"独立探索树过大")
            layout=Layout(path.read_text(encoding="utf-8-sig"),state["pkg"])
            need(m.sha(path)==sha,"样本已变动")
            hashes[name]=sha
        need(layout.device==rule["device"],"方法样本平台不匹配")
        layout.foreground(state["pkg"])
        layouts[name]=layout
    need(len(set(hashes.values()))==4,"四个测试须提供各自原件")
    nodes=ready(layouts["before"],rule)
    changed=ready(layouts["variant"],rule)
    stable=list(map(identity,nodes))
    need(stable==list(map(identity,changed)),"变化场景操作对象不一致")
    def signature(layout):
        return [[identity(n),n.attrs.get("bounds"),n.value("checked"),n.value("selected")] for n in layout.nodes]
    need(signature(layouts["before"])!=signature(layouts["variant"]),"变化场景不能仅换文件或格式")
    need(matches(layouts["after"],rule["result"]),"正确结果没有回读成功")
    try:
        neg=ready(layouts["counter"],rule)
    except ValueError:
        pass
    else:
        need(stable!=list(map(identity,neg)),"反例仍可命中，方法不可发布")
    data=dict(rule=rule,stable=stable,hashes=hashes,scope=scope(state),start=state["start"])
    return dict(data,version=digest(data)[:16])


def publish(root,state,specs,rule):
    store.active(root,state)
    entry=validate(root,state,specs,rule)
    with store.edit(root,state,"routes",live=True) as rows:
        for name,other in rows.items():
            prev=other["rule"]
            need(name==rule["name"] or any(prev[k]!=rule[k] for k in ("page","target","device","op"))
                 or set(prev["ids"]).isdisjoint(rule["ids"]),"方法匹配冲突，更新原方法或撤回")
        rows[rule["name"]]=entry
    return describe(entry)


def retire(root,state,name,version):
    with store.edit(root,state,"routes") as rows:
        need(name in rows and rows[name]["version"]==version,"版本已变化，请重查")
        del rows[name]
    return dict(retired=name,version=version)


def describe(entry):
    return dict({k:v for k,v in entry["rule"].items()
                 if k in ("name","ids","device","page","op","target","label","ms","to","result")},
                version=entry["version"])


def available(root,state,specs,ids=(),*,pin=False,device=None):
    if not state.get("workflow_release") or not state.get("identity"):
        return [],[]
    out=[]
    warnings=[]
    try:
        rows=store.read(root,state,"routes")
        for name,entry in rows.items():
            try:
                rule=entry["rule"]
                schema(state,specs,rule)
                need(name==rule["name"] and entry["scope"]==scope(state) and entry["start"]==state["start"]
                     and digest({k:v for k,v in entry.items() if k!="version"})[:16]==entry["version"],
                     "方法版本不适用")
                if device and rule["device"]!=device or ids and set(rule["ids"]).isdisjoint(ids):
                    continue
                if pin:
                    need(validate(root,state,specs,rule)==entry,"方法验证材料已变化")
                out.append(entry)
            except INVALID as exc:
                warnings.append(str(exc)[:100])
    except INVALID as exc:
        warnings.append(str(exc)[:100])
    return out,warnings


def choose(pinned,layout,row,anchor,obj,end=None):
    candidates=[]
    for entry in pinned:
        rule=entry["rule"]
        if rule["op"]!=row["op"] or set(rule["ids"]).isdisjoint(row["ids"]):
            continue
        if key(rule["page"]) not in anchor.keys() or key(rule["target"]) not in obj.keys():
            continue
        if end and (key(rule["to"]) not in end.keys() or "ms" in row and row["ms"]!=rule["ms"]):
            continue
        selected=ready(layout,rule)
        need(selected[0] is anchor and selected[1] is obj and (not end or selected[2] is end)
             and entry["stable"]==list(map(identity,selected)),"方法适用前提已变，请核实本包当前对象")
        candidates.append(entry)
    need(len(candidates)<2,"同时命中多个本包方法，交还主评选择")
    return candidates[0] if candidates else None
