"""Unpublished, per-item work. Only an explicit put/confirm may enter the grading writer."""
from copy import deepcopy
from pathlib import Path
import re

import mobile_review as m
import review_origin as origin
import review_visual as visual
from review_guidance import INVALID
from review_objections import digest, revision, scope
from review_rounds import count

need = m.need
FIELDS = {"facts","amend","stand","tier","why","observed","inferred","gap","follow","cause","review","issue","visual_gap",
          "evidence","tier3","retire_media","external","add_media","checked_media"}
CLIP = re.compile(r"evidence/clip-[a-z0-9_]+/(native|window)\.mp4")
MAX_BYTES = 2 * 1024 * 1024


def pending_clip(root,state,name):
    """Only a *running*, same-session managed capture can defer a submission."""
    if not isinstance(name,str) or not CLIP.fullmatch(name):
        return False
    try:
        path,info = m.evidence_path(root,str(Path(name).with_name("capture.json")),state)
        need(info.st_size<=65536,"采集回执过大")
        data = m.read(path)
        device = data["device"]
        window = device == "window"
        return (device in ("adb","hdc","window") and window==(Path(name).stem=="window")
                and data["status"]==("录制中" if window else "已发起设备录屏")
                and data["serial"]==state["serial"] and data["pkg"]==state["pkg"]
                and data.get("scope",scope(state))==scope(state)
                and not data.get("stopped") and data.get("ready",True) is True
                and state["start"]<=data["started"]<=m.now()+1
                and 0<data["seconds"]<=180
                and m.now()<=data["started"]+data["seconds"]+30)
    except INVALID:
        return False


def path_for(root,rid):
    folder = root/"review"/"drafts"
    need(folder.resolve()==folder and not folder.is_symlink(),"草稿目录异常")
    path = folder/(digest(rid)+".json")
    need(not path.is_symlink(),"草稿路径异常")
    return path


def get(root,state,rid):
    path = path_for(root,rid)
    if not path.exists():
        return None
    need(path.is_file() and path.stat().st_size<=MAX_BYTES,"草稿文件异常")
    data = m.read(path)
    expected = data.pop("checksum")
    need(data["id"]==rid and data["scope"]==scope(state) and expected==digest(data),"草稿来源或内容变化")
    return data


def discard(root,rid):
    path_for(root,rid).unlink(missing_ok=True)


def names(row):
    if isinstance(row.get("facts",row.get("amend")),dict):
        for item in row.get("facts",row.get("amend")).values():
            if isinstance(item,dict) and isinstance(item.get("refs"),list):
                yield from (r.get("file") for r in item["refs"] if isinstance(r,dict))
    for key in ("evidence","add_media"):
        if isinstance(row.get(key),dict):
            yield from row[key]


def waiting(root,state,row):
    return [name for name in names(row) if pending_clip(root,state,name)]


def store(root,state,rid,patch,*,reset=False):
    need(isinstance(patch,dict) and patch and set(patch)<=FIELDS,"请用 put 的逐题字段。草稿不接收旧预检凭据")
    old = None if reset else get(root,state,rid)
    base = revision(state,rid)
    need(not old or old["base"]==base,"本题原判已变，重看原件后用 --reset 重写草稿")
    row = deepcopy(old["row"]) if old else {}
    order = old.get("order",[]) if old else []
    for key,value in patch.items():
        if key=="checked_media":
            # Even if supplied by a put while a clip was in flight, this is only an ordering preference.
            need(isinstance(value,list) and all(isinstance(v,str) for v in value),"画面顺序须为路径数组")
            order = list(dict.fromkeys(value))
        elif value is None and key!="tier":
            row.pop(key,None)
        elif key in ("facts","amend"):
            need(isinstance(value,dict),"按条件号提交事实")
            merged={}
            for record in (row.get(key,{}),value):
                for group,fact in record.items():
                    for task in map(str.strip,group.split(",")):
                        if fact is None:
                            merged.pop(task,None)
                        else:
                            merged[task]=fact
            row[key]=merged
        elif key in ("evidence","add_media","external"):
            need(isinstance(value,dict),key+" 需要原件路径和查看说明")
            mapping = row.setdefault(key,{})
            for path,label in value.items():
                if label is None:
                    mapping.pop(path,None)
                else:
                    mapping[path] = label
        else:
            row[key] = value
    need(row,"草稿需要观察、判档或证据")
    data = dict(id=rid,scope=scope(state),base=base,row=row,order=order,at=m.now())
    path = path_for(root,rid)
    path.parent.mkdir(mode=0o700,exist_ok=True)
    import json
    raw = json.dumps(dict(data,checksum=digest(data)),ensure_ascii=False,allow_nan=False)
    need(len(raw.encode())<=MAX_BYTES,"请缩短草稿，将原件放入 evidence/")
    need(m.clock(state)[1]>0 and not (state.get("closed") or state.get("halt")),"本轮已结束")
    m.write(path,raw)
    return data


def checklist(root,state,specs,rid,row,waiting_for=()):
    """Independent diagnostics. record_items remains the authority even if this check passes."""
    problems = []
    if row.keys() & {"facts","amend","stand"}:
        # The decision validator checks all conditions together, including staged refs.
        return problems
    previous = state["items"].get(rid,{})
    gate = m.hard(specs[rid])
    if "tier" in row and row["tier"] is not None and not m.text(row.get("why")):
        problems.append("why 需写给档依据")
    expected = row.get("external",{})
    for name in names(row):
        if name in waiting_for:
            continue
        try:
            origin.check(root,state,name,gate,expected.get(name))
        except INVALID as exc:
            problems.append(f"{name} · {exc}")
    claim = row.get("tier3")
    if isinstance(claim,dict):
        plan = state.get("tier3_plan",{}).get(rid)
        if plan and isinstance(claim.get("checks"),list):
            try:
                count(plan,claim.get("outcome"),claim["checks"])
            except INVALID as exc:
                problems.append(str(exc))
        if claim.get("outcome")=="推断" and not (row.get("review") or previous.get("review")):
            problems.append("推断需给出可推翻判断的最短动作 review")
        if claim.get("outcome") in ("通过","反例","前提失败","推断"):
            files = set(names(row)) or set(previous.get("evidence",{}))
            if previous.get("tier")==2 and row.get("tier")==3:
                files.update(previous.get("evidence",{}))
            raw = {n for n in files if n.startswith("evidence/")
                   and n not in (state.get("identity") or {}).get("files",{})}
            if not any(Path(n).name!="capture.json" for n in raw):
                problems.append("缺本轮运行原件，需挂实测结果并在 checks 中定位")
            if isinstance(claim.get("checks"),list):
                for i,check in enumerate(claim["checks"],1):
                    if (isinstance(check,dict) and check.get("file") and check["file"] not in raw):
                        problems.append(f"checks 第 {i} 条须用本项运行原件，核实 "+str(check["file"])[:180])
    return problems


def preview(root,state,specs,rid,data):
    row = data["row"]
    wait = waiting(root,state,row)
    issues = checklist(root,state,specs,rid,row,wait)
    out = dict(row=row,waiting=wait,problems=issues)
    if data["base"]!=revision(state,rid):
        issues.append("原判已变，已保留本稿。核对新判与附件，取所需字段用 --reset 重写，或用 --reset --extend 从新判增补")
        if data["order"]:
            out["preferred_order"]=data["order"]
    if wait:
        return out
    prepared = {}
    error = m.record_items(root,state,specs,{rid:row},preview=True,prepared=prepared).get(rid)
    if error:
        if error not in issues:
            issues.append(error)
        return out
    effective = prepared[rid]
    media = visual.media_files(effective)
    old = state["items"].get(rid,{})
    order = [n for n in dict.fromkeys([*data["order"],*names(row),*old.get("media_order",old.get("checked_media",[])),
                                       *effective.get("evidence",{})]) if n in media]
    out.update(view=order,retained=[n for n in order if n not in set(names(row))],
               new=[n for n in order if n not in old.get("media_order",old.get("checked_media",[]))
                    or old.get("hashes",{}).get(n)!=effective["hashes"][n]])
    if issues or state.get("closed") or state.get("halt") or m.clock(state)[1]<=0:
        return out
    # Bind the record, expanded set of retained files, capture receipts, installation and time window.
    fingerprint = [data,state["start"],(state.get("identity") or {}).get("sha"),effective,order]
    out["token"] = digest(fingerprint)[:24]
    out["confirm"] = "confirm "+rid+"="+out["token"]+(" --viewed" if order and state.get("workflow_release")!="3.3.1" else "")
    return out


def queue(root,state,specs):
    if not (root/"review/drafts").exists():
        return {}
    result = {}
    for rid in specs:
        try:
            draft = get(root,state,rid)
            if draft:
                status = ("changed" if draft["base"]!=revision(state,rid) else
                          "waiting" if waiting(root,state,draft["row"]) else "review")
                result.setdefault(status,[]).append(rid)
        except INVALID:
            result.setdefault("unreadable",[]).append(rid)
    if result:
        result["hint"]="草稿未入账。review 项用 draft --id 题号 检查原件与缺口，已结束的单仅可查看。"
        if result.get("changed"):
            result["hint"]+="changed 项原判已变，先查看保留稿与新判，核实后重写。"
        return {"drafts":result}
    return {}


def confirm(root,state,specs,args):
    tokens = {}
    for item in args.tokens:
        rid,sep,token = item.partition("=")
        need(sep and rid in specs and rid not in tokens and re.fullmatch("[0-9a-f]{24}",token),
             "按 题号=token 逐项确认，保留完整回执，不重复")
        tokens[rid] = token

    def checked(rid,token):
        data = get(root,state,rid)
        need(data,"本题没有未提交草稿")
        previewed = preview(root,state,specs,rid,data)
        need(previewed.get("token")==token,"原判、草稿、附件或回执有变化。用 draft --id "+rid+" 重新核实")
        row = dict(data["row"])
        if previewed["view"] and state.get("workflow_release")!="3.3.1":
            need(args.viewed,"请逐件回看并核对本题效果，再显式加 --viewed")
            if not ("facts" in row or "amend" in row or "stand" in row):
                row["checked_media"] = previewed["view"]
        if not m.hard(specs[rid]) and not row.get("external"):
            from review_bundle import stamp
            row["_bundle"]=stamp(root,state,rid,row)
        return row

    batch,errors = {},{}
    for rid,token in tokens.items():
        try:
            batch[rid] = checked(rid,token)
        except INVALID as exc:
            # A questionable gate must be resolved before any dependent judgement.
            if m.hard(specs[rid]):
                raise
            errors[rid] = str(exc) or "草稿无法核实，请重新查看本题"
    # An entirely rejected confirmation must not advance the writer or retire drafts.
    need(batch,"、".join(rid+" "+reason for rid,reason in errors.items()) or "请给确认回执")
    return batch,errors


def defer(root,state,specs,batch):
    """Split off pending clips. Never postpone a failed gate or hide an invalid bundle."""
    if state.get("workflow")!="2.11" or not isinstance(batch,dict):
        return batch,[]
    todo,deferred = {},[]
    # Never let staging work (including a bad draft store) precede a gate correction.
    if any(m.hard(specs.get(k,{})) and isinstance(v,dict) and "tier" in v
           and (type(v["tier"]) is not int or v["tier"] not in (2,3)) for k,v in batch.items()):
        return batch,[]
    for rid,row in batch.items():
        if rid in specs and isinstance(row,dict) and "_bundle" not in row and (
                not m.hard(specs[rid]) or (type(row.get("tier")) is int and row["tier"] in (2,3))):
            try:
                if waiting(root,state,row):
                    # A late recording may be the only field in this patch.
                    # Never discard earlier observations or bypass a changed base.
                    store(root,state,rid,row)
                    deferred.append(rid)
                    continue
            except INVALID:
                pass  # No work may be silently lost. The ordinary writer will report the failure.
        todo[rid] = row
    return todo,deferred


def covers(draft,row,stored):
    """Only a full submission carrying the selected fields and labels replaces a draft."""
    if "tier" not in row or not stored:
        return False
    for key,value in draft["row"].items():
        # The writer can ignore extra fields on a gap or normalize a judgement.
        if key not in ("retire_media","add_media") and key not in stored:
            return False
        if key in ("evidence","external","add_media"):
            mapping = row.get("evidence" if key=="add_media" else key,{})
            if not isinstance(mapping,dict) or any(mapping.get(k)!=v for k,v in value.items()):
                return False
        elif key not in row or row[key]!=value:
            return False
    order = draft["order"]
    return not order or [n for n in row.get("media_order",row.get("checked_media",[])) if n in order]==order


def after_put(root,state,specs,batch,errors,result,*,confirmed=False):
    """An unrelated patch changes the base, never the pending draft or its attachments."""
    for rid,row in batch.items():
        if rid not in specs:
            continue
        try:
            if rid not in errors:
                draft = get(root,state,rid)
                if draft and (confirmed or row.get("facts") or row.get("amend") or covers(draft,row,state["items"].get(rid))):
                    discard(root,rid)
            elif isinstance(row,dict):
                details = [errors[rid]] if "facts" in row or "amend" in row else checklist(root,state,specs,rid,row)
                if not m.hard(specs[rid]) and "_bundle" not in row and not get(root,state,rid):
                    store(root,state,rid,row,reset=True)
                    details.append("原输入保留为草稿。draft --input 可只给变化字段，核后再确认。")
                if not row.get("checked_media") and "checked_media" in row:
                    details.append("无画面省略 checked_media，已有画面先目验再确认完整顺序。")
                if details:
                    result.setdefault("corrections",{})[rid] = details
        except INVALID as exc:
            result.setdefault("draft_warning",{})[rid]=str(exc)[:160]


def command(root,state,specs,args):
    need(state.get("workflow")=="2.11","草稿只用于日常测评")
    payload = getattr(args,"payload",{})
    need(isinstance(payload,dict),"按题号提供草稿")
    ids = list(dict.fromkeys((args.id or [])+list(payload)))
    need(all(rid in specs for rid in ids),"草稿题号不属于本单")
    need(not args.reset or payload,"--reset 须给新稿")
    need(not args.extend or payload and not args.discard,"--extend 需要增量输入")
    need(not args.discard or (args.id and not payload),"--discard 须指定题号，不能同时提交草稿")
    if args.input or args.discard:
        need(not state.get("closed") and not state.get("halt") and m.clock(state)[1]>0,"已结束，只读")
    if not ids:
        return queue(root,state,specs)
    if args.discard:
        for rid in ids:
            discard(root,rid)
        return {"discarded":ids}
    result = {"drafts":{},"hint":"核对原件与展示顺序，逐题确认。草稿和候选均不改分，无需填写已看，打开记录由主会话核实。"}
    def prepare(rid):
        row = payload.get(rid)
        if rid in payload:
            need(isinstance(row,dict),"逐项填写草稿")
            if m.hard(specs[rid]) and "tier" in row:
                need(type(row["tier"]) is int and row["tier"] in (2,3),"硬门槛失败或待核须立即用 put 交回，暂停业务")
            if "pick" in row:
                from review_timeline import expand_picks
                row = expand_picks(root,state,specs,rid,row,args)
            if args.extend:
                prior=state["items"].get(rid,{})
                need(not m.hard(specs[rid]) and prior.get("tier") is not None and
                     m.intact(root,state,specs[rid],prior),"--extend 需要本题原件仍有效的业务原判")
                need("add_media" not in row and (not get(root,state,rid) or args.reset),
                     "增补用 evidence。有草稿时直接补字段，或核实后用 --reset --extend 从已判稿重起")
                # Reuse a judgement only on explicit request. A new tier requires its own rationale.
                if row.get("tier",prior["tier"])!=prior["tier"]:
                    need(m.text(row.get("why")) and (m.text(row.get("observed")) or m.text(row.get("inferred"))),
                         "改档须给出新的实测或推断与判档理由")
                old={k:v for k,v in prior.items() if k in FIELDS and k not in ("checked_media","tier3")}
                old["evidence"]={**prior.get("evidence",{}),**row.get("evidence",{})}
                for name in row.get("retire_media",[]):
                    old["evidence"].pop(name,None)
                old["evidence"]={k:v for k,v in old["evidence"].items() if v is not None}
                row={**old,**row,"evidence":old["evidence"]}
                need("tier3" in row or "tier3" not in prior,
                     "原判有三档记录，增补时请明确给出沿用或修正后的 tier3。仅补画面可用 add_media")
            draft = store(root,state,rid,row,reset=args.reset)
        else:
            draft = get(root,state,rid)
        if draft:
            result["drafts"][rid] = preview(root,state,specs,rid,draft)

    for rid in ids:
        try:
            prepare(rid)
        except INVALID as exc:
            if len(ids)==1 or m.hard(specs[rid]):
                raise
            result.setdefault("errors",{})[rid] = str(exc) or "本题草稿待核"
    if not payload or args.file or args.from_id:
        from review_timeline import collect
        result["candidates"] = collect(root,state,specs,ids,args)
    if state.get("workflow_release"):
        from review_insights import receipt
        receipt(root,state,specs,result,ids)
    return result
