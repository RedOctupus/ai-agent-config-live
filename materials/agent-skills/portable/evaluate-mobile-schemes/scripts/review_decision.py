"""A decision and its cited facts are one revision. Attachments are never votes."""
from copy import deepcopy
import json
import re

import mobile_review as m
from review_objections import digest
import review_provenance as proof
import review_visual as visual

need=m.need
EXCEPTIONS={"limited","blocked","exempt"}
RULES={
    "verified":(),
    "counter":("premise","scope","conflict"),
    "inferred":("tested","scope","cause","reverse"),
    **{name:("attempts","limit","resume") for name in EXCEPTIONS},
}
FIELDS={"outcome","finding","refs","op","ops","object","relevance","equivalent","premise",
        "scope","conflict","tested","cause","reverse","attempts","limit","resume","route","method"}


def enabled(state):
    return state.get("workflow_release")=="3.3.1" and state.get("flow")=="enforce"


def check_values(path,match):
    """Confirm explicitly cited values in the original, never infer time from the name."""
    need(isinstance(match,dict) and match and path.suffix.lower()==".json","match 需 JSON 原件及字段值")
    data=m.read(path)
    for key,expected in match.items():
        need(m.text(key) and type(expected) in (str,bool,int,float),"需写清字段路径和标量值")
        actual=data
        for part in key.split("."):
            if isinstance(actual,list) and part.isdecimal() and int(part)<len(actual):
                actual=actual[int(part)]
            elif isinstance(actual,dict) and part in actual:
                actual=actual[part]
            else:
                raise ValueError("原件缺字段 "+key)
        need(type(actual)==type(expected) and actual==expected,
             f"{key} 声明 {str(expected)[:90]}，原件实际为 {str(actual)[:90]}，重核对象、轮次和时点")


def locator(ref):
    at=ref["at"]
    if ref.get("interval"):
        lo,hi=ref["interval"]
        at=f"{lo}–{hi} 秒 · "+at
    if ref.get("match"):
        at+=" · "+json.dumps(ref["match"],ensure_ascii=False)
    return at


def normalize(b,root,state,key,raw):
    task=b.tasks[key]
    condition=task.get("condition")
    need(condition,"先核对独立读表结果与条件号")
    need(isinstance(raw,dict) and raw.keys()<=FIELDS,"按条件写 finding 和 refs 或 op，核对字段名")
    item=deepcopy(raw)
    outcome=item.setdefault("outcome","verified")
    need(outcome in RULES and m.text(item.get("finding")),"写清验证结论和原件中实际所见 finding")
    missing=[x for x in RULES[outcome] if not m.text(item.get(x))]
    need(not missing,"补 "+", ".join(missing)+"，说明适用边界")
    if condition.get("when"):
        need(m.text(item.get("premise")),"说明本次适用的前提")
    if condition.get("object") and item.get("object"):
        need(item["object"]==condition["object"],"目标与原题对象不符")
    if outcome=="inferred":
        need(task["level"]==3 and not task["gate"],"仅非门槛三档增量允许推断")
    refs=item.get("refs",[])
    need(isinstance(refs,list),"refs 须为原件数组")
    auto=[]
    for ref in refs:
        need(isinstance(ref,dict) and ref.keys()<={"file","at","match","interval","seen","phase"} and
             m.text(ref.get("file")) and m.text(ref.get("at")),
             "每份必要原件给 file 与 at，定位到控件、行、字段或画面位置")
        name=ref["file"]
        path,_=m.evidence_path(root,name,state)
        if "match" in ref:
            check_values(path,ref["match"])
        if name.startswith("source/"):
            need(re.fullmatch(r"L\d+(?:-L?\d+)?",ref["at"]),"推断依据需定位源码行 L起-L止")
        if visual.image_or_movie(name):
            ref.pop("seen",None)  # Old clients may still send a declaration. It is not a receipt.
            binding=proof.origin.receipt(root,state,name)
            if binding and not ("op" in raw or "ops" in raw):
                meta=m.read((root/binding["original"]).with_name("capture.json"),binding["sha256"])
                for op in meta.get("operations",[]):
                    operation=b.data["ops"].get(op,{})
                    issued=operation.get("issued")
                    if not issued or operation.get("status")!="observed":
                        continue
                    if "interval" in ref:
                        lo,hi=ref["interval"]
                        if not lo<=issued-meta["started"]<=hi:
                            continue
                    if op not in auto:
                        auto.append(op)
    if auto:
        item["ops"]=sorted(auto,key=lambda x:b.data["ops"][x]["issued"])
    need(not ("op" in item and "ops" in item),"op 与 ops 任选一个")
    return item


def claim(b,root,state,key,item):
    from review_verification import condition_id
    task=b.tasks[key]
    outcome=item["outcome"]
    refs=[{k:v for k,v in r.items() if k not in ("seen","match")} for r in item.get("refs",[])]
    proofset=proof.collect(b,root,state,key,dict(item,refs=refs),decisive=True)
    records=proofset["records"]
    if "method" in item:
        from review_explore import linked_operations
        method=b.data["verification"]["methods"].get(item["method"])
        need(method and method["task"]==key and method.get("decision")!="decline" and
             linked_operations(method,[b.data["ops"][r] for r in proofset["operations"]]),
             "引用助手方法须有该条件收到建议后同对象的本机读回，独立走通直接交本机结果")
    if outcome=="inferred":
        need(any(r["form"]=="source" for r in records) and
             any(r["file"].startswith("evidence/") and r["form"]!="failure" for r in records),
             "推断三档须同时具备部分实测和可复核的源码因果依据")
    if outcome=="verified" and task["condition"].get("kind")!="delivery":
        need(any(r["form"]!="source" for r in records),"不能把纯源码当作实测")
    if outcome=="verified" and task["condition"].get("kind")=="view":
        need(any(r["form"] in ("video","image","tree") for r in records),"画面主张须有可见界面或可定位的界面内容")
    statement={"inferred" if outcome=="inferred" else "observed":item["finding"],"outcome":outcome}
    data=dict(decisive=True,task=key,condition=condition_id(b,key),record=item,evidence=proofset,
              statement=statement,claim=digest(statement))
    if task["condition"].get("kind") in ("view","state","delivery") and not proofset["operations"]:
        data["static_view"]=True
    if outcome=="blocked":
        data["epoch"]=b.epoch
    # The same material cannot erase an unresolved contradiction by rewording the finding.
    data["basis"]=digest([data["condition"],outcome,sorted(
        (r["sha"],str(r.get("interval"))) for r in proofset["records"]),proofset["operations"]])
    # The order of explicitly ordered phases or operations is meaningful.
    # Moving an already reviewed photograph up the report is not a new fact.
    version=deepcopy(data)
    if not task["condition"].get("phases"):
        version["evidence"]["records"].sort(key=digest)
        if "refs" in version["record"]:
            version["record"]["refs"].sort(key=digest)
    data["id"]=digest(version)
    data.setdefault("epoch",b.epoch)
    return data


def classify(b,rid,tier,claims):
    """Check business results, including real alternatives, independently of carrier count."""
    by_level={2:[],3:[]}
    groups=set()
    for key,t in b.tasks.items():
        if t["ids"][0]!=rid or t["level"] not in by_level:
            continue
        group=frozenset([key,*t.get("alternatives",[])])
        if group in groups:
            continue
        groups.add(group)
        by_level[t["level"]].append({claims[k]["record"]["outcome"] if k in claims else None for k in group})
    base,high=by_level[2],by_level[3]
    full=bool(base and high) and all(None not in x or "verified" in x for x in base+high)
    tested=all("verified" in x for x in base)
    failed=any(x=={"counter"} for x in high)
    if tier is None:
        need(not any(x=={"counter"} for x in base) and
             any("verified" not in x and x & EXCEPTIONS for x in base),
             "整题未判需有仍未确定的基础项，已证实的结果应按原表判档")
    elif tier>=2:
        need(base and tested,"当前档位尚缺二档必要事实或存在冲突")
    else:
        need(any(x=={"counter"} for x in base),"低档须有二档未满足的事实，工具受阻不计失败")
    if tier==3:
        need(high and all(x & {"verified","inferred"} for x in high),"三档缺必要事实或与反例、未知条件冲突")
        if any("inferred" in x for x in high):
            need(base and tested and all(any(r["form"]!="source" for r in c["evidence"]["records"])
                 for k,c in claims.items() if b.tasks[k]["level"]==2 and c["record"]["outcome"]=="verified"),
                 "推断三档须先实测二档必要事实")
    if not full:
        return "待补"
    if tier is None:
        return "未判"
    if tier<2:
        return "前提失败"
    if tier==3:
        return "通过" if all("verified" in x for x in high) else "推断"
    need(failed or any(x & EXCEPTIONS for x in high),"全部必要事实均支持更高档，请核实当前判分或记录未核边界")
    return "反例" if failed else "高档未知"


def stand(b,rid,previous,row):
    need(set(row)=={"stand"} and isinstance(row["stand"],dict) and row["stand"] and previous,
         "核对助手本次解释分歧后单独提交 stand")
    result=deepcopy(previous)
    for key,note in row["stand"].items():
        fact=result.get("facts",{}).get(key)
        review=b.data["verification"]["audited"].get(key,{})
        need(fact and m.text(note) and review.get("version")==fact["id"] and
             review.get("decision")=="interpretation","仅可保留助手已核实事实后的解释分歧，错配和未知须补核")
        result.setdefault("stand",{})[key]=dict(version=fact["id"],assistant=review["basis"],
                                                gap=review["gap"],lead=note)
    return result


def equivalents(spec,tier,claims):
    """Enforce an explanation for an explicit carrier substitution, once per item."""
    if tier is None or all(c["record"]["outcome"] in EXCEPTIONS for c in claims.values()):
        return
    lines=spec.get("evidence") or []
    lines=lines if isinstance(lines,list) else [lines]
    lines=[*lines,spec.get("anchors",{}).get(str(tier),"")]
    required=[part for line in lines for part in re.split(r"[。；\n]",str(line))
              if part and not re.search(r"建议|优先|如有|可选|推荐|最好|例如|参考|非必需",part)]
    rules=visual.media_rules(dict(evidence=required))
    forms={r["form"] for c in claims.values() for r in c["evidence"]["records"]}
    missing={k for k in ("image","video") if rules[k] and k not in forms}
    if rules["either"] and not forms & {"image","video"}:
        missing.add("image/video")
    if missing:
        need(any(m.text(c["record"].get("equivalent")) for c in claims.values()),
             "原表列出 "+",".join(sorted(missing))+"，写一次 equivalent 说明已有依据如何等效覆盖。无需重复上传")


def prepare(root,state,spec,rid,row,preview):
    """Validate all independent references up front, before publishing any changed tier."""
    from review_flow_io import load
    b=load(root,state)
    if "stand" in row:
        return stand(b,rid,state["items"].get(rid),row)
    prior=state["items"].get(rid,{})
    unchanged={}
    if "amend" in row:
        delta=row["amend"]
        need(prior.get("facts") and isinstance(delta,dict) and delta and "facts" not in row,
             "amend 只替换已交事实，重交全题改用 facts")
        row=dict({k:prior[k] for k in ("tier","why","issue","review","cause","visual_gap") if k in prior},
                 **{k:v for k,v in row.items() if k!="amend"})
        row["facts"]=delta
        replaced={x.strip() for k in delta for x in k.split(",")}
        unchanged={k:c for k,c in prior["facts"].items() if k not in replaced}
        from review_verification import condition_id
        for key,c in unchanged.items():
            need(key in b.tasks and c["condition"]==condition_id(b,key) and proof.intact(root,state,c,b),
                 key+" 原件或条件已变，一并更正")
    need(row.keys()<={"facts","tier","why","issue","review","cause","visual_gap"},
         "facts 只列必要依据，辅助原件留在本轮，不必再填 evidence、checked_media 或 tier3")
    tier=row.get("tier")
    errors=[]
    if "tier" not in row or tier is not None and (type(tier) is not int or str(tier) not in spec["anchors"]):
        errors.append("按原表填 tier，未判用 null")
    if tier is not None and not m.text(row.get("why")):
        errors.append("补 why 说明判档理由")
    facts=row.get("facts")
    need(isinstance(facts,dict) and facts,"按当前条件号提交至少一条决定性事实")
    claims=dict(unchanged)
    for group,raw in facts.items():
        for key in map(str.strip,group.split(",")):
            try:
                need(key in b.tasks and rid==b.tasks[key]["ids"][0] and key not in claims,
                     "条件号重复或不属于本题，核对 flow detail")
                item=normalize(b,root,state,key,raw)
                claims[key]=claim(b,root,state,key,item)
            except (ValueError,TypeError,KeyError,AttributeError,OSError,IndexError) as exc:
                errors.append(key+" · "+str(exc))
    need(not errors," ／ ".join(errors))
    rating=classify(b,rid,tier,claims)
    equivalents(spec,tier,claims)
    files={}
    tested=[]
    inferred=[]
    limits=[]
    for key,c in claims.items():
        item=c["record"]
        explicit={}
        for r in item.get("refs",[]):
            explicit.setdefault(r["file"],[]).append(locator(r))
        for r in c["evidence"]["records"]:
            name=r["file"]
            label=" / ".join(explicit[name]) if name in explicit else locator(r)
            labels=files.setdefault(name,[])
            if label not in labels:
                labels.append(label)
        if item["outcome"]=="inferred":
            tested.append(item["tested"])
            inferred.append(item["finding"]+"。依据 "+item["cause"]+"。边界 "+item["scope"]+"。推翻条件 "+item["reverse"])
        elif item["outcome"] in EXCEPTIONS:
            limits.append(item)
        else:
            tested.append(item["finding"])
    patch={k:v for k,v in row.items() if k!="facts"}
    patch["evidence"]={name:"关键 · "+" / ".join(labels) for name,labels in files.items()}
    if tested:
        patch["observed"]="。".join(dict.fromkeys(tested))
    if inferred:
        patch["inferred"]="。".join(dict.fromkeys(inferred))
    if tier is None:
        patch.update(gap=limits[0]["attempts"]+"。"+limits[0]["limit"],follow=limits[0]["resume"])
    aliases={}
    result=m.item(root,state,spec,patch,capture=True,aliases=aliases,preview=preview)
    # Bind mutable logs to the same frozen snapshot used by the human-facing report.
    for key,c in claims.items():
        for r in c["evidence"]["records"]:
            name=r["file"]
            need(result["hashes"][aliases[name]]==r["sha"],"提交期间原件变化，请重新核对")
        if any(aliases[r["file"]]!=r["file"] for r in c["record"].get("refs",[])):
            for ref in c["record"]["refs"]:
                ref["file"]=aliases[ref["file"]]
            claims[key]=claim(b,root,state,key,c["record"])
    viewed=visual.media_files(result)
    if viewed:
        result["media_order"]=[n for n in result["evidence"] if n in viewed]
    result.update(facts=claims,assessment=rating)
    retained={k:x for k,x in prior.get("stand",{}).items() if claims.get(k,{}).get("id")==x["version"]}
    if retained:
        result["stand"]=retained
    return result


def integrate(b,state):
    """The signed item is authoritative. A crash cannot leave a second, newer set of claims."""
    v=b.data["verification"]
    new={k:c for row in state["items"].values() for k,c in row.get("facts",{}).items()}
    for key,old in list(v["claims"].items()):
        if key in new and old["id"]==new[key]["id"]:
            continue
        if old.get("decisive") or key in new:
            v["prior"].append(v["claims"].pop(key))
    v["claims"].update(new)
    v["stances"]={k:record for row in state["items"].values() for k,record in row.get("stand",{}).items()}


def score_bounds(state,specs):
    import review_report as report
    rows=state["items"]
    unknown=[k for k in specs if rows.get(k,{}).get("tier") is None]
    provisional=[k for k in specs if rows.get(k,{}).get("tier")==2 and
                 rows[k].get("assessment") in ("高档未知","待补")]
    info=dict(unjudged=unknown,provisional=provisional)
    try:
        lo={k:(rows[k]["tier"] if k not in unknown else min(map(int,s["anchors"]))) for k,s in specs.items()}
        hi={k:(max(map(int,s["anchors"])) if k in unknown or k in provisional else lo[k]) for k,s in specs.items()}
        low,high=report.total(specs,lo),report.total(specs,hi)
        if low and high:
            info["score_range"]=[low,high]
            # Contribution from assessed items, with the original full-weight denominator.
            assessed={k:row["tier"] for k,row in rows.items() if k in specs and k not in unknown}
            info["assessed_contribution"]=report.total(specs,{k:assessed.get(k,0) for k in specs}) if assessed else None
    except (KeyError,ValueError,TypeError):
        pass
    return info
