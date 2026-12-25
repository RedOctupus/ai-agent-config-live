"""Project manager's independent OpenCode Read receipts. No self-attestation by graders.

Only the trusted host imports events. It never accepts a row, a grade, a reviewer-
supplied activity file or a callback from a product. Missing records stay unknown.
"""
from datetime import datetime
import math
import re

import mobile_review as m
import review_visual as visual
from review_objections import digest, scope

INVALID = (ValueError, OSError, AttributeError, KeyError, IndexError, TypeError, OverflowError)
FRAME = re.compile(r"review/previews/sample-[a-z0-9_]+/(?:frame-[0-9]+|overview)\.jpg")
SHOT = re.compile(r"evidence/shot-[\w-]+/screen\.png")


def enabled(state):
    return state.get("workflow_release")=="3.3.1"


def event(root,thread,row):
    """Source, recipient, rendered image block and exact path are all required."""
    try:
        if not (row["type"]=="dynamic_tool" and row["visibility"]=="local" and
                row["status"]=="completed" and row["sourceThreadId"]==thread and row["image"] is True
                and type(row["position"]) is int and row["position"]>=0):
            return
        prefix="Read "+str(root)+"/"
        if not row["title"].startswith(prefix):
            return
        path=row["title"][len(prefix):]
        dt=datetime.fromisoformat(row["updatedAt"].replace("Z","+00:00"))
        if dt.tzinfo and (FRAME.fullmatch(path) or SHOT.fullmatch(path)):
            return dict(file=path,at=dt.timestamp(),position=row["position"])
    except INVALID:
        return


def matching(ref,views):
    for row in views:
        if (row["at"]<=ref["cutoff"] and
                all(row[k]==ref[k] for k in ("file","sha","binding"))):
            yield row


def points(ref,views):
    lo,hi=ref["interval"]
    return sorted({t for row in matching(ref,views) for t in row["pts"]
                   if type(t) in (float,int) and math.isfinite(t) and lo<=t<=hi})


def covered(ref,views):
    if not ref.get("interval"):
        return any(not r["pts"] for r in matching(ref,views))
    pts=points(ref,views)
    if not ref.get("dynamic"):
        return bool(pts)
    # Multiple captures of the same frozen image are one visible state.
    frames={key for row in matching(ref,views)
            for t,key in zip(row["pts"],row.get("frames",[])) if t in pts}
    return len(pts)>=2 and len(frames)>=2


def requested(row):
    """One key per actual clip range, irrespective of captions, sorting and fact count."""
    records={}
    for fact in row.get("facts",{}).values():
        for ref in fact["evidence"]["records"]:
            if ref["form"] not in ("image","video"):
                continue
            raw=(ref.get("binding") or {}).get("original",ref["file"])
            records.setdefault((raw,ref["sha"]),[]).append((ref.get("interval"),fact.get("static_view",False)))
    for path in sorted(visual.media_files(row)):
        binding=row.get("receipts",{}).get(path,{})
        raw=binding.get("original",path)
        sha=row["hashes"][path]
        video=visual.recording(path)
        for interval,static in records.get((raw,sha),[(None,False)]):
            if video and not interval:
                interval=[0,86400]
            if interval:
                interval=[float(x) for x in interval]
            yield dict(file=raw,sha=sha,binding=binding.get("sha256"),interval=interval,
                       dynamic=bool(video and not static))


def stamp(state,rid,row,at):
    """Keep first submission times out of the grade and immutable on prose-only edits."""
    if not enabled(state):
        return
    row.pop("checked_media",None)
    times=state.setdefault("media_submitted",{})
    prior=times.get(rid,{})
    times[rid]={key:prior.get(key,at) for key in (digest(ref) for ref in requested(row))}
    if not times[rid]:
        times.pop(rid)
    state.pop("pending_open_finish",None)


def files(root):
    base=root.parent/".mobile-contacts"
    return base/(root.name+".json"),base/(root.name+".lead-reads.json")


def load(root,state):
    contact,receipt=files(root)
    try:
        if not all(p.resolve()==p and p.is_file() for p in (contact,receipt)):
            return None
        c=m.read(contact)
        data=m.read(receipt)
        checksum=data.pop("checksum")
        if (checksum==digest(data) and data["scope"]==scope(state) and
                c["root"]==str(root) and c["leadThreadId"]==data["thread"]!=c["threadId"] and
                c["leadTaskId"]==data["task"]):
            return data
    except INVALID:
        pass
    return None


def references(state):
    for rid,row in state.get("items",{}).items():
        times=state.get("media_submitted",{}).get(rid,{})
        for key,ref in {digest(r):r for r in requested(row)}.items():
            yield rid,dict(ref,cutoff=times.get(key,0))


def project(root,state):
    """Neither a media ID nor a platform read implies the scene was understood."""
    data=load(root,state)
    by_file={}
    if data:
        for row in data["reads"]:
            by_file.setdefault(row["file"],[]).append(row)
    rows={}
    for rid,ref in references(state):
        name=ref["file"]
        views=by_file.get(name,[])
        ok=covered(ref,views)
        if ok:
            try:
                b=dict(original=name,sha256=ref["binding"])
                from review_origin import receipt
                ok=bool(ref["binding"] and m.evidence(root,name,state)==ref["sha"] and receipt(root,state,name,b)==b)
            except INVALID:
                ok=False
        detail=dict(file=name,opened=ok)
        if ref["interval"]:
            detail.update(interval=ref["interval"],pts=points(ref,views),dynamic=ref["dynamic"])
        rows.setdefault(rid,[]).append(detail)
    return rows


def gaps(rows):
    return {rid+".lead_open":"主评打开记录待核 · 由主会话在交接时核对，继续其他题，无需自报或重交"
            for rid,refs in rows.items() if any(not ref["opened"] for ref in refs)}


def intent(state,note):
    return digest([scope(state),state["deadline"],state["items"],state.get("media_submitted"),note])


def pending(state):
    p=state.get("pending_open_finish")
    return bool(p and not state.get("closed") and not state.get("halt") and
                p["revision"]==intent(state,p["note"]))
