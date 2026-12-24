"""Emit a single host action per unresolved incident. Do not call a provider from the CLI."""
import fcntl
import os

import mobile_review as m
from review_objections import digest,scope
import review_workspace as ws

ERRORS=(OSError,ValueError,KeyError,TypeError,AttributeError,RuntimeError)


def recipient(root):
    path=root.parent/".mobile-contacts"/(root.name+".json")
    if path.resolve()!=path or not path.is_file():
        return None
    row=m.read(path)
    parent=row.get("managerThreadId")
    if (row.get("root")==str(root) and m.text(parent) and parent!=row.get("threadId")
        and parent.isprintable() and not any(c.isspace() for c in parent)):
        return parent


def attach(root,state,out,role="lead"):
    from review_decision import enabled
    if not enabled(state) or not isinstance(out,dict):
        return
    try:
        if (state.get("closed") or state.get("halt") or m.now()>=state["deadline"]
                or m.manual_stop_pending(root) or m.user_controls(root)):
            return
        reason=str(out.get("reason") or (out.get("media") or {}).get("error") or "")
        capture=(out.get("restored") is False or any(x in reason for x in
                 ("未授权","授权失效","授权不属于","同权重绑","原许可已变","机位或系统版本变化",
                  "停止重绑","已尝试恢复","重试系统选择","授权任务","失效原因不明","本机位没有可用的单应用授权")))
        good=out.get("restored") is True or (bool((out.get("media") or {}).get("video")) and not reason)
        technical=out.get("attention",{}).get("technical",{})
        if capture or good:
            issue="capture"
            message="同权取证无法安全恢复，请核专机与许可。保留当前现场，不重发操作"
        elif technical.get("owner")=="主会话" or technical.get("overdue"):
            issue="technical-"+technical["ref"]
            message="技术委托缺有效回执，请核原委托，避免重复派出"
        else:
            return
        folder=ws.home(root) if role=="assistant" else root/"review"
        m.need(role in ("lead","assistant") and folder.resolve()==folder,"异常回执位置待核")
        path=folder/("incident-"+issue+".json")
        if good and not path.exists():
            return
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        with os.fdopen(os.open(folder/".incident.lock",os.O_RDWR|os.O_NOFOLLOW|os.O_CREAT,0o600),"r+") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            m.need(path.resolve()==path and not path.is_symlink(),"异常回执路径待核")
            current=m.read(path) if path.exists() else {}
            m.need(not current or current["scope"]==scope(state),"回执不属于本单")
            if good:
                if current and not current.get("resolved"):
                    m.write(path,dict(current,resolved=m.now()))
                return
            first=not current or bool(current.get("resolved"))
            if first:
                ref=digest([scope(state),role,issue,current.get("ref")])[:24]
                current=dict(scope=scope(state),ref=ref,role=role,issue=issue,prepared=m.now())
                m.write(path,current)
            ref=current["ref"]
        note=dict(ref=ref,owner="主会话",impact=message,role=role,delivered=False,
                  next="仅向原主会话报告一次。无已核地址时用受托平台原路回报，勿猜会话号" if first else
                       "同一事件已生成参数，送达待核。保留现场，不重复派单")
        out["manager_notice"]=note
        if first and (parent:=recipient(root)):
            note["t3_thread_send"]=dict(threadId=parent,mode="auto",clientRequestId="mobile-incident-"+ref,
                message=f"本单技术例外 {ref} · {role}，R={root}。{message}。只处理本单，不代评、不扩权。")
    except ERRORS:
        out["notice_warning"]="异常回执未能核实，仅向原主会话说明受阻情况，勿重发操作"
