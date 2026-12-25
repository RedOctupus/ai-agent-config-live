"""Host end of lead_reads.js. Run only from the registered manager on a T3 handoff."""
# mobile-sop:v3.3.1:reads
from pathlib import Path
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import review_desk as desk
sys.path.insert(0,str(desk.SKILL))
import mobile_review as m
import review_frames as frames
import review_opens as op
import review_origin as origin
from review_objections import digest, scope
import review_verification as audit


def plan(root,state,project):
    m.need(root.is_relative_to(project) and root!=project and root==root.resolve()
           and op.enabled(state) and audit.enabled(state),"仅核本项目已登记的本版正式单")
    key=str(root.relative_to(project))
    job=m.read(project/"docs/memory/annex/REVIEW-DESK.json")[key]
    team=desk.team_assignment(job["team"])
    contact,_=op.files(root)
    m.need(contact.resolve()==contact,"非本单联络目录")
    c=m.read(contact)
    thread=team["lead"]["childThreadId"]
    task=team["lead"]["taskId"]
    m.need(thread==job["thread"]==c["leadThreadId"] and task==c["leadTaskId"]
           and str(root)==c["root"] and c["threadId"]==team["assistant"]["childThreadId"],
           "主评登记与联络文件不符")
    prior=op.load(root,state)
    return dict(thread=thread,task=task,scope=scope(state),root=str(root),
                parent=team.get("managerThreadId"),cursor=prior["cursor"] if prior else -1)


def existed(path,at):
    m.need(path.resolve()==path and path.is_file() and path.stat().st_mtime<=at+.001,
           "打开后文件变化或路径异常")


def decode(root,state,folder,at):
    """Recreate the exact JPEG(s) from the original. Never trust local PTS or an edited sheet."""
    index=folder/"index.json"
    existed(index,at)
    m.need(index.stat().st_size<32768,"预览索引异常")
    info=m.read(index)
    checksum=info.pop("checksum")
    video=info["video"]
    args=info["arguments"]
    m.need(checksum==digest(info) and info["scope"]==scope(state) and
           re.fullmatch(r"evidence/clip-[\w-]+/record\.mp4",video) and
           info["sha"]==m.evidence(root,video,state) and isinstance(args,list) and 0<len(args)<=24
           and all(re.fullmatch("[sf][0-9.e+-]{1,26}",x) and math.isfinite(float(x[1:]))
                   and 0<=float(x[1:])<(1 if x[0]=="f" else 86400) for x in args),"预览不属于本单原片")
    existed(root/video,at)
    origin.check(root,state,video,True)
    verified={}
    with tempfile.TemporaryDirectory() as tmp:
        proc=subprocess.run([frames.tool(),root/video,tmp,*args],cwd=tmp,capture_output=True,
                            timeout=40,check=True,env=dict(os.environ,MOBILE_REVIEW_OVERVIEW="1"))
        data=json.loads(proc.stdout)
        pts=[]
        for f,r in zip(data["frames"],info["frames"],strict=True):
            name=f["name"]
            m.need(re.fullmatch(r"frame-[0-9]+\.jpg",name) and r["file"]==str((folder/name).relative_to(root))
                   and r["sha"]==m.sha(Path(tmp)/name) and f["at_s"]==r["at_s"],"关键帧与原片不符")
            verified[name]=(r["sha"],[f["at_s"]])
            pts.append(f["at_s"])
        if data.get("overview"):
            sheet=info["sheet"]
            m.need(sheet["file"]==str((folder/"overview.jpg").relative_to(root))
                   and sheet["sha"]==m.sha(Path(tmp)/"overview.jpg"),"总览已变化")
            verified["overview.jpg"]=(sheet["sha"],sorted(set(pts)))
    return video,verified


def verify(root,state,event,cache):
    path=root/event["file"]
    at=event["at"]
    windows=state.get("windows",[])+[[state["start"],state["deadline"]]]
    m.need(any(lo<=at<=hi for lo,hi in windows) and at<=m.now()+.001,"非本轮时段")
    existed(path,at)
    name=event["file"]
    pts=[]
    frame_keys=[]
    if op.FRAME.fullmatch(name):
        if path.parent not in cache:
            cache[path.parent]=decode(root,state,path.parent,at)
        name,images=cache[path.parent]
        expected,pts=images[path.name]
        m.need(expected==m.sha(path),"预览不符")
        frame_keys=[next(k for k,t in images.values() if len(t)==1 and t==[p]) for p in pts]
    existed(root/name,at)
    existed((root/name).with_name("capture.json"),at)
    binding=origin.receipt(root,state,name)
    return dict(file=name,sha=m.evidence(root,name,state),binding=binding["sha256"],
                pts=pts,frames=frame_keys,at=at,position=event["position"])


def settle(root,state,specs):
    """Honor a still-current finish request. Never supply a grade, note or approval."""
    if (state.get("closed") or state.get("halt") or m.now()>=state["deadline"]
            or m.manual_stop_pending(root) or m.user_controls(root)):
        return
    if not op.pending(state):
        return
    note=state["pending_open_finish"]["note"]
    before=digest(state["items"])
    m.validate_global(root,state)
    if (not m.finish(root,state,specs,note) and state.get("closed") and
            digest(state["items"])==before and m.now()<state["deadline"]):
        state.pop("pending_open_finish",None)
        audit.commit_early(root,state,specs)


def ingest(root,payload,project):
    s,_=m.snapshot(root)
    p=plan(root,s,project)
    m.need(all(p[k]==payload[k] for k in ("thread","task","scope","cursor")) and
           type(payload["until"]) is int and p["cursor"]<=payload["until"],"登记或游标已变化")
    cache={}
    reads=[]
    skipped=0
    for row in payload["items"]:
        e=op.event(root,p["thread"],row)
        if not e or not p["cursor"]<e["position"]<=payload["until"]:
            skipped+=1
            continue
        try:
            reads.append(verify(root,s,e,cache))
        except op.INVALID+(subprocess.SubprocessError,RuntimeError,StopIteration):
            skipped+=1
    # Do the expensive decode outside the writer. Never race a changed registration or run.
    with m.review_writer(root,SimpleNamespace(command="finish")):
        s,specs=m.snapshot(root)
        m.need(plan(root,s,project)==p,"登记或游标已变化，保留原稿")
        prior=op.load(root,s)
        data=dict(thread=p["thread"],task=p["task"],scope=p["scope"],cursor=payload["until"],
                  reads=(prior["reads"] if prior else [])+reads)
        _,out=op.files(root)
        m.need(out.resolve()==out,"回执路径异常")
        m.write(out,dict(data,checksum=digest(data)))
        gaps=op.gaps(op.project(root,s))
        if not gaps:
            settle(root,s,specs)
        final,_=m.snapshot(root)
        return dict(added=len(reads),unknown=skipped,missing=list(gaps),closed=bool(final.get("closed")),
                    pending=op.pending(final),ledger=str(out))


if __name__=="__main__":
    try:
        cmd,path=sys.argv[1:]
        project=desk.PROJECT
        root=(project/path).resolve()
        m.need(root.is_relative_to(project) and cmd in ("plan","import"),"请指定本项目正式单")
        result=(plan(root,m.snapshot(root)[0],project) if cmd=="plan"
                else ingest(root,json.load(sys.stdin),project))
        print(json.dumps(result,ensure_ascii=False))
    except op.INVALID+(RuntimeError,) as exc:
        sys.exit("主评打开记录待核。"+str(exc)[:160])
