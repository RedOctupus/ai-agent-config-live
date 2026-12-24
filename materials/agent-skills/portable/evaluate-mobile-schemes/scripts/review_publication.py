"""Verified presentation copies. Never change the recorded grade, hashes or evidence."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

import review_visual as visual


def verified_bytes(path, expected):
    data = path.read_bytes()
    if not data or hashlib.sha256(data).hexdigest()!=expected:
        raise ValueError("展示字节与登记摘要不符")
    return data


def asset(root, name, expected, stage):
    """Use immutable, content-named files for inline images and playback in local readers."""
    import review_origin as origin
    path = root/name
    if (not origin.canonical(name) or not name.startswith("evidence/") or path.resolve()!=path
            or not path.is_file() or visual.checksum(path)!=expected):
        raise ValueError("画面原件缺失、路径或摘要变化")
    store = root/"review/media"
    dest = store/(expected+path.suffix.lower())
    if store.is_symlink() or dest.is_symlink():
        raise ValueError("画面展示目录异常")
    if dest.is_file() and visual.checksum(dest)==expected:
        return dest
    if not stage:
        raise ValueError("展示副本缺失或摘要变化")
    store.mkdir(exist_ok=True)
    # Stream large clips. Validate the actual bytes copied, not a previous stat or read.
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        copy = Path(tmp)/"verified"
        digest = hashlib.sha256()
        with path.open("rb") as src, copy.open("xb") as out:
            for block in iter(lambda:src.read(1024*1024),b""):
                out.write(block)
                digest.update(block)
        if digest.hexdigest()!=expected:
            raise ValueError("复制期间原件变化")
        # Replace the local derivative, never write through a hard link to an original.
        copy.chmod(0o600)
        os.replace(copy,dest)
    return dest


def warn(view, rid, name):
    issues = view["_unavailable"].setdefault(rid,[])
    if name not in issues:
        issues.append(name)
    row = view["items"].get(rid)
    if row is not None:
        row["visual_gap"] = "原件待核，未展示 " + "、".join(issues) + "。" + view["_notes"].get(rid,"")
        row["publication_gap"] = True


def project(root, state, *, stage=False):
    """Render and status use the same exclusions. The view is never saved as state.json."""
    import review_origin as origin
    if "_unavailable" in state:
        return state
    view = dict(state,items={},feedback=[],_media={},_unavailable={},_notes={})
    for rid,row in state["items"].items():
        item = view["items"][rid] = dict(row)
        view["_notes"][rid] = row.get("visual_gap","")
        if not row.get("evidence"):
            continue
        item["evidence"] = dict(row["evidence"])
        for name in row["evidence"]:
            if not name.startswith("evidence/"):
                continue
            try:
                path = root/name
                expected = row.get("hashes",{}).get(name)
                if state.get("audit_version"):
                    origin.receipt(root,state,name,row.get("receipts",{}).get(name))
                if visual.image_or_movie(name):
                    view["_media"][(rid,name)] = asset(root,name,expected,stage)
                elif not (origin.canonical(name) and path.resolve()==path and path.is_file()
                          and visual.checksum(path)==expected):
                    raise ValueError("证据原件缺失或变化")
            except (OSError,ValueError,TypeError,KeyError,RuntimeError):
                item["evidence"].pop(name)
                if visual.image_or_movie(name):
                    item.pop("checked_media",None)
                warn(view,rid,name)
    for original in state.get("feedback",[]):
        entry = dict(original)
        if entry.get("file"):
            try:
                p = Path(entry["file"])
                if not (p.is_file() and p.resolve()==p and visual.checksum(p)==entry["sha"]):
                    raise ValueError("反证变化")
            except (KeyError,OSError,ValueError,RuntimeError):
                entry["unavailable"] = entry.pop("file")
        if entry.get("unavailable"):
            warn(view,entry["id"],"人工反证")
        view["feedback"].append(entry)
        if original==state.get("human_halt"):
            view["human_halt"]=entry
    return view


def staged(root,view,rid,name):
    return view.get("_media",{}).get((rid,name),root/name)


def edition_hashes(root, report_only=False):
    """Fingerprint the files a reader will see. Never inspect legacy sidecars on a new job."""
    result = {}
    names = (("review.md","report-warning.json") if report_only else
             ("visual.html","visual.md","screens.json","gallery-warning.json"))
    for name in names:
        path = root/"review"/name
        if path.is_symlink():
            raise ValueError("展示文件路径异常")
        if name=="review.md" or name.startswith("visual.") or path.exists():
            result[name] = visual.checksum(path)
    return result


def _metadata(root,state,kind):
    prefix = "report" if state.get("report_only") else "gallery"
    return root/"review"/f"{prefix}-{kind}.json"


def _integrity(root,state):
    return dict(updated=state["updated"],files=edition_hashes(root,state.get("report_only")))


def published(root,view):
    from mobile_review import write
    warning = _metadata(root,view,"warning")
    if view["_unavailable"]:
        write(warning,dict(updated=view["updated"],issues=view["_unavailable"]))
    else:
        warning.unlink(missing_ok=True)
    if view.get("publication_version",0)>=2:
        write(_metadata(root,view,"integrity"),_integrity(root,view))


def published_gaps(root,state):
    """Warnings already shown by the current editions."""
    path = _metadata(root,state,"warning")
    if path.is_file() and not path.is_symlink():
        try:
            saved = json.loads(path.read_bytes())
            if (saved.get("updated")==state["updated"] and isinstance(saved.get("issues"),dict)
                    and all(isinstance(names,list) and all(isinstance(n,str) for n in names)
                            for names in saved["issues"].values())):
                return saved["issues"]
        except (OSError,ValueError,AttributeError):
            pass
    return {}


def published_view(root,state):
    """Exclude live damage before a manual rebuild, even if the last edition was clean."""
    terminal = state.get("closed") or state.get("halt")
    current = terminal and state.get("publication_version")
    gaps = published_gaps(root,state)
    if not current and not gaps:
        return state
    if current:
        view = project(root,state)
        view["_primary_issues"] = bool(view["_unavailable"])
        if not state.get("report_only") and not state.get("halt"):
            from review_gallery import reviewed_extras
            _,view["_extras"] = reviewed_extras(root,state,view,None,stage=False)
        if state.get("publication_version",0)>=2:
            try:
                path = _metadata(root,state,"integrity")
                if path.is_symlink() or json.loads(path.read_bytes())!=_integrity(root,state):
                    raise ValueError("展示文件变化")
            except (ValueError,OSError,RuntimeError):
                warn(view,"判档原稿" if state.get("report_only") else "图文版","展示文件或清单缺失或变化")
                view["_edition_changed"] = True
                view["_extras"] = {}
    else:
        view = dict(state,items={k:dict(v) for k,v in state["items"].items()},
                    _notes={k:v.get("visual_gap","") for k,v in state["items"].items()},_unavailable={})
    view["_new_issues"] = any(set(names)-set(gaps.get(rid,())) for rid,names in view["_unavailable"].items())
    # Do not restore a withdrawn reference before a new edition has been published.
    for rid,names in gaps.items():
        item = view["items"].get(rid)
        if item is not None:
            item["evidence"] = {k:v for k,v in item.get("evidence",{}).items() if k not in names}
            if any(visual.image_or_movie(n) for n in names):
                item.pop("checked_media",None)
            extras = view.get("_extras",{}).get(rid,{})
            for name in names:
                extras.pop(name.removeprefix("补充图 "),None)
        for name in names:
            warn(view,rid,name)
    return view


def entry_points(root,view):
    """Shared read-only handoff for CLI, progress view and assistant index."""
    folder = root/"review"
    primary = folder/"visual.html"
    result = {"read_first":str(folder/"review.md")}
    problems = view.get("_unavailable",{})
    if view.get("report_only"):
        if problems:
            # Keep the established diagnostic field for readers. The only report is review.md.
            result.update(unavailable=problems,gallery_warning="材料待核，核对后用 repair 修复原稿。" + "、".join(problems))
        if view.get("_new_issues") or view.get("_edition_changed"):
            result.pop("read_first",None)
        return result
    if problems:
        result.update(unavailable=problems,gallery_warning="材料待核，核对后用 gallery 重建图文版。" + "、".join(problems))
    if (folder/"gallery-error.txt").exists():
        result["gallery_warning"] = "请检查 review/gallery-error.txt，修复后用 gallery 重建图文版"
    elif view.get("halt"):
        return result
    elif view.get("_new_issues") or view.get("_edition_changed"):
        # A live mismatch may invalidate inline images in both Markdown editions.
        if view.get("_primary_issues"):
            result.pop("read_first",None)
    elif primary.is_file() and not primary.is_symlink():
        result.update(gallery=str(primary),read_first=str(primary))
    return result
