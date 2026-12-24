"""Hand over a tested local helper as inert text. Never import, run or install a returned file."""
import hashlib
import re

import mobile_review as m
from review_guidance import INVALID
from review_objections import digest,scope
import review_workspace as book

need=m.need
FILE=re.compile(r"(?:(?:tools|scripts)/)?[A-Za-z0-9_][A-Za-z0-9_.-]{0,90}\.(?:py|sh|swift|js|zsh|bash)")
LOG=re.compile(r"samples/[A-Za-z0-9_][A-Za-z0-9_.-]{0,90}\.(?:log|txt|jsonl)")
FIELDS={"ids","artifact","file","tested_sha256","purpose","limits","log","checks","reviewed"}
CONTROL=("normal","variant","counter")
LIMIT=2_000_000


def original(base,relative,state):
    path=base/relative
    need(path.resolve()==path and path.is_file(),"支持文件路径异常")
    stat=path.stat()
    need(stat.st_nlink==1 and 0<stat.st_size<=LIMIT and state["start"]<=stat.st_mtime<=min(
        m.now()+1,m.capture_end(state)),"支持材料须为本轮小型独立文件")
    return path,stat.st_mtime_ns


def build(root,state,specs,doc):
    need(isinstance(doc,dict) and set(doc)==FIELDS and doc["reviewed"] is True,
         "请核普通、变化与反例，给完整手动工具说明，不接受执行命令字段")
    ids=doc["ids"]
    need(isinstance(ids,list) and ids and len(ids)==len(set(ids)) and
         all(k in specs and not m.hard(specs[k]) for k in ids),"只可关联本单明确业务题")
    need(state.get("identity") and doc["artifact"]==state["identity"]["sha"],"请核本单实装摘要")
    for key in ("purpose","limits"):
        text=doc[key]
        need(isinstance(text,str) and text.isprintable() and 0<len(text.strip())<=180 and
             text==text.strip(),"写清用途和限制，各限单行 180 字")
    need(isinstance(doc["file"],str) and FILE.fullmatch(doc["file"]) and
         isinstance(doc["log"],str) and LOG.fullmatch(doc["log"]),"只收本单助手脚本和本地验证日志")
    folder=book.home(root)
    path,created=original(folder,doc["file"],state)
    log,checked=original(folder,doc["log"],state)
    need(m.sha(path)==doc["tested_sha256"] and checked>=created,"脚本已变或测试在该版之前")
    raw=log.read_bytes()
    lines=raw.decode("utf-8-sig").splitlines()
    checks=doc["checks"]
    need(isinstance(checks,dict) and set(checks)==set(CONTROL) and
         all(type(n) is int and 1<=n<=len(lines) and lines[n-1].strip() for n in checks.values())
         and len({lines[n-1].strip() for n in checks.values()})==3,"三种校验分别给有效且不同的日志行号")
    data=dict(spec=doc,scope=scope(state),start=state["start"],proof=hashlib.sha256(raw).hexdigest())
    return dict(data,version=digest(data)[:16])


def publish(root,state,specs,doc):
    book.active(root,state)
    entry=build(root,state,specs,doc)
    with book.edit(root,state,"offers",live=True) as rows:
        need(doc["file"] in rows or len(rows)<24,"请先撤回不再适用的手动工具")
        rows[doc["file"]]=entry
    return describe(root,entry)


def withdraw(root,state,name,version):
    with book.edit(root,state,"offers") as rows:
        need(name in rows and rows[name]["version"]==version,"手动工具版本已变化")
        del rows[name]
    return dict(withdrawn=name,version=version)


def describe(root,entry):
    doc=entry["spec"]
    return dict(version=entry["version"],support_dir=str(book.home(root)),
                review_required=True,**{k:doc[k] for k in ("ids","file","purpose","limits","log","checks","tested_sha256")})


def available(root,state,specs,ids,*,all_ids=False):
    """Show only controls for the requested case and topic. Bad offers cannot block normal work."""
    if (not state.get("workflow_release") or not state.get("identity") or (not ids and not all_ids)
            or m.user_controls(root) or m.manual_stop_pending(root) or state.get("gate_pending")):
        return [],[]
    if not all_ids and (state.get("closed") or state.get("halt") or m.now()>=m.capture_end(state)):
        return [],[]
    result=[]
    warnings=[]
    try:
        for name,entry in book.read(root,state,"offers").items():
            try:
                doc=entry["spec"]
                if not all_ids and set(ids).isdisjoint(doc["ids"]):
                    continue
                need(name==doc["file"] and entry==build(root,state,specs,doc),"手动工具或验证材料已变")
                result.append(describe(root,entry))
            except INVALID:
                warnings.append("手动工具或验证材料待核，本次不推荐")
    except INVALID:
        warnings.append("手动工具说明暂不可用，按原流程继续")
    return result,warnings
