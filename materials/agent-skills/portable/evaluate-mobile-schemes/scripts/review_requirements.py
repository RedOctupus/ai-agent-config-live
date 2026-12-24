"""Version-bound, product-independent readings of the original rubric (N01).

The two readers receive source(), never the other reader's proposed answer.
This module compares decisions; it cannot certify human or model independence.
"""
from copy import deepcopy
import re

from mobile_review import need, text
from review_objections import digest


def freeze(specs, sha):
    need(specs and re.fullmatch("[a-f0-9]{64}",sha), "缺原量表版本")
    rows={}
    for index,(rid,item) in enumerate(specs.items(),1):
        levels=item.get("anchors")
        need(isinstance(levels,dict) and all(text(levels.get(str(n))) for n in range(4)),
             f"{rid} 缺少 0–3 档原文，须核对版本")
        need(set(levels)=={"0","1","2","3"} and text(item.get("rubric")), f"{rid} 档位或题干异常")
        rows[rid]=dict(position=index,original=deepcopy(item))
    return dict(rubric=sha,items=rows)


def fingerprints(source):
    """Detect field and order changes without exporting any device or scoring state."""
    result={}
    for rid,row in source["items"].items():
        raw=dict(row["original"])
        raw["position"]=row["position"]
        raw.update({"anchors."+k:v for k,v in raw.pop("anchors").items()})
        result[rid]={k:digest(v) for k,v in raw.items()}
    return result


def compare_fields(before,after):
    changes={}
    for rid in dict.fromkeys([*before,*after]):
        a,b=before.get(rid,{}),after.get(rid,{})
        if a!=b:
            changes[rid]=sorted(k for k in a.keys()|b.keys() if k not in a or k not in b or a[k]!=b[k])
    return changes


def diff(before,after):
    return compare_fields(fingerprints(before),fingerprints(after))


def strings(values):
    return isinstance(values,list) and all(text(k) and len(k)<=256 for k in values)


def checked(source,reading):
    need(isinstance(reading,dict) and set(reading)=={"reader","rubric","items"} and
         reading["rubric"]==source["rubric"] and text(reading["reader"]) and
         isinstance(reading["items"],dict) and reading["items"].keys()<=source["items"].keys(),
         "原文版本、独立读者或题号不符")
    for rid,conditions in reading["items"].items():
        original=source["items"][rid]["original"]
        need(isinstance(conditions,list) and conditions, f"{rid} 缺条件")
        keys=set()
        for row in conditions:
            need(isinstance(row,dict) and row.keys()<={
                "key","tier","field","quote","goal","rounds","object","when","sequence",
                "evidence","alternative","requires","ambiguity","scope","exception","kind","media","phases"},
                "只共享量表条件，不接收本包现场、策略或判档")
            k=row.get("key")
            need(text(k) and re.fullmatch(r"[\w-]{1,64}",k) and k not in keys,f"{rid} 条件名缺失或重复")
            keys.add(k)
            tier=row.get("tier")
            need(type(tier) is int and 0<=tier<=3 and text(row.get("goal")), f"{rid} 缺档位或目标")
            field=row.get("field","anchors")
            need(field in ("anchors","action","rubric","evidence"),"只可引用原量表")
            raw=original["anchors"][str(tier)] if field=="anchors" else original.get(field,"")
            choices=raw if isinstance(raw,list) else [raw]
            need(text(row.get("quote")) and any(text(s) and row["quote"] in s for s in choices),
                 f"{rid}.{k} 找不到所引原句")
            need(row.get("kind","state") in ("state","delivery","view","effect","timing"),
                 "按状态、交付、页面、动作效果或时序指定核对方式")
            need(strings(row.get("media",[])) and set(row.get("media",[]))<={"image","video","tree"},
                 "media 限 image、video、tree")
            phases=row.get("phases",[])
            need(strings(phases) and len(phases)==len(set(phases)),"阶段名应按顺序列出且不可重复")
            n=row.get("rounds",1)
            need(type(n) is int and n>=1,"轮数须为正整数")
            for name in ("object","when","sequence","alternative","ambiguity","scope","exception"):
                need(name not in row or text(row[name]),f"{name} 需文字说明")
            need(strings(row.get("requires",[])) and strings(row.get("evidence",[])), "引用或证据格式异常")
        need({c["tier"] for c in conditions}>={2,3},f"{rid} 需覆盖基线和三档")
        active={c["key"] for c in conditions if c["tier"]>=2}
        for row in conditions:
            need(set(row.get("requires",[]))<=active-{row["key"]}, "依赖须指向其他可执行的验证条件")
    return deepcopy(reading)


def structure(rows):
    """Keys are local handles. Only their dependency edges are a condition of the review."""
    identifiers={row["key"]:index for index,row in enumerate(rows)}
    equivalent=[]
    for row in rows:
        item={k:v for k,v in row.items() if k not in ("key","requires")}
        item["requires"]=[identifiers[x] for x in row.get("requires",[])]
        equivalent.append(item)
    return equivalent


def compare(source,first,second=None,decisions=None):
    a=checked(source,first)
    b=checked(source,second) if second is not None else None
    decisions=decisions or {}
    approved,disputes,unreviewed={},{},[]
    for rid in source["items"]:
        x=a["items"].get(rid)
        y=b and b["items"].get(rid)
        if not x or not y or a["reader"]==b["reader"]:
            unreviewed.append(rid)
            continue
        if (x==y or rid not in decisions and structure(x)==structure(y)) and not any(c.get("ambiguity") for c in x):
            approved[rid]=x
        elif rid in decisions:
            decision=decisions[rid]
            need(set(decision)=={"choice","reason"} and decision["choice"] in ("first","second") and
                 text(decision["reason"]), "分歧需保留选择和原文依据")
            approved[rid]=x if decision["choice"]=="first" else y
        else:
            disputes[rid]=dict(first=x,second=y)
    need(set(decisions)<=set(approved),"不能代替独立复核或裁定未知项")
    result=dict(rubric=source["rubric"],first=a,second=b,unreviewed=unreviewed,disputes=disputes,
                decisions=decisions,approved=approved,reusable=not (disputes or unreviewed))
    return dict(result,checksum=digest(result))


def reuse(source,record):
    need(record.get("rubric")==source["rubric"] and record.get("reusable") is True,"版本变化或复核未完成")
    actual=compare(source,record["first"],record["second"],record["decisions"])
    need(record==actual,"复核结果有变化，只可复用同版已审要求")
    return actual


def export(source,record):
    data=dict(version="mobile-requirements/1",fields=fingerprints(source),record=reuse(source,record))
    return dict(data,checksum=digest(data))


def difference(source,packet):
    data=dict(packet)
    checksum=data.pop("checksum",None)
    need(checksum==digest(data) and set(data)=={"version","record","fields"} and
         data["version"]=="mobile-requirements/1" and isinstance(data["fields"],dict),
         "共享要求内容或版本异常，重新取已审件")
    return dict(same_version=data["record"]["rubric"]==source["rubric"],
                changes=compare_fields(data["fields"],fingerprints(source)))


def unpack(source,packet):
    delta=difference(source,packet)
    need(delta["same_version"] and not delta["changes"],"量表版本或内容有变，先用 flow diff 定位，再独立复核")
    return reuse(source,packet["record"])

def carry(source,packet):
    """Copy only approved structure after verifying the unchanged fields against the new source."""
    delta=difference(source,packet)
    prior=deepcopy(packet["record"])
    checksum=prior.pop("checksum")
    need(prior["reusable"] is True and digest(prior)==checksum and prior["first"]["reader"]!=prior["second"]["reader"],
         "旧版条件需有完整独立复核")
    ids=[rid for rid in source["items"] if rid not in delta["changes"]]
    need(ids and delta["changes"] and not delta["same_version"],"同版用 reuse，没有相同题则重新独立读表")
    subset=dict(source,items={k:source["items"][k] for k in ids})
    def view(role):
        return dict(reader=prior[role]["reader"],rubric=source["rubric"],
                    items={k:prior[role]["items"][k] for k in ids})
    choices={k:prior["decisions"][k] for k in ids if k in prior["decisions"]}
    repeated=compare(subset,view("first"),view("second"),choices)
    need(repeated["reusable"] and repeated["approved"]=={k:prior["approved"][k] for k in ids},
         "量表差异或依赖不一致，请重新独立读表")
    return repeated["approved"]
