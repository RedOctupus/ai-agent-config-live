"""Per-run, non-grading tool reports. The project desk owns disposition."""
import fcntl
import json
import os
import time
from review_objections import check, digest, note, scope, REF

FILE = "tool-reports.json"


def read(root, state):
    path = root/"review"/FILE
    check(path.resolve() == path and not path.is_symlink(), "工具回报路径异常")
    if not path.exists():
        return []
    check(path.is_file(), "工具回报文件异常")
    data = json.loads(path.read_bytes())
    check(data["scope"] == scope(state), "工具回报不属于本轮")
    rows = data["entries"]
    check(isinstance(rows,list), "工具回报须核对")
    for row in rows:
        check(REF.fullmatch(row["ref"]) and isinstance(row["id"],str)
              and row["kind"] in ("检查异常","主动报告","命令异常")
              and row["key"]==digest([scope(state),row["id"],row["kind"],row["details"]])
              and row["at"] and isinstance(row["details"],dict)
              and (not row.get("resolution") or (note(row["resolution"]) and row["handled_at"])),
              "工具回报须核对")
    check(len({r["ref"] for r in rows})==len(rows), "重复的工具回报编号")
    return rows


def summary(root,state):
    try:
        pending = [{k:r[k] for k in ("id","ref","kind")} for r in read(root,state) if not r.get("resolution")]
        if pending:
            return dict(tool_pending=pending,tool_hint="台账由主会话核对，勿重复求助或据此扣分。")
    except (ValueError,KeyError,TypeError,AttributeError,OSError,RuntimeError):
        return dict(tool_warning="工具回报文件异常，需主会话核对。交回时另述缺口。")
    return {}


def update(root,state,*,rid=None,kind=None,details=None,ref=None,resolution=None):
    from mobile_review import snapshot, write, stamp
    from eval_experience import safe_record
    folder = root/"review"
    check(folder.resolve()==folder and folder.is_dir(), "工作区无效")
    fd = os.open(folder/".tool-reports.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        current,specs = snapshot(root)
        check(scope(current)==scope(state) and current.get("workflow")=="2.11","工作区已更换")
        rows = read(root,current)
        now = stamp(time.time())
        if resolution is not None:
            row = next((r for r in rows if r["ref"]==ref),None)
            check(row, "未找到本轮工具回报")
            message = note(resolution)
            if row.get("resolution"):
                check(row["resolution"]==message, "已处置，不能覆盖原记录")
                return ref
            row.update(resolution=message,handled_at=now)
            event = "工具回报已处置"
        else:
            check(rid in specs or (rid=="run" and kind=="命令异常"),"回报须对应本轮题号")
            key = digest([scope(current),rid,kind,details])
            prior = [r for r in rows if r["key"]==key]
            if prior and not prior[-1].get("resolution"):
                return prior[-1]["ref"]
            ref = digest([key,len(prior)])[:24]
            rows.append(dict(id=rid,kind=kind,ref=ref,key=key,at=now,details=details))
            event = "工具回报待核"
        write(folder/FILE,dict(scope=scope(current),entries=rows))
    safe_record(root,event,ref)
    return ref


def report(root,state,rid,details):
    fields = {"tool","expected","actual","evidence","impact","fallback"}
    check(isinstance(details,dict) and set(details)==fields,
          "请填 tool、expected、actual、evidence、impact、fallback。无原件写明原因。")
    return update(root,state,rid=rid,kind="主动报告",details={k:note(v) for k,v in details.items()})
