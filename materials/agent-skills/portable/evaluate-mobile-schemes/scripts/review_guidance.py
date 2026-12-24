"""Optional, rubric-bound hints. An operator can publish once while independent gates run."""
import argparse
import json
from pathlib import Path

import tier3_review as t3
from mobile_review import hard, need, read, rubric, sha, write

FORMAT="mobile-guide/1"
LIMIT=256*1024
CHOICES={
    "risk":{"状态消耗","难以重建","顺序依赖","动作易偏","结果易混","需连续"},
    "proof":{"过程","对照","结果","原值","恢复","顺序","对象"},
    "protect":{"原对象","其他对象","正文","勾选","计数","位置","进度","顺序","权限","文件","标题"},
}
INVALID=(OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, RuntimeError, AttributeError)


def location(rubric_path, digest):
    # Same version, same assignment directory. Never search neighbouring product folders.
    return Path(rubric_path).resolve().parent / (".mobile-guide-" + digest + ".json")


def source_fields(spec):
    anchors=spec.get("anchors",{})
    return [v for v in (spec.get("rubric"), spec.get("action"), spec.get("title"),
                        anchors.get("2"), anchors.get("3")) if isinstance(v,str)]


def excerpt(spec, value):
    return (isinstance(value,str) and 1<=len(value)<=240 and value.strip()==value
            and all(c.isprintable() for c in value)
            and any(value in field for field in source_fields(spec)))


def validate(specs, payload):
    """Rubric selections and numeric estimates only. No free-form hints, device IDs or grades."""
    need(isinstance(payload,dict) and not set(payload)-{"items","groups","estimate_min"},
         "只接收 items、groups、estimate_min")
    estimates=payload.get("estimate_min",{})
    need(isinstance(estimates,dict) and set(estimates)<=specs.keys() and
         all(type(v) in (int,float) and 0.5<=v<=180 and int(v*2)==v*2 for v in estimates.values()),
         "estimate_min 按本表题号给 0.5 到 180 分钟，最小半分钟，可含硬门槛")
    items,groups=payload.get("items",{}),payload.get("groups",[])
    allowed={rid for rid,spec in specs.items() if not hard(spec)}
    need(isinstance(items,dict) and set(items)<=allowed and isinstance(groups,list)
         and len(groups)<=len(specs)*2 and (items or groups or estimates),"请只选本表业务题")
    for rid,entry in items.items():
        spec=specs[rid]
        need(isinstance(entry,dict),rid+" 需要按题的提示对象")
        for key,allowed_terms in CHOICES.items():
            values=entry.get(key,[])
            need(isinstance(values,list) and len(values)==len(set(values)) and set(values)<=allowed_terms,
                 rid+" "+key+" 仅用不重复的枚举值 "+"、".join(sorted(allowed_terms)))
        for key in ("prepare","before_leave"):
            need(key not in entry or excerpt(spec,entry[key]),rid+" "+key+" 须摘取本题原文")
        note={k:v for k,v in entry.items() if k not in CHOICES and k not in ("prepare","before_leave")}
        need(isinstance(note,dict) and set(note)<={"quote","sequence","same","continuous","each"}
             and excerpt(spec,note.get("quote")),rid+" quote 须摘自原题、动作或二三档锚点")
        for flag in ("continuous","each"):
            need(flag not in note or note[flag] is True,rid+" 标记只能写 true 或省略")
        seq=note.get("sequence",[])
        need(isinstance(seq,list) and len(seq)<=64 and all(excerpt(spec,w) for w in seq),
             rid+" sequence 只可用原文中的动作短语")
        if "same" in note:
            pair=note["same"]
            need(isinstance(pair,list) and len(pair)==2 and all(type(i) is int for i in pair)
                 and 1<=pair[0]<pair[1]<=len(seq),rid+" same 请给两个递增的动作序号，从 1 起")
    for group in groups:
        need(isinstance(group,dict) and set(group)<={"ids","kind","term"} and
             group.get("kind") in ("near","reuse"), "kind 用 near 顺路或 reuse 共用动作")
        ids=group.get("ids")
        need(isinstance(ids,list) and len(ids)>=2 and len(set(ids))==len(ids) and set(ids)<=allowed,
             "合并建议须含不同的业务题号")
        if "term" in group or group["kind"]=="reuse":
            need(all(excerpt(specs[i],group.get("term")) for i in ids),"term 须摘自每题原文")
    notes=dict(items=items,groups=groups)
    if estimates:
        notes["estimate_min"]=estimates
    return notes


def envelope(sha256,notes):
    body=dict(format=FORMAT,rubric_sha256=sha256,**notes)
    return dict(body,checksum=t3.fingerprint(body))


def load(path,digest,specs):
    need(not path.is_symlink() and path.resolve()==path,"提示文件路径异常")
    if not path.exists():
        return {}
    need(path.is_file() and path.stat().st_size<=LIMIT,"提示文件过大或类型异常")
    doc=read(path)
    need(isinstance(doc,dict) and doc.get("rubric_sha256")==digest,"提示与本表版本不符")
    notes=validate(specs,{k:doc[k] for k in ("items","groups","estimate_min") if k in doc})
    need(envelope(digest,notes)==doc,"提示内容或校验值已变")
    return notes


def describe(specs,plan,ids,notes):
    result={}
    for rid in ids:
        spec=specs[rid]
        fields=plan.get(rid,{})
        row=dict(action=spec.get("action") or spec.get("rubric") or spec.get("title",""),
                 anchor2=spec.get("anchors",{}).get("2",""),
                 anchor=spec.get("anchors",{}).get("3",""))
        if spec.get("rubric") and spec["rubric"]!=row["action"]:
            row["rubric"]=spec["rubric"]
        for key in ("types","rounds","targets","min_targets","method","race"):
            if fields.get(key):
                row[key]=fields[key]
        if rid in notes.get("items",{}):
            row["notes"]=notes["items"][rid]
        result[rid]=row
    return result


def view(state,specs,ids=None,*,detail=False):
    """The only dynamic part is advisory. A broken or missing note cannot block grading."""
    if ids:
        need(all(k in specs for k in ids),"本轮无此题")
    business=[k for k,s in specs.items() if not hard(s)]
    requested=list(dict.fromkeys(ids or business))
    if not detail:
        done={rid for rid,r in state.get("items",{}).items() if r.get("tier") is not None
              and (rid not in state.get("tier3_plan",{}) or
                   r.get("tier3",{}).get("outcome") in ("通过","反例","推断","前提失败","受阻"))}
        requested=[k for k in requested if k not in done]
    notes={}
    result={}
    if state.get("guide_file") and not state.get("closed") and not state.get("halt"):
        try:
            path=Path(state["guide_file"])
            need(path.name==".mobile-guide-"+state["rubric_sha"]+".json","量表提示路径异常")
            notes=load(path,state["rubric_sha"],specs)
        except INVALID:
            result["warning"]="共用提示不可用，按冻结量表和操作表继续。"
    selected=set(requested)
    groups=[g for g in notes.get("groups",[]) if selected.intersection(g["ids"])
            and (detail or len(selected.intersection(g["ids"]))>=2)]
    if not detail:
        groups=[dict(g,ids=[i for i in g["ids"] if i in selected]) for g in groups]
    result.update(available=bool(notes),groups=groups,
                  ids=[k for k in requested if k in notes.get("items",{})])
    if detail:
        result["items"]=describe(specs,state.get("tier3_plan",{}),requested,notes)
    result["hint"]="guide --id 题号 核原文。near 顺路，reuse 可共用同一次动作。先看本包前提，提示不定档，不等候。"
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rubric",type=Path,required=True)
    p.add_argument("--minutes",type=int,default=180,help="仅显示原交稿时长，不调整逐题预估")
    p.add_argument("--input",type=Path,help="助手按原文补充共用提示，- 读标准输入。省略则只看本版已有要求。")
    args=p.parse_args(argv)
    try:
        need(0<args.minutes<=180,"预估总时限为 1 到 180 分钟")
        path=args.rubric.resolve(strict=True)
        digest=sha(path)
        specs=rubric(path)
        plan,policy=t3.load_plan(specs,path,digest)
        messages=location(path,digest)
        info=dict(rubric_sha256=digest,policy=policy,path=str(messages))
        if args.input is None:
            notes=load(messages,digest,specs)
            ids=[i for i,s in specs.items() if not hard(s)]
            info.update(items=describe(specs,plan,ids,notes),groups=notes.get("groups",[]))
        else:
            # Protect existing unrelated files even if their name looks like a hint.
            previous=load(messages,digest,specs)
            raw=read(args.input)
            if isinstance(raw,dict) and raw:
                # Update times independently without dropping curated hints, or vice versa.
                if set(raw)=={"estimate_min"}:
                    raw={**previous,**raw}
                elif "estimate_min" not in raw and previous.get("estimate_min"):
                    raw=dict(raw,estimate_min=previous["estimate_min"])
            notes=validate(specs,raw)
            doc=envelope(digest,notes)
            need(len(json.dumps(doc,ensure_ascii=False,indent=1).encode())<=LIMIT,"共用提示超过 256 KB")
            need(not messages.is_symlink() and (not messages.exists() or messages.is_file()),
                 "提示文件路径异常")
            need(sha(path)==digest,"原表已变化，请重读")
            write(messages,doc)
            info.update(published=True,items=list(notes["items"]),groups=notes["groups"])
        from review_task_time import observation_estimates
        costs=observation_estimates(specs,plan,notes.get("estimate_min"))
        total=sum(v["estimate_s"] for v in costs.values())
        info["task_time"]=dict(items=costs,estimate_s=total,window_s=args.minutes*60,
                               observe_only=True)
        print(json.dumps(info,ensure_ascii=False))
        return 0
    except INVALID as exc:
        print(json.dumps(dict(error=str(exc)[:350]),ensure_ascii=False))
        return 1


if __name__=="__main__":
    raise SystemExit(main())
