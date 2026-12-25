"""Resolve a finding to immutable, local raw material. Semantics stay with the reviewers."""
from pathlib import Path
import re
import math

import mobile_review as m
from review_dedicated import MODE as DEDICATED, permitted as permitted_media
from review_flow_evidence import Proofs, form, span
from review_objections import digest
import review_origin as origin
import review_visual as visual

need=m.need


def operation(b,state,ref):
    op=b.data["ops"].get(ref)
    need(op and op["serial"]==state["serial"] and op["status"]=="observed" and op.get("issued")
         and op.get("ended",0)>=op["issued"] and op.get("after") and op.get("before")
         and op.get("resolution") not in ("unknown","not_sent","safe_retry"),"不是本单本机已读回的前后对照")
    return op


def add_ref(p,task,ref):
    need(isinstance(ref,dict) and set(ref)<={"file","at","phase","interval"} and
         m.text(ref.get("at")) and m.text(ref.get("file")),"给原件路径和行、字段、控件或片段位置")
    name=ref["file"]
    interval=ref.get("interval")
    h=p.files([name],interval=interval,gate=task["gate"])[name]
    kind=form(name,p.root,p.state)
    path=m.report.original(p.root,p.state,name)
    binding=origin.receipt(p.root,p.state,name) if name.startswith("evidence/") else None
    if kind in ("file","source","tree") and (pos:=re.fullmatch(r"L(\d+)(?:-L?(\d+))?",ref["at"])):
        lo,hi=int(pos[1]),int(pos[2] or pos[1])
        with path.open("rb") as f:
            count=0
            for count,_ in enumerate(f,1):
                if count>=hi:
                    break
        need(1<=lo<=hi<=count,"原件引用超出行范围")
    if kind=="video":
        need(visual.recording(name) and interval and binding,"需本单真实连续录制、可查回执和片段起止秒数")
    if kind=="image":
        need(binding,"动态核验须使用本机采集原图及回执")
    if kind in ("video","image"):
        meta=m.read((p.root/binding["original"]).with_name("capture.json"),binding["sha256"])
        need(permitted_media(meta) and meta.get("ready") is True and
             meta.get(kind)==binding["original"],"画面缺少对应授权范围的采集凭据")
        if kind=="image":
            from review_projection import check_original
            check_original(path)
        else:
            with path.open("rb") as fh:
                head=fh.read(24)
            need(head[4:8]==b"ftyp" and meta.get("decoded") is True and meta.get("frames",0)>1
                 and meta.get("audio") is False,"录屏必须真实可解码且无音频")
    dates=span(p.root,name,kind,interval)
    if dates:
        need(all(math.isfinite(t) and p.state["start"]<=t<=p.state["deadline"] for t in dates),
             "原件不在本单采集时段")
    return dict(ref,sha=h,form=kind,times=dates,binding=binding)


def reviewed_media(p,task,op,ref,explicit):
    """Attach only selected media. Lead delivery is independently verified at handoff."""
    grade=p.state["items"].get(task["ids"][0],{})
    seen={grade.get("receipts",{}).get(name,{}).get("original",name):grade["hashes"][name]
          for name in grade.get("media_order",grade.get("checked_media",[])) if name in grade.get("hashes",{})}
    media=op.get("media",{})
    for field,phase in (("before_image","before"),("image","after"),("video","video")):
        name=media.get(field)
        if not name or name not in seen or name in explicit:
            continue
        position=dict(file=name,at=phase)
        if phase=="video":
            meta=m.read((p.root/name).with_name("capture.json"))
            position["interval"]=[0,meta.get("duration",0)]
        part=add_ref(p,task,position)
        need(part["sha"]==seen[name],"所选画面变化，不能沿用")
        yield dict(part,op=ref)


def paired_images(root,b,records):
    pairs={}
    for part in records:
        if part["form"]!="image" or not part.get("binding"):
            continue
        binding=part["binding"]
        original=binding["original"]
        shot=m.read((root/original).with_name("capture.json"),binding["sha256"])
        phase=shot.get("phase")
        if phase not in ("before","after"):
            continue
        for ref in {r["op"] for r in records if r.get("op")}:
            op=b.data["ops"][ref]
            field="before_image" if phase=="before" else "image"
            if (op.get("media",{}).get(field)==original and op[phase]==shot.get("tree") and
                (shot.get("frame_at",float("inf"))<=op["issued"] if phase=="before" else
                 shot.get("frame_at",0)>=op["issued"])):
                pairs.setdefault(ref,set()).add(phase)
    return any(phases=={"before","after"} for phases in pairs.values())


def capture_failure(b,root,state,key,limit):
    """Only a managed failure on this task can explain a missing medium."""
    from review_lane import grant_version
    task=b.tasks[key]
    rid=task["ids"][0]
    need(isinstance(limit,dict) and set(limit)=={"operation","missing"} and
         isinstance(limit["missing"],list) and limit["missing"] and set(limit["missing"])<={"image","video"},
         "指出本条件受阻操作号和缺少的画面类型")
    ref=limit["operation"]
    op=b.data["ops"].get(ref)
    need(op and op["task"]==key and op["serial"]==state["serial"] and op["epoch"]==b.epoch and
         op["status"] in ("observed","not_sent") and op.get("media",{}).get("error"),
         "需同机同条件采集失败回执")
    media=op["media"]
    name=media["capture"]
    need(name.endswith("/capture.json") and m.text(state["items"].get(rid,{}).get("visual_gap")),
         "判稿须说明实际缺失的画面及未证实范围")
    sha=m.evidence(root,name,state)
    info=m.read(root/name,sha)
    need(info.get("status")=="采集失败" and info.get("ready") is False and
         info.get("serial")==state["serial"] and info.get("pkg")==state["pkg"] and
         rid in info["ids"] and ref in info["operations"] and
         info.get("reason")==media["error"] and info["grant"]==grant_version(root),
         "采集状态或授权已变化，核实是否已有合法路径")
    for other in b.data["ops"].values():
        if rid not in other.get("ids",[]) or other.get("at",0)<=op.get("at",0):
            continue
        need(not any(other.get("media",{}).get(k) for k in limit["missing"]),
             "新画面已有采集，重核原限制")
    return dict(file=name,sha=sha,form="failure",at="reason",times=None,binding=None)


def video_scope(b,root,records,ids,c,task):
    if not ids:
        return
    covered=set()
    for record in records:
        if record["form"]!="video":
            continue
        times=record["times"]
        original=record["binding"]["original"]
        clip=m.read((root/original).with_name("capture.json"),record["binding"]["sha256"])
        start=clip["started"]
        lo,hi=clip.get("start_window",[start,start])
        need(lo<=start<=hi,"录像时间范围已变化")
        from review_lane import covers
        relevant={i for i in ids if i in clip.get("operations",[]) and
                  covers(clip,lo,hi,b.data["ops"][i]["issued"]) and
                  b.data["ops"][i].get("media",{}).get("video")==original and times and
                  times[0]+(hi-start)<=b.data["ops"][i]["issued"]<=times[1]-(start-lo)}
        need(relevant,"所选片段未覆盖对应操作号及时点")
        covered.update(relevant)
    if "video" in c.get("media",[]) and task["rounds"]>1:
        need(len(covered)>=task["rounds"],"多轮必录结果缺相应轮次片段")
    return covered


def check_drag(root,ref,op,records):
    motion=op.get("gesture",{})
    hold=motion.get("hold_ms",0)
    need(motion.get("action")=="drag" and motion.get("at") and motion.get("to") and
         motion["at"]!=motion["to"] and type(hold) is int and 500<=hold<=2500,
         "缺本次拖动前的实际按住记录")
    if motion.get("backend")!="uinput":
        need(motion.get("host_hold_ms",0)>=hold,"缺本次拖动前的实际按住记录。不能拿总时长代替")
        return
    # uinput echoes requested times. Only admit the matching visual record for review.
    travel=motion.get("travel_ms")
    need(type(travel) is int and 500<=travel<=2500 and
         op.get("target","").endswith(f"/{travel}/hold={hold}"),"鸿蒙手势参数与本次操作不符")
    issued=op["issued"]
    earliest_end=issued+(hold+travel)/1000
    media=op.get("media",{})
    scope=None
    for field,phase in (("before_image","before"),("image","after"),("video",None)):
        name=media.get(field)
        matches=[r for r in records if r["form"]==("image" if phase else "video") and
                 name and r["binding"]["original"]==name]
        need(matches,"鸿蒙拖动需同次前后图及录像，参数回显不能证明实际按住")
        meta=m.read((root/name).with_name("capture.json"),matches[0]["binding"]["sha256"])
        identity=tuple(meta.get(k) for k in ("scope","emulator","window","window_pid","subject_sha"))
        need(meta.get("mode")==DEDICATED and permitted_media(meta) and
             (scope is None or scope==identity),"鸿蒙拖动原件不属于同一授权窗口")
        scope=identity
        if phase:
            need(meta.get("phase")==phase and meta.get("tree")==op[phase] and
                 (meta["frame_window"][1]<=issued if phase=="before" else meta["frame_window"][0]>=earliest_end),
                 "鸿蒙拖动前后图与操作时序不符")
        else:
            need(ref in meta["operations"] and any(r["times"][0]<=issued and r["times"][1]>=earliest_end
                 for r in matches),"所选片段未覆盖本次按住和拖动")


def collect(b,root,state,key,item,*,decisive=False):
    task=b.tasks[key]
    c=task["condition"]
    p=Proofs(b,root,state)
    refs=item.get("refs",[])
    ids=item.get("ops",[item["op"]] if item.get("op") else [])
    need(isinstance(refs,list) and isinstance(ids,list) and all(m.text(r) for r in ids),"原件和操作需数组")
    records=[]
    operations={}
    epochs=set()
    last=0
    for ref in ids:
        op=operation(b,state,ref)
        need(ref not in operations and op["issued"]>=last,"操作重复或顺序不符")
        last=op["ended"]
        need(task["ids"][0] in op["ids"] or m.text(item.get("relevance")),"跨题引用说明共同前提")
        epochs.add(op["epoch"])
        for phase in ("before","after"):
            original=add_ref(p,task,dict(file=op[phase],at=phase,phase=phase))
            need(original["sha"]==op[phase+"_sha"],"操作对应原件已变化")
            original["op"]=ref
            records.append(original)
        if not decisive:
            records.extend(reviewed_media(p,task,op,ref,{r.get("file") for r in refs if isinstance(r,dict)}))
        operations[ref]=digest(op)
    need(len(epochs)<=1 or (decisive and task["rounds"]>1 and m.text(item.get("relevance"))),
         "跨局原件需分条件核实，多轮对照写清 relevance，不能拼成同一动作")
    records.extend(add_ref(p,task,r) for r in refs)
    if "media_limit" in item:
        records.append(capture_failure(b,root,state,key,item["media_limit"]))
    if item["outcome"]=="prerequisite":
        return dict(records=records,operations=operations)
    need(records,"缺本单原件")
    kinds={r["form"] for r in records}
    kind=c.get("kind","state")
    if item["outcome"] in ("verified","counter"):
        if item["outcome"]=="verified":
            need(all(b.data["ops"][ref].get("resolution")!="counterexample" for ref in ids),
                 "已核为反例的操作不能支持成功判断")
        for ref in ids:
            if b.data["ops"][ref]["method"]=="drag":
                check_drag(root,ref,b.data["ops"][ref],records)
        if kind in ("effect","timing"):
            need(operations,"动作或时序需本机已发且有前后原件的操作，静态清单不能替代")
            need(all(b.data["ops"][x]["method"]!="external" for x in ids),
                 "外部脚本只读末态，缺逐步核实")
            if item["outcome"]=="verified":
                need(all(b.data["ops"][x].get("effect") not in ("mismatch","failed","unknown")
                         for x in ids),"操作反馈与成功主张冲突")
                need(len(ids)>=task["rounds"],"不同轮次须有各自操作和结果")
                if kind=="effect":
                    need(any(b.data["ops"][i].get("changed") for i in ids) or
                         paired_images(root,b,records) or "video" in kinds,
                         "操作前后没有可辨变化，请核业务效果，未变状态可另作对照")
        if kind=="delivery":
            need(kinds & {"file","source"},"交付范围须引用包内材料、清单或对应实现，现场画面不能证明交付项缺失")
        if kind=="view":
            need(kinds & {"image","video","tree","source"},"需业务界面或定位到实现的原件")
            if item["outcome"]=="counter":
                need(operations or "source" in kinds or any(r["form"] in ("image","video") for r in records),
                     "仅凭一棵通用树不能排除业务入口，补相应页面、实走记录或实现范围")
        if c.get("phases"):
            phases=c["phases"]
            chosen=[r for r in records if r.get("phase") in phases]
            need([r["phase"] for r in chosen]==phases,"缺少有序前提或结果")
            for a,z in zip(chosen,chosen[1:]):
                need(a["times"] and z["times"] and a["times"][1]<=z["times"][0] and
                     (a["sha"]!=z["sha"] or a.get("interval")!=z.get("interval")),
                     "需按采集时点核对先后，不能倒用后来的状态")
        missing=set(c.get("media",[]))-kinds
        if missing:
            need(decisive and m.text(item.get("equivalent")),
                 "缺必要原件 "+",".join(sorted(missing))+"，等效载体须说明如何覆盖原条件")
        covers=video_scope(b,root,records,ids,dict(c,media=[]) if decisive and missing else c,task)
        if decisive and covers:
            # Keep non-covered actions and explicitly selected originals visible.
            records=[r for r in records if r.get("op") not in covers]
    return dict(records=records,operations=operations)


def intact(root,state,claim,b):
    try:
        if "media_limit" in claim["record"]:
            capture_failure(b,root,state,claim["task"],claim["record"]["media_limit"])
        for ref,expected in claim["evidence"]["operations"].items():
            op=operation(b,state,ref)
            if digest(op)!=expected:
                return False
            if claim.get("decisive") and any(m.evidence(root,op[phase],state)!=op[phase+"_sha"]
                                             for phase in ("before","after")):
                return False
        for row in claim["evidence"]["records"]:
            name=row["file"]
            if m.evidence(root,name,state)!=row["sha"]:
                return False
            if row["binding"] and not origin.receipt(root,state,name,row["binding"]):
                return False
        return True
    except (KeyError,ValueError,TypeError,OSError):
        return False


def media_gaps(b,state,root):
    """An attachment, a human inspection and a claim-specific audit are separate facts."""
    v=b.data["verification"]
    for rid,meta in v["source"]["items"].items():
        spec=meta["original"]
        grade=state["items"].get(rid,{})
        if grade.get("facts") or (state.get("workflow_release")=="3.3.1" and grade.get("tier") is None):
            continue
        hashes=grade.get("hashes",{})
        supplied={hashes[k] for k in visual.media_files(grade) if k in hashes}
        # For current legacy calls, independent audit coverage and primary read
        # receipts are separate. Do not block the sweep while host activity is in transit.
        seen=(supplied if state.get("workflow_release")=="3.3.1" else
              {hashes[k] for k in grade.get("checked_media",[]) if k in hashes})
        confirmed={}
        paired=False
        unavailable=set()
        for key,t in b.tasks.items():
            if t["ids"][0]!=rid or not t.get("accepted"):
                continue
            claim=v["claims"][key]
            records=claim["evidence"]["records"]
            if v["audited"].get(key,{}).get("decision")=="fits":
                unavailable.update(claim["record"].get("media_limit",{}).get("missing",[]))
            paired=paired or paired_images(root,b,[r for r in records if r["form"]!="image" or r["sha"] in seen])
            for row in records:
                if row["form"] in ("video","image"):
                    confirmed[row["sha"]]=row["form"]
        rules=visual.media_rules(spec)
        checked={confirmed[k] for k in seen & supplied if k in confirmed}
        if rules["either"] and not checked and not {"image","video"}<=unavailable:
            v["open"][rid+".visual"]="截图或连续录屏至少一项须当版目验和独立核证"
        for kind,label in (("image","截图"),("video","连续录屏")):
            if rules[kind] and kind not in unavailable and kind not in checked:
                v["open"][rid+"."+kind]="补"+label+"、主评目验及助手对当版原件的适用性复核"
        if rules["pair"] and not paired and "image" not in unavailable:
            v["open"][rid+".image"]="缺同一动作前后的两张已核截图及对应时点"
        if supplied-seen:
            v["open"][rid+".view"]="挂载的画面仍有主评未核原件"
        if seen-confirmed.keys():
            cited={r["sha"] for k,c in v["claims"].items() if k in b.tasks and
                   b.tasks[k]["ids"][0]==rid for r in c["evidence"]["records"]}
            missing=[k for k in visual.media_files(grade) if hashes.get(k) in seen-confirmed.keys() and hashes.get(k) not in cited]
            v["open"][rid+".media"]=("将已目验的图或片补到相符条件的 refs 并附 at，尚缺 "+
                str(len(missing))+" 份，如 "+missing[0] if missing else "已引用图或片，尚需完成对应条件复核")
