"""Human-readable evidence inventory. No scoring or access to the device."""
import json
from pathlib import Path
import re

from rubric_ids import hard

STILLS = {".jpg", ".jpeg", ".png", ".webp"}
MOVIES = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".3gp"}


def still(path):
    return not str(path).startswith("source/") and Path(path).suffix.lower() in STILLS


def recording(path, caption=""):
    return (not str(path).startswith("source/") and Path(path).suffix.lower() in MOVIES
            and not str(path).lower().endswith("-burst.mp4")
            and not re.search("连拍合成|截图合成|非原生录屏", str(caption)))


def image_or_movie(path):
    return not str(path).startswith("source/") and (still(path) or Path(path).suffix.lower() in MOVIES)


def required(spec):
    material = [spec.get(k) for k in ("evidence","anchors","action","rubric")]
    return bool(re.search("录屏|录像|视频证据|连续视频|逐帧", json.dumps(material, ensure_ascii=False)))


def picture_requirements(spec, *, anchors=True):
    evidence = spec.get("evidence") or []
    if not isinstance(evidence,list):
        evidence = [evidence]
    explicit = [*evidence, *(spec.get("anchors") or {}).values()] if anchors else evidence
    return list(dict.fromkeys(str(line) for line in explicit
                if re.search(r"截图|截屏|屏幕快照|screen[ -]?shots?",str(line),re.I)))


def before_after(spec):
    return any(re.search(r"前后.{0,8}(?:截图|截屏)|(?:截图|截屏).{0,8}前后",line)
               for line in picture_requirements(spec))


_PICTURE=r"(?:截图|截屏|屏幕快照|screen[ -]?shots?)"
_MOVIE=r"(?:连续)?(?:录屏|录像|视频证据|视频|逐帧)"
_CHOICE=re.compile(rf"{_PICTURE}\s*或(?:者)?\s*{_MOVIE}|{_MOVIE}\s*或(?:者)?\s*{_PICTURE}",re.I)
_NEGATIVE=re.compile(rf"(?:无需|不需(?:要)?|不用|不要求)\s*(?:采集|提供|上传|提交)?\s*(?:{_PICTURE}|{_MOVIE})",re.I)


def media_rules(spec):
    """Preserve conjunctive requirements. Only resolve explicit direct choices and negations."""
    clean={}
    choices=False
    def simplify(value):
        nonlocal choices
        if isinstance(value,dict):
            return {k:simplify(v) for k,v in value.items()}
        if isinstance(value,list):
            return [simplify(x) for x in value]
        if isinstance(value,str):
            line=_NEGATIVE.sub("",value)
            stripped,n=_CHOICE.subn("",line)
            choices=choices or bool(n)
            return stripped
        return value
    for field in ("evidence","anchors","action","rubric"):
        clean[field]=simplify(spec.get(field))
    picture=bool(picture_requirements(clean))
    video=required(clean)
    return dict(image=picture,video=video,pair=before_after(clean),
                either=choices and not picture and not video)


def media_files(row):
    return {name for name,caption in row.get("evidence",{}).items()
            if name.startswith("evidence/") and (still(name) or recording(name,caption))}


def check_order(row, order, aliases=None):
    """A declaration by the operator. Can check membership but cannot certify eyesight."""
    if not isinstance(order,list) or not order or not all(isinstance(k,str) for k in order):
        raise ValueError("兼容字段 checked_media 仅指定本项图片和连续视频的展示顺序")
    paths = [(aliases or {}).get(k,k) for k in order]
    expected = media_files(row)
    if len(set(paths))!=len(paths) or set(paths)!=expected:
        missing = "、".join(sorted(expected-set(paths)))
        raise ValueError("checked_media 须恰好列出本项全部截图与连续视频，每份一次" +
                         ("。未核对 "+missing if missing else ""))
    return paths


def summary(state, specs, *, legacy=False):
    """Count references, never label a clip as covering a requirement solely by its suffix."""
    total, images, videos, missing, required_ids, no_recording, explained = [], [], [], [], [], [], []
    screenshots, no_screenshot, unchecked = [], [], []
    gate_images, gate_recordings, checked = [], [], []
    for rid, spec in specs.items():
        gate = hard(spec) or spec.get("hard_gate")
        if gate and legacy:
            continue  # Preserve the inventory in pre-upgrade sealed reports.
        row = state.get("items",{}).get(rid,{})
        refs = row.get("evidence",{})
        image = any(still(k) for k in refs)
        movie = any(recording(k,v) for k,v in refs.items())
        if not gate:
            total.append(rid)
            if not image and not movie:
                missing.append(rid)
        if image:
            (gate_images if gate else images).append(rid)
        if movie:
            (gate_recordings if gate else videos).append(rid)
        rules=media_rules(spec) if state.get("workflow_release") in ("3.2.0","3.3.1") and not legacy else None
        if state.get("workflow_release")=="3.3.1" and media_files(row):
            reads=state.get("verification",{}).get("lead_views",{}).get(rid,[])
            complete=reads and all(r["opened"] for r in reads) and (
                {x["file"] for x in reads}=={row.get("receipts",{}).get(k,{}).get("original",k)
                                            for k in media_files(row)})
            (checked if complete else unchecked).append(rid)
            if row.get("facts"):
                continue
        if row.get("facts") or (state.get("workflow_release")=="3.3.1" and not row):
            if row.get("checked_media"):
                checked.append(rid)
            continue
        if (rules["image"] if rules else picture_requirements(spec,anchors=not legacy)):
            screenshots.append(rid)
            if not image:
                no_screenshot.append(rid)
        if state.get("workflow_release")!="3.3.1" and state.get("media_curation") and media_files(row):
            (checked if row.get("checked_media") else unchecked).append(rid)
        if (rules["video"] if rules else required(spec)):
            required_ids.append(rid)
            if not movie:
                no_recording.append(rid)
        if row.get("visual_gap"):
            explained.append(rid)
    return dict(business=len(total), images=images, recordings=videos, no_visual=missing,
                gate_images=gate_images,gate_recordings=gate_recordings,checked=checked,
                recording_required=required_ids, no_recording=no_recording, explained=explained,
                screenshot_required=screenshots,no_screenshot=no_screenshot,unchecked=unchecked,
                review_needed=[k for k in specs if k in state.get("items",{}) and
                               (k in state.get("_unavailable",{}) or k in unchecked or (k not in explained and
                               not state["items"][k].get("facts") and (k in missing or k in no_recording or k in no_screenshot)))])


def overview(data):
    return (f"业务 {data['business']} 项 · 已附截图 {len(data['images'])} 项 · "
            f"已附连续视频 {len(data['recordings'])} 项 · 两者均未附 {len(data['no_visual'])} 项")


def checksum(path):
    from mobile_review import proof_hash
    info = path.stat()
    return proof_hash(path,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def supplemental(root, state, manifest=None, strict=False):
    """Display-only, immutable images. Bind to the exact row and source file."""
    from review_report import fingerprint
    from mobile_review import evidence
    if manifest is None:
        path = root/"review/screens.json"
        if path.is_symlink() or not path.is_file():
            return {}
        try:
            manifest = json.loads(path.read_text())
        except (ValueError,OSError):
            if strict:
                raise
            return {}
    if not isinstance(manifest,dict):
        if strict:
            raise ValueError("补充截图清单格式无效")
        return {}
    result = {}
    for rid, item in manifest.items():
        try:
            row = state["items"][rid]
            if not isinstance(item,dict) or item["row_sha256"] != fingerprint(row):
                raise ValueError("原判已经变化")
            for name, entry in item["images"].items():
                path = root/name
                if not (name.startswith("evidence/") and still(name) and ".." not in Path(name).parts
                        and path.resolve() == path and path.is_file()
                        and (not state.get("closed_at") or path.stat().st_mtime <= state["closed_at"]+1)
                        and entry["sha256"] == evidence(root,name,state) and isinstance(entry["label"],str)
                        and entry["label"].strip()):
                    raise ValueError("截图路径、摘要或说明无效")
                if name not in row.get("hashes",{}):
                    result.setdefault(rid,{})[name] = "补充截图 · " + entry["label"]
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            if strict:
                raise ValueError(f"{rid} 补充截图无效 · {exc}") from exc
            result.pop(rid,None)
    return result


def build_manifest(root,state,labels):
    """Input maps each item to existing in-window images and reviewed captions."""
    from mobile_review import evidence
    from review_report import fingerprint
    if not isinstance(labels,dict):
        raise ValueError("需要按题号提供图片和说明")
    out = {}
    for rid, files in labels.items():
        row = state["items"].get(rid)
        if not row or not isinstance(files,dict):
            raise ValueError(f"无对应判档或图片说明 {rid}")
        images = {}
        for name, label in files.items():
            if (not name.startswith("evidence/") or not still(name) or ".." in Path(name).parts
                    or (root/name).resolve() != root/name):
                raise ValueError("仅接受本单 evidence/ 内的图片")
            if state.get("closed_at") and (root/name).stat().st_mtime > state["closed_at"]+1:
                raise ValueError("不能用封稿后产生的图片补充本轮")
            if state.get("audit_version"):
                from review_origin import check
                check(root,state,name,False)
            images[name] = dict(label=label,sha256=evidence(root,name,state))
        out[rid] = dict(row_sha256=fingerprint(row), images=images)
    supplemental(root,state,out,strict=True)
    return out


def shortlist(row, extras=None, picks=()):
    """Prefer a real recording and an image, or two useful stills. Keep data in reach."""
    refs = dict(row.get("evidence",{}))
    for name,label in (extras or {}).items():
        refs.setdefault(name,label)
    def key(pair):
        name,label = pair
        group = (0 if recording(name,label) else 1 if still(name) else
                 3 if Path(name).suffix.lower() in MOVIES else 2)
        return (group, name not in row.get("evidence",{}),
                picks.index(name) if name in picks else len(picks),
                next((i for i,mark in enumerate(("主证","关键","对照")) if label.startswith(mark)),3),
                not bool(re.search(r"\d(?:秒|\s*[-–—~至:]\s*\d)", label)))
    ranked = sorted(refs.items(),key=key)
    # For reviewed rows, respect the agent's chosen before/after pair even if there is also a movie.
    chosen = row.get("media_order",row.get("checked_media",[]))
    if chosen and set(chosen)==media_files(row):
        ordered = [(name,refs[name]) for name in chosen]
        ordered += [p for p in ranked if p[0] not in chosen]
        return ordered[:2],ordered[2:]
    focus = ranked[:1]
    if len(ranked)>1:
        others = ranked[1:]
        if recording(*ranked[0]):
            others = [pair for pair in others if not recording(*pair)]
        focus.extend(others[:1])
    return focus, [p for p in ranked if p not in focus]
