"""Per-node progress and immutable observations for supervised loops. No score writes."""
from pathlib import Path
import tempfile

import mobile_review as m
import review_guidance as guide
import review_timeline as timeline
from review_objections import digest
from review_template import binding

need = m.need


def folder(root):
    path = root/"review"/"repeats"
    need(path.resolve()==path and not path.is_symlink(), "批量记录目录异常")
    return path


def filename(root, state, rid, node):
    return folder(root)/(digest([binding(state,rid),node])+".json")


def load(path, state, *, skip_history=False):
    need(path.resolve()==path and path.is_file() and path.stat().st_size<=2097152, "进度文件异常")
    data = m.read(path)
    seal = data.pop("checksum",None)
    need(digest(data)==seal and path.name==digest([data["binding"],data["node"]])+".json",
         "进度文件名或内容已变")
    if data["binding"]!=binding(state,data["id"]):
        if skip_history and any(data["binding"]==binding(dict(state,start=start),data["id"])
                                for start,_ in state.get("windows",[])):
            return None
        raise ValueError("进度与本单、安装件或题号不符")
    return data


def summary(data, *, live=False):
    result = {k:data[k] for k in ("id","node","total","attempted","confirmed","pending","status","updated",
              "checkpoints","reason","gaps","last","task","first_verified_s","started","clip","marker",
              "input_trace","last_mismatch","template","mode","template_to_first_s") if k in data}
    result["not_attempted"] = data["total"]-data["pending"]
    result["unconfirmed"] = data["pending"]-data["confirmed"]
    result.pop("pending")
    if data.get("attempted",0) > data["pending"]:
        result["attempt_note"] = "attempted 累计尝试，含重试。已核项看 confirmed，待核项看 unconfirmed。"
    if data["status"] == "核对中" and not live:
        result["status"] = "进行中或异常中断，先核进程与现场"
    if result["unconfirmed"]:
        result["next"] = ("先核原件和现场。--resume --verified N 确认已生效的连续前缀总数。"
                          "仅在核实其后均未生效时另加 --retry，否则停下手核。")
    elif data["status"]!="完成":
        result["next"] = "核对现场后，同一节点带 --resume 继续。"
    return result


def recent(root,state,ids=(),node=None):
    """A stale hint must not cause an action to be repeated or block a normal command."""
    entries,result = {},{}
    warning = "批量记录异常，先核本单原件和当前状态，切勿重跑已发动作"
    try:
        direct = ids and node is not None
        paths = ([filename(root,state,rid,node) for rid in ids] if direct else folder(root).glob("*.json"))
        for path in paths:
            try:
                if direct and not path.exists() and not path.is_symlink():
                    continue
                value = load(path,state,skip_history=True)
                if not value or (ids and value["id"] not in ids) or (node is not None and node!=value["node"]):
                    continue
                rid = value["id"]
                if value["updated"]>entries.get(rid,{}).get("updated",0):
                    entries[rid] = summary(value)
            except guide.INVALID:
                result["repeat_warning"]=warning
    except guide.INVALID:
        result["repeat_warning"]=warning
    if entries:
        result["repeat_progress"]=entries
    return result


class Journal:
    def __init__(self, root, state, specs, rid, node, plan, total, resume):
        self.root, self.state, self.specs = root, state, specs
        box = folder(root)
        box.mkdir(mode=0o700,exist_ok=True)
        self.path = filename(root,state,rid,node)
        need(not self.path.is_symlink(), "进度路径异常")
        if resume:
            data = load(self.path,state)
            need(data["plan"]==plan and data["total"]==total,
                 "输入、判据、来源或环境已变，不能套用原进度")
            need(data["status"]!="完成" and 0<=data["confirmed"]<=data["pending"]<=total,
                 "本任务已完成或进度异常，禁止重放")
            for item in data["history"]:
                path, sha = item
                need(m.evidence(root,path,state)==sha, "已留存的批量观察记录已变")
                receipt = m.read(root/path,sha)
                for key,value in receipt["proof"].items():
                    need(m.evidence(root,key,state)==value, "批量原件已变，须先核对")
            self.data = data
            self.verify_baseline()
        else:
            need(not self.path.exists(), "此节点已有批量进度，先查 status，恢复时追加 --resume")
            self.data = dict(id=rid,node=node,plan=plan,binding=binding(state,rid),total=total,started=m.now(),
                             confirmed=0,pending=0,attempted=0,checkpoints=0,history=[])
        self.directory = Path(tempfile.mkdtemp(prefix="repeat-",dir=root/"evidence"))

    def verify_baseline(self):
        checkpoint = self.data.get("baseline")
        if checkpoint:
            need(m.evidence(self.root,checkpoint["tree"],self.state)==checkpoint["sha"],
                 "上个核对点原件已变，禁止继续")
        else:
            need(not self.data["pending"], "未决操作缺少起点，严禁重发")

    def save(self, status, **fields):
        data = self.data
        data.update(fields,status=status,updated=m.now())
        need(self.path.parent==folder(self.root) and not self.path.is_symlink(), "批量记录位置异常")
        m.write(self.path,dict(data,checksum=digest(data)))

    def intent(self, end):
        # A lost reply (including a process kill between input and readback) is never a retry.
        data = self.data
        need(data["pending"]<end<=data["total"], "批次范围异常")
        self.save("核对中",attempted=data["attempted"]+end-data["pending"],pending=end)

    def log(self, info, snapshots, mark=False, sources=None):
        """An event is immutable even if a later run reconciles this batch."""
        data = self.data
        proof = dict(sources or {})
        proof.update({s["tree"]:s["sha"] for s in snapshots if s})
        row = dict(info,id=data["id"],node=data["node"],at=m.now(),proof=proof,
                   scope=data["binding"],from_index=data["confirmed"],to_index=data["pending"])
        path = self.directory/f"check-{len(data['history'])+1:04d}.json"
        need(path.resolve()==path and not path.exists() and not path.is_symlink(),"批量原件路径异常")
        m.write(path,row)
        name = str(path.relative_to(self.root))
        data["history"].append([name,m.sha(path)])
        data["last"] = name
        if info.get("gaps"):
            data["last_mismatch"] = name
        data["checkpoints"] = len(data["history"])
        if mark:
            try:
                tag = timeline.mark(self.root,self.state,self.specs,
                    f"批量核对 {data['id']} {row['from_index']}→{row['to_index']} · {row['result']}",
                    [data["id"]],[name,*proof])
                data["marker"] = tag["marker"]
            except guide.INVALID:
                data.pop("marker",None)
        else:
            data.pop("marker",None)
