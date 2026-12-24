"""Advisory joins over the run's receipts. Raw sources stay in place; labels do not attest results."""
from collections import defaultdict
from copy import deepcopy
import math
from pathlib import Path
import re

import mobile_review as m
import review_bundle as bundle
import review_frames as frames
import review_guidance as guidance
import review_origin as origin
import review_visual as visual
from review_objections import digest, scope
from review_segment import bound

need = m.need
INVALID = guidance.INVALID
LIVE = ("录制中","已发起设备录屏")
CLIP = re.compile(r"evidence/clip-[a-z0-9_]+/capture\.json")


def number(x):
    return type(x) in (float,int) and math.isfinite(x)


def context(specs,ids,mark=None):
    ids = list(dict.fromkeys(ids or []))
    need(all(k in specs for k in ids),"请使用本单题号")
    if mark is not None:
        need(m.text(mark) and len(mark)<=300 and all(ch.isprintable() for ch in mark),"标记请用 1–300 字单行说明")
    return ids


def mark(root,state,specs,message,ids,files):
    ids = context(specs,ids,message)
    need(state.get("workflow")=="2.11" and not (state.get("halt") or state.get("closed"))
         and m.clock(state)[1]>0,"本单已停手或到期")
    data = dict(scope=scope(state),at=m.now(),ids=ids,mark=message,
                files={name:m.evidence(root,name,state) for name in files or []})
    folder = root/"review"/"marks"
    need(folder.resolve()==folder,"标记目录异常")
    folder.mkdir(mode=0o700,exist_ok=True)
    # A marker may be issued while a command owns the writer. It only refers to local artifacts.
    key = digest(data)[:20]
    m.write(folder/(key+".json"),dict(data,checksum=digest(data)))
    return dict(marker=key,at=data["at"],ids=ids,files=list(data["files"]),
                hint="已留时点。draft --id 题号 看同次原件，未归题的标记可用 --marker 关联。")


def markers(root,state):
    folder = root/"review"/"marks"
    if folder.resolve()!=folder:
        return
    for p in folder.glob("*.json"):
        try:
            if p.resolve()!=p or not p.is_file() or p.stat().st_size>65536:
                continue
            doc = m.read(p)
            proof = doc.pop("checksum")
            if (proof==digest(doc) and doc["scope"]==scope(state) and p.stem==proof[:20]
                    and number(doc["at"])):
                yield dict(doc,marker=p.stem)
        except INVALID:
            continue


def receipts(root,state):
    for pattern in ("clip-*/capture.json","shot-*/capture.json"):
        for p in (root/"evidence").glob(pattern):
            try:
                name = str(p.relative_to(root))
                if not re.fullmatch(r"evidence/(clip|shot)-[a-z0-9_]+/capture\.json",name):
                    continue
                _,st = m.evidence_path(root,name,state)
                need(st.st_size<=65536,"回执过大")
                data = m.read(p)
                if (data["serial"]==state["serial"] and data["pkg"]==state["pkg"]
                        and data.get("scope",scope(state))==scope(state)
                        and isinstance(data.get("ids",[]),list)
                        and all(isinstance(k,str) for k in data.get("ids",[]))
                        and number(data.get("started"))):
                    yield name,data
            except INVALID:
                continue


def interval(data):
    start = data.get("started")
    if not number(start):
        return None
    stop = data.get("ended")
    limit = data.get("seconds")
    if number(limit) and 0<limit<=180:
        # A slow file pull or a delayed process exit cannot prove additional video coverage.
        stop = min(stop,start+limit) if number(stop) else start+limit
    if number(stop) and start<stop<=start+240:
        return start,stop


def segments(root,state):
    folder = root/"review"/"segments"
    if folder.resolve()!=folder:
        return
    for p in folder.glob("part-*.json"):
        try:
            if p.resolve()!=p or not p.is_file() or p.stat().st_size>8388608:
                continue
            data = m.read(p)
            checksum = data.pop("checksum")
            if digest(data)==checksum and data["scope"]==bound(state) and data["part"]==p.stem:
                yield data
        except INVALID:
            continue


def clip_points(root,state,data):
    """Select a bounded set of positions near markers, actions, and state changes."""
    span = interval(data)
    if not span:
        return []
    lo,hi = span
    times = [r["at"] for r in markers(root,state)]
    times.extend(r["marked_at"] for _,r in receipts(root,state) if r.get("mark") and number(r.get("marked_at")))
    for part in segments(root,state):
        if part["started"]<=hi and part["ended"]>=lo:
            times.extend((part["started"],part["ended"]))
    points = [.04,.5,.96]
    for at in times:
        if lo<=at<=hi:
            for shift in (-.55,0,.55):
                f = max(.01,min(.985,(at+shift-lo)/(hi-lo)))
                if all(abs(f-v)*(hi-lo)>.22 for v in points) and len(points)<12:
                    points.append(round(f,5))
    return sorted(points)


def timing(data,events,preview):
    """Wall time can exclude a late action. Even consistent clocks yield *candidate* positions only."""
    span = interval(data)
    duration = (preview or {}).get("duration",data.get("duration"))
    result = dict(coverage="未知，核对原片",outside=[],candidate_s=[])
    if number(duration) and duration>0:
        result["duration_s"]=round(duration,3)
    if not span:
        return result
    lo,hi = span
    result["wall_s"]=round(hi-lo,3)
    real_end = number(data.get("ended"))
    align = (real_end and result.get("duration_s") and not (preview or {}).get("sparse") and
             abs(duration-(data["ended"]-lo))<=max(.75,duration*.06))
    result["clock"]="接近，秒段仅供定位" if align else "时长不明或偏差大，按实际解码帧核对"
    for event in events:
        a,b = event["at"],event.get("end",event["at"])
        if a<lo or b>hi:
            result["outside"].append(event["ref"])
        elif align and a<=b and b-lo<=duration:
            result["candidate_s"].append([event["ref"],round(max(0,a-lo-.5),2),
                                          round(min(duration,b-lo+.65),2)])
    if result["outside"]:
        result["coverage"]="有动作或标记超出录制窗口，核查漏录"
    elif events and align:
        result["coverage"]="时点落在窗口内，实际内容待回看"
    return result


def load_events(root,state,wanted,extra_marks,notes):
    events = []
    found=set()
    for marker in markers(root,state):
        found.add(marker["marker"])
        if marker["marker"] in extra_marks:
            marker["ids"]=list(wanted)
        if not marker["ids"] or set(marker["ids"]) & wanted:
            events.append(dict(marker,ref=marker["marker"]))
    need(extra_marks<=found,"指定标记不存在、已变化或不属于本轮")
    for run in state.get("runs",[]):
        if wanted.intersection(run.get("ids",[])):
            events.append(dict(at=run["at"],end=run["at"]+run["seconds"],ids=run["ids"],
                               ref="run "+run["node"],exit=run["exit"]))
    for part in segments(root,state):
        if not set(part["ids"]) & wanted:
            continue
        try:
            data,rows = bundle.load_part(root,state,part["part"],wanted)
            for r in rows:
                relevant = list(wanted.intersection(r["ids"]))
                files = {r[k]:data["files"][r[k]] for k in bundle.FIELDS if k in r}
                files[data["log"]]=data["files"][data["log"]]
                events.append(dict(at=r.get("requested",r.get("begin",data["started"])),
                                   end=r.get("end",data["ended"]),ids=relevant,
                                   ref=part["part"]+" L"+str(r["line"]),op=r.get("op"),
                                   outcome=r["outcome"],files=files,clip=data.get("clip"),
                                   event=r.get("event"),side_effect=r.get("unexpected_change"),
                                   before=[r[k] for k in ("before","before_image") if k in r]))
        except INVALID as exc:
            notes.append(part["part"]+" · "+str(exc)[:140])
    return sorted(events,key=lambda item:item["at"])


def suggest(info,files,order,rid,needs,movie_first):
    """Prefer labelled close-ups, paired observations and measured values. Never claim sufficiency."""
    choices={}
    comparison=bool({"对照","恢复","对象"}.intersection(needs))
    values=bool({"原值","对象","恢复"}.intersection(needs))
    for kind in (("video","still","file") if movie_first else ("still","file","video")):
        hits=[k for k in order if files[k]["kind"]==kind]
        if not hits:
            continue
        if kind=="video":
            windows={clip["key"]:clip for clip in info["clips"]}
            def video_key(k):
                clip=windows.get(k,{})
                return bool(clip.get("outside")),not bool(clip.get("candidate_s"))
            best=min(hits,key=video_key)
            choices[best]="连续过程，回看所列时段" if not video_key(best)[0] else "疑有漏录，核动作前后"
            continue
        if kind=="file" and values:
            raw=[k for k in hits if files[k]["path"].lower().endswith((".xml",".json",".uitree"))]
            if raw:
                hits=raw
        def role(k):
            return files[k]["roles"][rid]
        first=hits[0]
        after=next((k for k in hits if any(x in role(k) for x in ("操作后","之后"))),None)
        before=next((k for k in reversed(hits) if any(x in role(k) for x in ("操作前","之前"))),None)
        if after and ("结果" in needs or comparison) and "异常" not in role(first) and "重点" not in role(first):
            first=after
        choices[first]="状态原值，核字段与对象" if kind=="file" else "关键状态，核实际结果"
        if len(hits)>1 and (kind=="still" or comparison and values):
            opposite=after if first==before else before
            if opposite is None or opposite==first:
                others=[k for k in hits if k!=first]
                opposite=others[-1] if comparison else others[0]
            choices[opposite]="前后对照，核同一对象" if comparison else "相邻材料，核关联"
    info["picks"]=list(choices)
    info["purpose"]=choices


def collect(root,state,specs,ids,args):
    """Rank only attributable pieces. A near/reuse suggestion never selects evidence for another item."""
    source = list(dict.fromkeys(args.from_id or []))
    need(all(r in specs for r in source),"跨题原件须来自本单")
    rules = guidance.view(state,specs,ids,detail=True)
    other = {k:[] for k in ids}
    for group in rules["groups"]:
        if group["kind"]=="reuse":
            for rid in ids:
                if rid in group["ids"]:
                    other[rid].extend(r for r in group["ids"] if r!=rid)
    raw = list(receipts(root,state))
    wanted = set(ids+source)
    warnings = []
    events = load_events(root,state,wanted,set(getattr(args,"marker",None) or []),warnings)
    result = {"items":{},"warnings":warnings,"files":{},"events":[],
              "hint":"pick 选短号并核说明。时间邻近或顺路只提供候选，不证明实际生效。标记和预览帧不作运行原件。"}
    index = bundle.Index(root,state,ids)
    eligible = {}
    ranks = defaultdict(dict)

    def add(rid,name,role,priority,expected=None,previous=None,caption=None):
        try:
            key = index.add(name,[rid],expected,previous,gate=m.hard(specs[rid]))
            file = index.files[key]
            file.setdefault("roles",{})
            if ranks[rid].get(key,-1)<priority:
                ranks[rid][key]=priority
                file["roles"][rid]=role
            if caption:
                file["label"]=caption
            return key
        except INVALID as exc:
            warnings.append(f"{rid} · {name} · {str(exc)[:130]}")
            return None

    for rid in ids:
        note = rules["items"][rid].get("notes",{})
        needs = note.get("proof",[])
        movie_first = visual.required(specs[rid]) or bool({"过程","顺序"}.intersection(needs)) or note.get("continuous")
        events_for = [e for e in events if (set(e["ids"]) & {rid,*source})]
        info = result["items"][rid]=dict(proof=needs,clips=[],pending=[],links=other[rid])
        for k in dict.fromkeys([rid,*source,*other[rid]]):
            row = state["items"].get(k,{})
            for name,sha in row.get("hashes",{}).items():
                add(rid,name,("已挂" if k==rid else "同轮可复用 ")+k,3 if k==rid else 1,sha,
                    row.get("receipts",{}).get(name),row["evidence"][name])
        for ev in events_for:
            for name,sha in ev.get("files",{}).items():
                role = ("标记" if "mark" in ev else "动作记录" if name.endswith("/events.jsonl")
                        else "操作前" if name in ev.get("before",()) else "操作后")
                issue = ev.get("outcome") in bundle.ISSUES
                key=add(rid,name,role+(" · 异常待核" if issue else "")+" "+ev["ref"],
                        12 if issue or "mark" in ev else 6,sha)
                if key:
                    index.files[key].setdefault("at",ev["at"])
        windows = []
        for name,data in raw:
            if not CLIP.fullmatch(name):
                continue
            window = interval(data)
            linked = [ev for ev in events_for if ev.get("clip")==name or
                      (not ev.get("clip") and window and window[0]<=ev["at"]<=window[1])]
            direct = bool(set(data.get("ids",[])).intersection({rid,*source}))
            shared = bool(set(data.get("ids",[])).intersection(other[rid]))
            if not (linked or direct or shared):
                continue
            if data["status"] in LIVE:
                info["pending"].append(dict(receipt=name,
                    expected=str(Path(name).with_name("window.mp4" if data.get("device")=="window" else "native.mp4"))))
            elif data["status"]!="待回看" or not data.get("video"):
                warnings.append(f"{rid} · {name} · 采集未成功")
                continue
            if window:
                windows.append(window)
            if data["status"] in LIVE:
                continue
            video = data["video"]
            if not isinstance(video,str) or Path(video).parent!=Path(name).parent or not visual.recording(video):
                warnings.append(f"{rid} · {name} · 录像与回执不匹配")
                continue
            key = add(rid,video,"连续过程" if direct or linked else "同一动作候选，核前提",(
                10 if movie_first else 7) if direct or linked else 2)
            if not key:
                continue
            preview = frames.lookup(root,state,video,index.keys[video][1])
            relevant = linked+[e for e in events if not e["ids"] and window and window[0]<=e["at"]<=window[1]]
            for event in relevant:
                if not event["ids"] and "mark" in event:
                    for path,sha in event.get("files",{}).items():
                        add(rid,path,"同段未归题标记，核对象 "+event["ref"],9,sha)
            if direct and window:
                # The last action often lands after a short recording has ended.
                later = [e for e in events_for if not e.get("clip") and window[1]<e["at"]<=window[1]+15
                         and not any(other_name!=name and CLIP.fullmatch(other_name) and
                                     interval(other_data) and interval(other_data)[0]<=e["at"]<=interval(other_data)[1]
                                     for other_name,other_data in raw)]
                relevant.extend(later)
            info["clips"].append(dict(key=key,**timing(data,relevant,preview)))
            if preview:
                index.files[key]["preview"]=preview
            for event in relevant:
                eligible[event["ref"]]=True
        for ev in events_for:
            eligible[ev["ref"]]=True
        for name,data in raw:
            if data.get("status")!="待核图" or CLIP.fullmatch(name):
                continue
            at=data.get("image_at",data["started"])
            if not number(at):
                continue
            direct=bool(set(data.get("ids",[])).intersection({rid,*source}))
            nearby=any(lo<=at<=hi for lo,hi in windows)
            marks=[e for e in events_for if "mark" in e and abs(e["at"]-at)<=5]
            if not (direct or nearby or marks):
                continue
            role="重点" if marks or data.get("mark") else "本次截图" if direct else "录像期间，核对象"
            if events_for:
                role+=" · "+("之前" if at<events_for[0]["at"] else
                            "之后" if at>events_for[-1]["at"] else "期间")
            for field in ("image","tree"):
                src=data.get(field)
                if not isinstance(src,str) or Path(src).parent!=Path(name).parent:
                    continue
                key=add(rid,src,role if field=="image" else "同次原值 · "+role,
                    13 if data.get("mark") else 11 if marks else 8 if field=="image" else 5,
                    caption=(data.get("evidence") or {}).get(src))
                if key:
                    index.files[key]["at"]=at
        for name in args.file or []:
            if Path(name).name=="capture.json":
                record=dict(raw).get(name,{})
                need(record.get("status") in ("待核图","待回看"),"只可指定本轮已完成采集回执")
                for field in ("video","image","tree"):
                    if field in record and Path(record[field]).parent==Path(name).parent:
                        add(rid,record[field],"指定回执",10)
            else:
                add(rid,name,"本单手操",9)
        # Surface process, comparison and raw values separately. Keep all originals available.
        order=sorted(ranks[rid],key=lambda k:(-ranks[rid][k],-index.files[k].get("at",0),k))
        suggest(info,index.files,order,rid,needs,movie_first)
    result["events"]=[{k:v for k,v in e.items() if k not in ("scope","before","files")}
                      for e in events if e["ref"] in eligible or not e["ids"]]
    result["events"].extend(dict(at=d["marked_at"],ref=n,mark=d["mark"],ids=d.get("ids",[]))
                             for n,d in raw if d.get("mark") and number(d.get("marked_at")) and
                             (not d.get("ids") or set(d["ids"]) & wanted))
    result["events"].sort(key=lambda a:a["at"])
    result["files"]=index.files
    result["warnings"]=list(dict.fromkeys(warnings))
    return result


def expand_picks(root,state,specs,rid,row,args):
    """Take explicit selections only. A stale short ID never resolves by position."""
    row=deepcopy(row)
    picks=row.pop("pick")
    files=collect(root,state,specs,[rid],args)["files"]
    need(isinstance(picks,(list,dict)) and picks and len(set(picks))==len(picks),
         "pick 给本题不重复的短号列表或短号到说明的映射")
    paths={}
    for key in picks:
        need(key in files and rid in files[key]["ids"],"候选原件或回执变化，请重新看 draft --id "+rid)
        info=files[key]
        path=paths[key]=info["path"]
        label=picks[key] if isinstance(picks,dict) else info.get("label") or info["roles"][rid]
        need(m.text(label),"请给原件说明")
        row.setdefault("evidence",{})[path]=label
    for check in [*row.get("tier3",{}).get("checks",[]),row.get("tier3",{}).get("proof",{})]:
        if check.get("file") in paths:
            check["file"]=paths[check["file"]]
    if "checked_media" not in row:
        row["checked_media"]=[n for n in paths.values() if visual.image_or_movie(n)]
    return row
