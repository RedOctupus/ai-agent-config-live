#!/usr/bin/env python3
"""对照同一产物两次封稿的已保存材料。只输出统计，不重判，不触发交稿或设备操作。"""
import argparse
from collections import Counter,defaultdict
import json
from pathlib import Path
import sys

from review_desk import SKILL,metrics


def rollup(outcomes,group):
    index=set(group)
    counts={key:sum(k in index for k in ids) for key,ids in outcomes.items()}
    measured=counts["通过"]+counts["反例"]+counts["前提失败"]
    return dict(eligible=len(index),measured=measured,pass_or_counter=counts["通过"]+counts["反例"],
                outcomes={k:n for k,n in counts.items() if n})


def partition(outcomes,groups):
    valid={rid for ids in outcomes.values() for rid in ids}
    taken=set()
    out={}
    if not isinstance(groups,dict):
        raise ValueError("请按业务分组名给出题号列表")
    for name,ids in groups.items():
        if (not isinstance(ids,list) or not ids or len(set(ids))!=len(ids) or not set(ids)<=valid
                or taken.intersection(ids) or name=="未归组"):
            raise ValueError("分组须为不重叠的本量表业务三档题号")
        out[name]=rollup(outcomes,ids)
        taken.update(ids)
    if valid-taken:
        out["未归组"]=rollup(outcomes,valid-taken)
    return out


def reuse(state,business,unavailable):
    import review_visual as visual
    by_digest=defaultdict(set)
    for rid in business:
        if rid in unavailable:
            continue
        row=state.get("items",{}).get(rid,{})
        if row.get("tier") is None:
            continue
        for path in visual.media_files(row):
            sha=row["hashes"][path]
            by_digest[("clip" if visual.recording(path) else "shot",sha)].add(rid)
    def totals(kind):
        sets=[v for (k,_),v in by_digest.items() if k==kind]
        return dict(distinct=len(sets),shared=sum(len(v)>1 for v in sets),
                    item_links=sum(len(v) for v in sets),shared_links=sum(len(v) for v in sets if len(v)>1))
    return dict(clips=totals("clip"),shots=totals("shot"))


def submissions(trace):
    """Early 2.29 receipts list in-flight rows separately. Count each request once."""
    if trace is None:
        return None
    return dict(writes=len(trace),by_command=dict(Counter(x.get("via","unknown") for x in trace)),
                attempted_rows=sum(len(set(x["attempted"])|set(x["deferred"])|set(x["errors"])) for x in trace),
                failed_rows=sum(len(x["errors"]) for x in trace),
                failed_writes=sum(bool(x["errors"]) for x in trace),
                deferred_rows=sum(len(x["deferred"]) for x in trace))


def repeat_usage(runs):
    """Only supervised checkpoints. A resumed node's cumulative counts must contribute just once."""
    latest={}
    counts=Counter()
    for run in runs:
        item=run.get("checkpoint")
        if not item or not run.get("ids"):
            continue
        key=(run["ids"][0],run["node"])
        latest[key]=item
        counts["runs"]+=1
        if item["status"]=="暂停":
            counts["pauses"]+=1
        if item["status"]=="分段暂停":
            counts["planned_stops"]+=1
        if run["exit"]:
            counts["interrupted"]+=1
    rows=list(latest.values())
    return dict(nodes=len(rows),runs=counts["runs"],pauses=counts["pauses"],
                planned_stops=counts["planned_stops"],interrupted=counts["interrupted"],
                completed=sum(x["status"]=="完成" for x in rows),
                attempted=sum(x["attempted"] for x in rows),
                confirmed=sum(x["confirmed"] for x in rows),
                unconfirmed=sum(x["unconfirmed"] for x in rows),
                not_attempted=sum(x["total"]-x["confirmed"]-x["unconfirmed"] for x in rows),
                unchanged_examples=sum(x.get("template",{}).get("kind")=="example" and
                    x["template"].get("edited") is False for x in rows),
                by_mode=dict(Counter(x["mode"] for x in rows)),
                first_verified_s=[x["first_verified_s"] for x in rows if "first_verified_s" in x],
                template_to_first_s=[x["template_to_first_s"] for x in rows if "template_to_first_s" in x])


def alerts_by_item(notices):
    """A source hint and a later evidence challenge can both point to the same item."""
    active=[x for x in notices if x["level"]!="green" and x["status"]!="已核结"]
    def ids(rows):
        return list(dict.fromkeys(x["id"] for x in rows))
    return dict(unresolved=ids(active),notice_count=len(active),
                current=ids(x for x in active if x["status"]=="未核结"),
                needs_recheck=ids(x for x in active if x["status"]!="未核结"))


def summarize(root,groups):
    import mobile_review as m
    import review_visual as visual
    import review_insights as insights
    import review_sampling as sampling
    import review_notices as notices
    import ledger_sources
    m.need(not root.is_symlink(),"请用本轮实际目录")
    root=root.resolve(strict=True)
    m.need(not (root/"evidence").is_symlink(),"原件目录异常")
    state,specs=m.snapshot(root)
    m.need(state.get("closed") or state.get("halt"),"只读对照请等本单交回")
    frozen=m.sha(root/"review/state.json")
    warnings=[]
    try:
        m.validate_global(root,state,deep=True)
    except ledger_sources.DATA_ERRORS as exc:
        warnings.append("身份或安装需复核 "+str(exc))
    unavailable=m.verify_files(root,state,specs)
    work=insights.production(state,specs,unavailable)
    business=[k for k,s in specs.items() if not m.hard(s)]
    v=visual.summary(state,specs)
    media={k:sorted(set(v[k]).intersection(business)) for k in (
            "no_visual","no_recording","no_screenshot","unchecked","review_needed")}
    wall=metrics(state,m.now())
    ops=ledger_sources.operations(root,state,warnings)
    scripts={name for name in ledger_sources.sources(root,[],warnings)}
    helpers=ledger_sources.support_files(root,state,{},warnings)
    pos=list(ops["segments"].values())
    by_category=Counter()
    adapted=Counter()
    for row in pos:
        by_category.update(row["outcomes"])
        for entry in row.get("methods",{}).values():
            adapted.update(entry)
    history=submissions(state.get("productivity"))
    quality=None
    if state.get("workflow_release"):
        try:
            checks=sampling.summary(root,state)
            alerts=notices.current(root,state,verify=True)
            quality=dict(verified=checks["verified"],material=checks["material"],
                         pending=checks["pending"],random_done=checks["random_done"],
                         **alerts_by_item(alerts))
        except ledger_sources.DATA_ERRORS as err:
            warnings.append("抽查记录待核 "+str(err))
    result=dict(root=str(root),release=state.get("workflow_release"),rubric=state["rubric_sha"],
                plan=(state.get("tier3_policy") or {}).get("plan_sha256"),state=frozen,
                pkg=state["pkg"],model=state["model"],judge=state.get("judge"),
                artifact=(state.get("identity") or {}).get("sha"),serial=state["serial"],
                window_s=round(state["deadline"]-state["start"]),continuations=len(state.get("windows",[])),
                wall_s=wall["total_s"],first_pass_s=wall["first_pass_s"],expired=bool(state.get("expired")),
                halt=bool(state.get("halt")),work=work,groups=partition(work["by_outcome"],groups),
                unavailable=unavailable,visual=media,archives=ops["media"],reuse=reuse(state,business,unavailable),
                managed=ops["managed"],segments=dict(count=len(pos),outcomes=dict(by_category),
                    sent=sum(p["sent"] for p in pos),seconds=round(sum(p["seconds"] for p in pos),2)),
                script_files=len(scripts),script_development_s=None,submission=history,
                support=dict(scripts=len(helpers.get("scripts",{})),available=len(helpers.get("versions",[])),
                             steps=dict(adapted)) if state.get("workflow_release") else None,
                audit=quality,actual_codex_quota=None,warnings=warnings)
    if state.get("batch_checks"):
        try:
            result["repeat_usage"]=repeat_usage(state.get("runs",[]))
            if state.get("batch_first"):
                import review_batch
                result["batch_review"]=review_batch.summary(root,state,specs)
        except ledger_sources.DATA_ERRORS as exc:
            warnings.append("批量回执待核 "+str(exc))
    m.need(m.sha(root/"review/state.json")==frozen,"封稿有变化，请重取")
    return result


def compare(results):
    a,b=results
    must=("rubric","pkg","plan","window_s")
    if any(not a[k] or a[k]!=b[k] for k in must) or a["root"]==b["root"] or a["state"]==b["state"]:
        raise ValueError("对照须为同包、同表、同三档计划与时限的两个独立记录")
    if any(r["halt"] or r["continuations"] or r["warnings"] or r["unavailable"] for r in results):
        return dict(hold="有停手、续时或需复核材料，先核对应记录，不直接报提升")
    if not a["artifact"] or a["artifact"]!=b["artifact"]:
        return dict(hold="实装摘要不同或不明，先另核是否同一交付和构建环境")
    return dict(difference={k:b["work"][k]-a["work"][k] for k in ("judged","measured")},
                caution="只说明该对照，需另核共因、充分性、实际执行模型和环境。前提失败与通过、反例分列。")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots",type=Path,nargs="+")
    parser.add_argument("--groups",type=Path,help="分析者独立注明的同口径分组 JSON，不传给主评")
    args=parser.parse_args(argv)
    if len(args.roots)>2:
        parser.error("每次核一或两份封稿")
    sys.path.insert(0,str(SKILL))
    try:
        groups=json.loads(args.groups.read_bytes()) if args.groups else {}
        results=[summarize(root,groups) for root in args.roots]
        info=dict(results=results,notes="有效实测为按原规则登记且文件有效的通过、反例或前提失败，仍须核内容。共享按业务题引用的同内容摘要统计。旧版无提交追踪和未知额度以空值表示。")
        if len(results)==2:
            info.update(compare(results))
        print(json.dumps(info,ensure_ascii=False,indent=2))
        return 0
    except (ValueError,OSError,TypeError,KeyError,ImportError,RuntimeError) as exc:
        print(json.dumps(dict(blocked=str(exc)),ensure_ascii=False))
        return 1
    finally:
        sys.path.pop(0)


if __name__=="__main__":
    raise SystemExit(main())
