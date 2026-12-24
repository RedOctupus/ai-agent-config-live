"""Per-item comparison and local evidence selection. No device calls, scoring or writes."""
from copy import deepcopy
import json
from pathlib import Path
import re

import mobile_review as m
import review_guidance as guidance
import review_origin as origin
import review_visual as visual
from review_objections import digest
from review_segment import PART, bound, clip_info

need=m.need
FIELDS=("before","after","pre_sample","image","before_image")
ISSUES={"mismatch","blocked","interrupted"}
ACTIONS={"tap","swipe","drag","input"}


def compare(rule,rows):
    """Check only explicit relationships. A matching label never establishes app behaviour."""
    notes=rule.get("notes",{})
    sequence=notes.get("sequence",[])
    actions=[r for r in rows if r.get("op") in ACTIONS and r.get("sent") is not None]
    result=dict(rule,action_lines=[r["line"] for r in actions],
                issues=[r["line"] for r in rows if r.get("outcome") in ISSUES],
                no_expect_lines=[r["line"] for r in actions if not r.get("conditions") and r.get("op")!="input"],
                read_lines=[r["line"] for r in rows if r.get("op")=="read" and r.get("observed") is not None])
    if notes.get("each"):
        result["check_each"]=[r["line"] for r in actions if not (
            r.get("after") and (r.get("values") or r.get("observed")))]
    if notes.get("continuous"):
        result["check_continuity"]=True
    unlabelled=[r["line"] for r in actions if "event" not in r]
    if sequence and unlabelled:
        result["unlabelled_lines"]=unlabelled
        result["notice"]="有动作未标记 event，无法自动对齐顺序。先看实发动作、回读和原件，勿据此重测。"
    elif sequence:
        # Start at each possible first action. Do not splice several attempts or
        # align the 'same' pair from unrelated runs. Treat intervening events conservatively.
        matches=[]
        for start,r in enumerate(actions):
            if r.get("event")!=sequence[0]:
                continue
            block=[]
            for phrase,event in zip(sequence,actions[start:]):
                if (event.get("event")!=phrase or event.get("outcome") in ISSUES or
                        not event.get("after") or not event.get("before")):
                    break
                if block and (event.get("cycle")!=block[0].get("cycle") or
                              (notes.get("continuous") and event["line"]!=block[-1]["line"]+1)):
                    break
                block.append(event)
            if len(block)>len(matches):
                matches=block
        result.update(sequence_lines=[r["line"] for r in matches],missing=sequence[len(matches):])
        if notes.get("same"):
            i,j=notes["same"]
            result["same_locator"]=None
            if len(matches)>=j and matches[i-1].get("object") and matches[j-1].get("object"):
                result["same_locator"]=matches[i-1]["object"]==matches[j-1]["object"]
    if not actions:
        result["notice"]="此段未见该题被测动作的发令返回，另核手操或其他段。"
    return result


def summary(state,specs,ids,rows):
    rules=guidance.view(state,specs,ids,detail=True)["items"]
    return {rid:compare(rule,[r for r in rows if rid in r["ids"]]) for rid,rule in rules.items()}


def load_part(root,state,key,ids):
    need(isinstance(key,str) and PART.fullmatch(key),"无效的分段号")
    p=root/"review"/"segments"/(key+".json")
    need(p.resolve()==p and p.is_file() and p.stat().st_size<=8388608,"本单没有有效的分段索引")
    data=m.read(p)
    checksum=data.pop("checksum",None)
    need(digest(data)==checksum and data["scope"]==bound(state) and data["part"]==key,
         "本单、机位、安装件或分段索引已变")
    if not set(data["ids"]).intersection(ids):
        return None
    log=data["log"]
    files=data["files"]
    need(log==f"evidence/{key}/events.jsonl" and log in files,"动作记录与分段不符")
    for name,sha in files.items():
        need(name.startswith("evidence/") and m.evidence(root,name,state)==sha,"分段原件已变化，核原件")
        origin.check(root,state,name,False)
    need((root/log).stat().st_size<=33554432,"动作记录过大")
    events=[]
    with (root/log).open(encoding="utf-8") as stream:
        for i,line in enumerate(stream,1):
            r=json.loads(line)
            need(r["line"]==i and set(r["ids"])<=set(data["ids"]) and
                 all(r[k] in files for k in FIELDS if k in r),"分段记录与本段索引冲突")
            if set(ids).intersection(r["ids"]):
                events.append(r)
    need(m.sha(root/log)==files[log],"动作记录已变化")
    return data,events


class Index:
    """Short keys depend on bytes, capture identity and review scope, never list order."""
    def __init__(self,root,state,ids):
        self.root,self.state,self.ids=root,state,ids
        self.files={}
        self.keys={}
        self.warnings=[]
        self.parts=[]

    def add(self,name,ids,expected=None,previous=None,*,gate=False):
        need(origin.canonical(name),"原件须为规范相对路径")
        if name not in self.keys:
            proof=m.evidence(self.root,name,self.state)
            need(expected is None or proof==expected,"原件摘要与本单记录冲突")
            need(not origin.capture_receipt(self.root,{},name),"采集回执不能代替业务原件")
            binding=origin.check(self.root,self.state,name,gate,previous=previous)
            key="k"+digest([bound(self.state),name,proof,binding])[:12]
            need(key not in self.files,"候选原件短号冲突，请按原件提交")
            self.keys[name]=key,proof
            self.files[key]=dict(path=name,ids=[],kind=(
                "still" if visual.still(name) else "video" if visual.recording(name)
                else "source" if name.startswith("source/") else "file"))
        elif not gate:
            origin.check(self.root,self.state,name,False,previous=previous)
        key,proof=self.keys[name]
        need(expected is None or expected==proof,"原件摘要与本单记录冲突")
        targets=self.files[key]["ids"]
        targets.extend(k for k in ids if k not in targets)
        return key

    def capture(self,name):
        need(re.fullmatch(r"evidence/(shot|clip)-[a-z0-9_]+/capture\.json",name),"需要本单受管回执")
        path,info=m.evidence_path(self.root,name,self.state)
        need(info.st_size<=65536,"采集回执过大")
        data=m.read(path)
        fields=("video",) if path.parent.name.startswith("clip-") else ("image","tree")
        sources=[data[field] for field in fields if data.get(field)]
        need(sources and data.get("status") in ("待核图","待回看"),"采集尚未成功完成，保留原回执")
        for src in sources:
            need((self.root/src).parent==path.parent and Path(src).suffix.lower() in
                 (visual.MOVIES|visual.STILLS|{".xml",".json",".uitree"}),"回执未关联本次采集原件")
            self.add(src,self.ids)

    def previous(self,rid,targets):
        prev=self.state.get("items",{}).get(rid,{})
        for name,sha in prev.get("hashes",{}).items():
            try:
                self.add(name,targets,sha,prev.get("receipts",{}).get(name))
            except guidance.INVALID as exc:
                self.warnings.append(f"{rid} 原件暂不可复用。{exc}")

    def part(self,data,rows,rules):
        ids=[rid for rid in self.ids if rid in data["ids"]]
        log=self.add(data["log"],ids,data["files"][data["log"]])
        event_list=[]
        info=dict(part=data["part"],log=log,events=event_list,started=data["started"],profile=data.get("profile"),
                  remaining=data["remaining"],summary={
                      k:compare(rules[k],[r for r in rows if k in r["ids"]]) for k in ids})
        for r in rows:
            entry={k:r[k] for k in ("line","ids","step","cycle","event","op","ref","outcome","reason",
                                      "observed","values","previous","expected","at","to","gap_ms","requires","found",
                                      "conditions","members","by","destination","command") if k in r}
            targets=[k for k in ids if k in r["ids"]]
            for name in FIELDS:
                if name in r:
                    entry[name]=self.add(r[name],targets,data["files"][r[name]])
            event_list.append(entry)
        if data.get("clip"):
            try:
                c=clip_info(self.root,self.state,data["clip"],data["device"],False)
                need(c.get("status")=="待回看" and c.get("video") and
                     Path(c["video"]).parent==Path(data["clip"]).parent and visual.recording(c["video"]),
                     "录屏未完成或无有效终态")
                need(c.get("started")==data.get("clip_started") and isinstance(c.get("started"),(int,float))
                     and c["started"]<=data["started"],"录屏起点与分段不符")
                info["video"]=self.add(c["video"],ids)
                for r,entry in zip(rows,event_list):
                    if "requested" in r:
                        entry["wall_s"]=round(r["requested"]-c["started"],3)
            except guidance.INVALID as exc:
                self.warnings.append(f"{data['part']} 关联视频待核。{exc}")
        self.parts.append(info)


def expand(row,files,rid):
    """Only the evaluator chooses a file, writes a claim, sets a grade or attests media."""
    need(isinstance(row,dict) and row and set(row)<={
        "tier","why","observed","inferred","gap","follow","cause","review","issue","visual_gap",
        "evidence","checked_media","tier3","retire_media","external","add_media"},"请使用 put 的业务项字段")
    row=deepcopy(row)

    def path(key):
        need(isinstance(key,str) and key in files and rid in files[key]["ids"],
             f"{rid} 没有此候选或原件已变化，请重新核实短号")
        return files[key]["path"]

    for k in ("evidence","external","add_media"):
        if k in row:
            need(isinstance(row[k],dict),k+" 按候选短号写说明")
            row[k]={path(a):v for a,v in row[k].items()}
    for k in ("checked_media","retire_media"):
        if k in row:
            need(isinstance(row[k],list),k+" 须为本题画面短号列表")
            row[k]=[path(a) for a in row[k]]
    claim=row.get("tier3",{})
    for check in [*claim.get("checks",[]),claim.get("proof",{})]:
        if "file" in check:
            check["file"]=path(check["file"])
    return row


def stamp(root,state,rid,row):
    """Bind the selected originals and prior item until put. Other items can still advance."""
    files={}
    for field in ("evidence","add_media","checked_media","retire_media"):
        for name in row.get(field,[]):
            if name not in files:
                files[name]=[m.evidence(root,name,state),origin.check(root,state,name,False)]
    return digest([bound(state),state["start"],rid,state.get("items",{}).get(rid),files])


def build(root,state,specs,args):
    ids=list(dict.fromkeys(args.id))
    need(state.get("workflow")=="2.11" and state.get("identity"),"须已绑定本单安装件")
    need(all(k in specs and not m.hard(specs[k]) for k in ids+(args.from_id or [])),"只接受本单业务题")
    need(not args.emit or args.input is not None,"--emit 须给 --input")
    rules=guidance.view(state,specs,ids,detail=True)
    index=Index(root,state,ids)
    folder=root/"review"/"segments"
    need(folder.resolve()==folder,"分段目录异常")
    keys=args.part or sorted(p.stem for p in folder.glob("part-*.json"))
    for key in dict.fromkeys(keys):
        try:
            part=load_part(root,state,key,ids)
            if part:
                index.part(*part,rules["items"])
            else:
                need(not args.part,"该段与所选题号无交集")
        except guidance.INVALID as exc:
            if args.part:
                raise
            index.warnings.append(f"{key} 未列入。{exc}")
    index.parts.sort(key=lambda x:x["started"])
    for rid in ids:
        index.previous(rid,[rid])
    for rid in args.from_id or []:
        index.previous(rid,ids)
    for name in args.file or []:
        if Path(name).name=="capture.json":
            index.capture(name)
        else:
            index.add(name,ids)
    result=dict(guidance=rules,parts=index.parts,files=index.files,warnings=index.warnings,
                hint="短号只指原件。wall_s 是主机发令相对起录的时间，不能当视频秒段。逐题核实对象、轮次、首个异常与画面，再自行选证判档。")
    if args.input is not None:
        need(not (state.get("closed") or state.get("halt")) and m.clock(state)[1]>0,"本轮已收尾，仅查看候选原件")
        batch=m.read(args.input)
        need(isinstance(batch,dict) and batch and set(batch)<=set(ids),"请按本批题号给出主评选择")
        draft,errors={},{}
        for rid,row in batch.items():
            try:
                draft[rid]=expand(row,index.files,rid)
                if row.get("inferred") and (row.get("tier") in (0,1) or
                        row.get("tier3",{}).get("outcome") in ("反例","前提失败")):
                    index.warnings.append(rid+" 含推断。请确认失败的判据能指回原文或锚点，实测能独立支持。不要仅凭控件名称补出预期。")
            except guidance.INVALID as exc:
                draft.pop(rid,None)
                errors[rid]=str(exc)
        if draft:
            errors.update(m.record_items(root,state,specs,draft,preview=True))
        for k,row in draft.items():
            if k not in errors:
                try:
                    proof=stamp(root,state,k,row)
                    for field in ("evidence","add_media","checked_media","retire_media"):
                        for name in row.get(field,[]):
                            need(m.evidence(root,name,state)==index.keys[name][1],"预检期间原件已变化")
                    row["_bundle"]=proof
                except guidance.INVALID as exc:
                    errors[k]=str(exc)
        result.update(draft={k:v for k,v in draft.items() if k not in errors},errors=errors,
                      hint="仅预检，未写判档。核对 draft 后走 put，正式提交重新校验并固化原件。")
    return result
