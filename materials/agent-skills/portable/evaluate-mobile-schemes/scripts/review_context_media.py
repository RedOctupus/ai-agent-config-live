"""Forward lead-selected originals that may never be attached to a grade.

An explicit preview or a fact creates a reading obligation. Background recording does
not. Reading it cannot validate any claim or discharge graded evidence requirements.
"""
from pathlib import Path

import mobile_review as m
from review_dedicated import permitted as permitted_media
import review_origin as origin
import review_visual as visual
from review_objections import digest


def selected(root,state,name):
    """Record only a managed user's request, never an automatic camera sample or aid operation."""
    from review_flow_io import edit,active
    from review_verification import enabled
    if not name or not enabled(state) or state.get("closed") or state.get("halt"):
        return
    proof=origin.receipt(root,state,name)
    if not proof:
        return
    meta=m.read((root/proof["original"]).with_name("capture.json"),proof["sha256"])
    if not permitted_media(meta) or not meta.get("ready"):
        return
    sha=m.evidence(root,name,state)
    files={name:sha}
    tree=meta.get("tree")
    if tree and Path(tree).suffix.lower() in (".xml",".json",".uitree"):
        from review_flow_evidence import form
        tree_hash=m.evidence(root,tree,state)
        if form(tree,root,state)=="tree":
            files[tree]=tree_hash
    with edit(root,state) as b:
        active(root,m.snapshot(root)[0])
        m.need(not b.data.get("seal"),"已封稿，不再追加核图")
        key=next((k for k in meta.get("ids",[]) if k in b.tasks),None)
        key=key or b.data.get("focus") or next(iter(b.tasks))
        row=dict(task=key,files=files,receipts={name:proof},adjacent=tree)
        b.data["verification"]["media"].setdefault(digest(files),row)


def originals(b):
    """Return same-round visual sources and any directly adjacent, neutral layout."""
    data=b.data
    for item in (*data["verification"]["media"].values(),*data["facts"].values()):
        for name,sha in item.get("files",{}).items():
            if not visual.image_or_movie(name) or name not in item.get("receipts",{}):
                continue
            rows=[dict(file=name,sha=sha,form="image" if visual.still(name) else "video",
                       binding=item["receipts"][name])]
            if item.get("interval"):
                rows[0]["interval"]=item["interval"]
            for tree,h in item["files"].items():
                # Facts can contain free-form lead notes. Share only the paired device layout.
                if (tree.startswith("evidence/") and Path(tree).suffix.lower() in (".xml",".json",".uitree")
                    and (tree==item.get("adjacent") or (Path(tree).parent==Path(name).parent and
                         Path(tree).stem=="layout" and item["receipts"].get(tree,{}).get("sha256")
                         ==item["receipts"][name]["sha256"]))):
                    rows.append(dict(file=tree,sha=h,form="tree"))
            yield item["task"],rows


def refresh(b,checks):
    """One observation per original content. Never convert it into a decision on a claim."""
    v=b.data["verification"]
    seen={part["ref"] for note in checks.values() if note.get("decision") or note.get("observation_only")
          for part in note.get("seen",[])}
    scheduled={row["sha"] for key in v["audit_due"].values()
               for row in v["claims"][key]["evidence"]["records"]}
    due={}
    for key,rows in originals(b):
        if key not in b.tasks:
            key=key.partition(".")[0]
        if key not in b.tasks:
            key=next(iter(b.tasks))
        image=rows[0]["sha"]
        if image in scheduled:
            continue
        fresh=[r for r in rows if r["sha"] not in seen|scheduled]
        if not fresh:
            continue
        version=digest([b.data["scope"],"observation_only",image,[r["sha"] for r in fresh]])
        due[version[:24]]=dict(task=key,records=fresh,version=version)
        scheduled.update(r["sha"] for r in fresh)
        rid=b.tasks[key]["ids"][0]
        v["open"][rid+".context"]="原助手核对另行查看的图、片或相邻界面。无需改分或重复发令"
    v["look_due"]=due
    v["looked"]=sorted(note["version"] for note in checks.values() if note.get("observation_only"))


def material(root,state,entry,neutral):
    files=[]
    for row in entry["records"]:
        name=row["file"]
        m.need(m.evidence(root,name,state)==row["sha"],"待核复读原件有变化")
        if row.get("binding"):
            origin.receipt(root,state,name,row["binding"])
        if row["form"]=="tree":
            from review_flow_evidence import form
            m.need(form(name,root,state)=="tree","相邻材料不是界面树")
        files.append(neutral(root,row,True))
    return files
