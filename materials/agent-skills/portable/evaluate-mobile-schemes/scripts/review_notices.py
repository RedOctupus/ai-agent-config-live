"""Small, revision-specific review notes. No dependency on user inboxes or the grading writer."""
import mobile_review as m
import review_workspace as book
from review_guidance import INVALID
from review_objections import digest,revision

LEVELS=("red","yellow","green")
need=m.need


def short(value):
    need(isinstance(value,str) and value.isprintable() and 1<=len(value.strip())<=240,
         "请填 1–240 字单行说明")
    return value.strip()


def cite(root,state,name,at):
    _,sha=book.material(root,state,name)
    return dict(file=name,at=short(at),sha=sha)


def post(root,state,specs,rid,level,name,at,gap,remedy,*,expected=None):
    need(rid in specs and level in LEVELS,"请指定本单题号、优先级")
    version=revision(state,rid)
    need(expected is None or expected==version,"判档已更新，先核对新原件")
    entry=dict(id=rid,level=level,proof=cite(root,state,name,at),gap=short(gap),next=short(remedy),
               revision=version)
    token=digest(entry)[:20]
    with book.edit(root,state,"alerts") as rows:
        check,_=m.snapshot(root)
        need(version==revision(check,rid),"发布时本题已变，请先核新原件")
        if token not in rows:
            rows[token]=dict(entry,posted=m.now())
    return dict(ref=token,level=level,id=rid,delivery="支持目录已保存。未发送聊天，不能据此认定已送达或已改判。")


def resolve(root,state,token,reason):
    with book.edit(root,state,"alerts") as rows:
        need(token in rows and "resolution" not in rows[token],"疑点不存在或已经核结")
        rows[token].update(resolution=short(reason),resolved=m.now())
    return dict(resolved=token)


def intact(root,state,proof):
    try:
        return book.material(root,state,proof["file"])[1]==proof["sha"]
    except INVALID:
        return False


def current(root,state,*,verify=False):
    alerts=[]
    for token,x in book.read(root,state,"alerts").items():
        row=dict(x,ref=token)
        row["status"]=("已核结" if x.get("resolution") else
                       "原判已变，另核" if revision(state,x["id"])!=x["revision"] else "未核结")
        if verify and not intact(root,state,x["proof"]):
            row["status"]="材料变化，另核"
        alerts.append(row)
    return sorted(alerts,key=lambda a:(LEVELS.index(a["level"]),-a["posted"]))


def deliver(root,state,result,ids=(),*,node=False,closing=False):
    """Red at every command boundary, yellow on natural handovers, green only at close."""
    try:
        notes=current(root,state)
        if not notes:
            return
        show=[]
        nearby=0
        for x in notes:
            if x["status"]!="未核结" and not (closing and not x.get("resolution")):
                continue
            if closing or x["level"]=="red" or x["level"]=="yellow" and (node and not ids or x["id"] in (ids or [])):
                item={k:x[k] for k in ("id","level","ref","gap","next","status")}
                item.update(file=x["proof"]["file"],at=x["proof"]["at"])
                if item["file"].startswith("samples/") and not closing and not intact(root,state,x["proof"]):
                    result["support_warning"]="助手样本已变或缺失，请核原件。"
                    # Withdraw stale directions, but keep an urgent risk visible.
                    if item["level"]=="yellow":
                        continue
                    item["status"]="材料变化，另核"
                show.append(item)
            elif x["level"]=="yellow" and node:
                nearby+=1
        if nearby:
            result["other_notes"]=dict(count=nearby,hint="其他题有提示，切换到对应题时自然带出。")
        if show:
            count=8 if closing else 4
            result["support"]=dict(notes=show[:count],more=max(0,len(show)-count),
                hint="疑点只供主评核实。无需逐条回复或重做。完整记录见本单支持目录 alerts.json。")
    except INVALID as exc:
        result["support_warning"]="支持信息暂缺，按原件继续。"+str(exc)[:100]
    # No acknowledgement is written. An issue with the same ref is one issue.
