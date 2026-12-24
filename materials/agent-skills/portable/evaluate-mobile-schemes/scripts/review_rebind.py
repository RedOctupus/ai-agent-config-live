"""Recover a single Android application on the same granted, idle emulator.

No installation, reset, product input, whole-display fallback or grant expansion.
A transaction is persisted before touching the Android chooser. An incomplete
attempt needs diagnosis, never another automatic click.
"""
import fcntl
import os
from pathlib import Path
import re
import tempfile
import time

import mobile_review as m
import review_consent as ui
import review_flow_io as io
import review_workspace as ws
from review_decision import enabled
from review_objections import scope,digest
from review_projection import Projector

need=m.need


def log_path(where):
    p=where.parent/".mobile-capture"/(where.name+"-recoveries.json")
    need(p.resolve()==p and not p.is_symlink(),"恢复记录路径异常")
    return p


def history(where):
    p=log_path(where)
    if not p.exists():
        return []
    need(p.is_file() and p.stat().st_size<=1024*1024,"恢复记录异常")
    row=m.read(p)
    need(isinstance(row,dict) and row.get("root")==str(where) and
         isinstance(row.get("events"),list) and row.pop("checksum",None)==digest(row),"恢复记录有变化")
    return row["events"]


def store(where,events):
    body=dict(root=str(where),events=events)
    m.write(log_path(where),dict(body,checksum=digest(body)))


def adb_runner(device,guard):
    def adb(*args):
        guard()
        value=device.run(*device.prefix,*args,timeout=18).decode(errors="replace").strip()
        guard()
        return value
    return adb


def current_task(device,guard):
    guard()
    device.focus()
    return ui.top(adb_runner(device,guard),device.pkg)


def boot_id(device):
    boot=device.shell("cat","/proc/sys/kernel/random/boot_id").decode().strip()
    need(re.fullmatch(r"[0-9a-f-]{36}",boot),"机位启动身份不明")
    return boot


def verify_installed(device,old,folder,guard):
    from review_device import Device
    from review_package import installed_file
    grant=old["rebind"]
    need(device.shell("getprop","ro.build.version.sdk").strip()==b"35" and
         device.shell("getprop","ro.kernel.qemu").strip()==b"1" and boot_id(device)==grant["boot"],
         "机位或系统版本变化，停止重绑")
    for pkg,expected,file in ((old["target"],grant["subject"],None),
                              (ui.COMPANION,old["sha"],"recorder.apk"),
                              ("cn.mobilelab.touch",old["pinch_sha"],"touch.apk")):
        guard()
        if file:
            apk=folder/file
            need(apk.resolve()==apk and apk.is_file() and m.sha(apk)==expected,"原授权辅助包变化")
        other=Device("adb",dict(pkg=pkg,serial=old["serial"]),guard)
        need(other.prefix==device.prefix,"设备通道有变化")
        path=installed_file(other)
        need(".." not in Path(path).parts and
             other.shell("sha256sum",path).decode().split(maxsplit=1)[0]==expected,
             "同包安装件或授权助手已变，停止重绑")


def idle(info,*,allow_partial=False):
    need(info.get("active") is False,"正在取证或状态不明，禁止切换前台")
    # A detached encoder (even at zero frames) is recoverable via watch / stop.
    # The service's status command reports encoded; watch additionally reports partial.
    need(allow_partial or not info.get("partial") and "encoded" not in info,
         "存在中断片段，先用当前会话保存，不能关闭原授权")


def healthy(old,guard,*,allow_partial=False):
    client=Projector(old,old["target"],old["serial"],guard)
    try:
        info=client.status()
    except (ConnectionError,TimeoutError,EOFError):
        return False
    except ValueError as exc:
        if "回执中断" in str(exc):
            return False
        raise
    idle(info,allow_partial=allow_partial)
    return not info.get("problem") and not info.get("codec")


def crashed(device,old):
    """Missing projection alone might be user revocation. Require a newer confirmed crash."""
    out=device.shell("dumpsys","activity","exit-info",ui.COMPANION).decode(errors="replace")
    first=re.search(r"ApplicationExitInfo #0:(.*?)(?=ApplicationExitInfo #|\Z)",out,re.S)
    if not first:
        return False
    row=first[1]
    stamp=re.search(r"timestamp=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})",row)
    if not stamp or not re.search(r"\breason=(?:4|5)\s*\((?:APP )?CRASH(?: NATIVE|_NATIVE|\(NATIVE\))?\)",row):
        return False
    if not re.search(r"process="+re.escape(ui.COMPANION)+r"(?:\s|$)",row):
        return False
    # Android formats timestamps in the emulator time zone.
    from datetime import datetime
    offset=device.shell("date","+%z").decode().strip()
    if not re.fullmatch(r"[+-]\d{4}",offset):
        return False
    event=datetime.strptime(stamp[1]+offset,"%Y-%m-%d %H:%M:%S.%f%z").timestamp()
    return old.get("created",float("inf"))<event<=m.now()+1


def renew(device,old,task,guard):
    folder=Path(old["root"]).parent/".mobile-capture"
    adb=adb_runner(device,guard)
    raw=adb("shell","dumpsys","media_projection")
    if "TYPE_SCREEN_CAPTURE" in raw:
        need(ui.projection_active(adb) and raw.count("TYPE_SCREEN_CAPTURE")==1,
             "已存在其他共享或归属不明，停止恢复")
        client=Projector(old,old["target"],old["serial"],guard)
        status=client.status()
        idle(status)
        client.request("close")
        for _ in range(8):
            if "TYPE_SCREEN_CAPTURE" not in adb("shell","dumpsys","media_projection"):
                break
            time.sleep(.12)
        else:
            raise ValueError("原共享仍在，停止恢复")
    need(current_task(device,guard)==task,"恢复前现场变化")
    data=ui.grant(adb,old["serial"],old["target"],old["rebind"]["label"],folder/"recorder.apk")
    need(data["task"]==task and data["sha"]==old["sha"] and data["mode"]=="single-task","新授权任务或助手不符")
    return dict(old,**data)


def sample(client,guard):
    # Static pages can stop after the first buffer. Request one new frame
    # from the same projection. Never duplicate pixels or send app input.
    begin=time.monotonic()
    refreshed=False
    while (elapsed:=time.monotonic()-begin)<2:
        guard()
        encoded=client.status().get("encoded",0)
        if encoded>=2:
            break
        if encoded==1 and not refreshed and elapsed>=.4:
            refreshed=True
            client.request("probe-frame")
        time.sleep(.09)
    client.check()


def probe(device,data,guard):
    folder=Path(data["root"]).parent/".mobile-capture"
    dest=Path(tempfile.mkdtemp(prefix="diagnostic-",dir=folder))
    client=Projector(data,data["target"],data["serial"],guard)
    client.start(photo=True)
    try:
        client.image(dest/"frame.png")
    finally:
        client.stop()
    guard()
    client.start()
    try:
        sample(client,guard)
    finally:
        info=client.stop(dest/"test.mp4")
    need(info.get("reason")=="completed" and info.get("audio") is False and info.get("decoded") is True
         and info.get("frames",0)>1,"恢复短片无效，未继续发令")
    return dict(folder=dest.name,frames=info["frames"],audio=False,decoded=True,
                image_sha=m.sha(dest/"frame.png"),video_sha=m.sha(dest/"test.mp4"))


def permitted(where,state,device,old,guard,*,idle=True):
    lead=Path(state["root"])
    grant=old.get("rebind")
    need(enabled(state) and device.adb and device.pkg==state["pkg"] and
         device.prefix[-2:]==("-s",state["serial"]) and old["mode"]=="single-task" and
         isinstance(grant,dict) and grant["subject"]==state["identity"]["sha"] and
         m.text(grant["label"]) and grant["until"]>=state["deadline"]>m.now(),
         "没有当前机位、安装件、时限内的单应用恢复许可")
    guard()
    current,specs=m.snapshot(lead)
    io.active(lead,current)
    need(current.get("identity")==state["identity"] and scope(dict(current,serial=state["serial"]))==scope(state)
         and current["deadline"]==state["deadline"],"本单或安装身份已变")
    board=io.load(lead,current)
    need(board.data["control"]==grant["control"],"接管状态变化，停止自动恢复")
    if grant["role"]=="assistant":
        from review_flow_support import Queue
        assignment=Queue(lead,current,specs).contact()
        need(where==ws.home(lead)/"samples" and assignment["assistantSerial"]==state["serial"]
             and current["serial"]!=state["serial"],"探索机位已变")
        pending=ws.read(lead,current,"exploration").get("pending")
    else:
        need(grant["role"]=="lead" and where==lead and current["serial"]==state["serial"],"主评机位已变")
        pending=board.data["pending"] or board.protected()
    if idle:
        need(not pending,"存在未决操作或受保护现场，不切前台，先核读回")


def preflight(where,state,device,guard):
    from review_lane import source,grant_version
    old=source(where,state)
    token=grant_version(where)
    folder=where.parent/".mobile-capture"
    path=folder/(where.name+".json")
    def check():
        permitted(where,state,device,old,guard)
        need(grant_version(where)==token and source(where,state)==old,"原许可已变，暂停恢复")
    check()
    fd=os.open(folder/".approval.lock",os.O_RDWR|os.O_NOFOLLOW|os.O_CREAT,0o600)
    with os.fdopen(fd,"r+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        check()
        task=current_task(device,check)
        ok=healthy(old,check)
        if task==old["task"] and ok:
            return old
        need(task!=old["task"] or crashed(device,old),"原授权失效原因不明，请主会话核实，不重试系统选择")
        events=history(where)
        attempt=digest([old["scope"],old["task"],old.get("created"),token,task])
        need(not any(r["id"]==attempt for r in events),"已尝试恢复，核对失败回执，勿重复选择")
        verify_installed(device,old,folder,check)
        row=dict(id=attempt,role=old["rebind"]["role"],serial=old["serial"],target=old["target"],
                 previous=old["task"],to=task,start=m.now(),status="running",
                 cause="task" if task!=old["task"] else "crash",scope=old["scope"])
        events.append(row)
        store(where,events)
        candidate=None
        try:
            new=renew(device,old,task,check)
            need(new["task"]==task and new["mode"]=="single-task" and
                 all(old.get(k)==new.get(k) for k in ("target","serial","root","scope","rebind","pinch_sha","sha")),
                 "新绑定与原权限不符")
            check()
            need(current_task(device,check)==task,"系统选择后前台不符")
            candidate=new
            proof=probe(device,new,check)
            need(proof["audio"] is False and proof["decoded"] is True and proof["frames"]>1,"静音验证或解码未通过")
            check()
            need(current_task(device,check)==task,"短片结束时前台不符")
            check()
            m.write(path,new)
            candidate=None
            row.update(end=m.now(),status="restored",proof=proof)
        except (ValueError,OSError,RuntimeError,KeyError,TypeError,AttributeError) as exc:
            row.update(end=m.now(),status="blocked",reason=str(exc)[:230])
            if candidate is not None:
                # Never leave a failed idle diagnostic reachable solely by an uncommitted ticket.
                # A takeover, changed task or an incomplete clip always takes precedence.
                try:
                    check()
                    need(current_task(device,check)==task,"前台已变")
                    client=Projector(candidate,candidate["target"],candidate["serial"],check)
                    status=client.status()
                    idle(status)
                    check()
                    client.request("close")
                    row["released"]=True
                except (ValueError,OSError,RuntimeError,KeyError,TypeError,AttributeError,EOFError):
                    row["released"]=False
            raise
        finally:
            store(where,events)
        return new


def ensure(where,state,device,guard):
    """Run before identifying an action target. A plain readback must never open a chooser."""
    from review_lane import grant_version,source
    if not enabled(state) or not getattr(device,"adb",False) or grant_version(where) is None:
        return
    data=source(where,state)
    if not data.get("rebind"):
        return
    token=grant_version(where)
    permitted(where,state,device,data,guard,idle=False)
    if current_task(device,guard)!=data["task"] or not healthy(data,guard,allow_partial=True):
        data=preflight(where,state,device,guard)
        token=grant_version(where)
    elif getattr(device,"prepared_grant",None)!=token:
        verify_installed(device,data,where.parent/".mobile-capture",guard)
    guard()
    need(grant_version(where)==token and source(where,state)==data,"原许可已变，停止取证")
    device.prepared_grant=token
    return data
