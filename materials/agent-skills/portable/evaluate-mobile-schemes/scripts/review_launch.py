"""Explicit, single-package Android launch. No data clearing or arbitrary shell."""
from contextlib import contextmanager
from pathlib import Path
import re
import secrets

import mobile_review as m
import review_flow_io as io
from review_decision import enabled
from review_device import Device
from review_objections import digest
from review_package import installed_file
from review_rebind import current_task as front,ensure
import review_workspace as ws

need=m.need


def arguments(parser):
    parser.add_argument("device",choices=("adb",))
    parser.add_argument("--id",required=True)
    parser.add_argument("--activity",help="本包主入口，如 .MainActivity")
    parser.add_argument("--cold",action="store_true",help="显式冷启，不清除数据")
    parser.add_argument("--why",help="冷启或传公开夹具的业务理由")
    parser.add_argument("--extras",type=Path,help="本包公开 Intent 字符串参数 JSON，不接收 shell")
    parser.add_argument("--check",action="store_true",help="只读回上次启动的任务，不再发令")


def command(pkg,component,extras,cold):
    need(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)*",pkg)
         and m.text(component) and (component.startswith(".") or component.startswith(pkg+"."))
         and re.fullmatch(r"\.?[a-zA-Z_][\w]*(?:\.[a-zA-Z_]\w*)*",component,re.ASCII),
         "只可使用本包明确的入口类")
    need(isinstance(extras,dict) and len(extras)<=32,"只接受公开字符串参数")
    parts=["am","start","-W"]+(["-S"] if cold else [])+["-n",pkg+"/"+component]
    for key,value in extras.items():
        need(re.fullmatch(r"[a-zA-Z_][\w.]{0,90}",key,re.ASCII) and m.text(value)
             and re.fullmatch(r"[a-zA-Z0-9_+./=:][a-zA-Z0-9_+./=:-]*",value),
             "只接受本包的单值公开参数。复杂输入按原题协议编码，不传命令和凭证")
        parts.extend(["--es",key,value])
    need(sum(map(len,parts))<=65536,"启动参数过长")
    return parts


def verify_target(device,state):
    path=installed_file(device)
    need(".." not in Path(path).parts and
         device.shell("sha256sum",path).decode().split(maxsplit=1)[0]==state["identity"]["sha"],
         "当前安装件与本单不符，未启动")


def invoke(root,state,specs,args,thread=None):
    need(enabled(state) and args.id in specs,"仅限当前受管单的题号")
    io.active(root,state)
    board=io.load(root,state)
    initial=board.data["control"]
    lane=state
    where=root
    if thread:
        from review_explore import Explorer
        explorer=Explorer(root,state,specs,thread)
        where,lane=explorer.root,explorer.state

    def guard():
        io.authorized(root,state)
        b=io.load(root,state)
        need(b.data["control"]==initial,"接管状态已变化")
        if thread:
            explorer.check_context()
        else:
            need(not b.protected(),"保护中的现场不可冷启")

    @contextmanager
    def ledger():
        if thread:
            with ws.edit(root,state,"exploration",live=True) as db:
                yield db,None
        else:
            with io.edit(root,state) as b:
                yield b.data,b

    guard()
    dev=Device("adb",lane,guard)
    verify_target(dev,lane)
    if args.check:
        with ledger() as (db,_):
            ref=db.get("pending")
            op=db.get("ops",{}).get(ref,{})
            need(op.get("method")=="launch" and op["task"]==args.id and op["serial"]==lane["serial"]
                 and op["control"]==initial,"无本机本题待核启动")
    else:
        extras=m.read(args.extras) if args.extras else {}
        parts=command(lane["pkg"],args.activity,extras,args.cold)
        need(not (args.cold or extras) or m.text(args.why),"冷启或改变输入须说明本次业务理由")
        other=ws.read(root,state,"exploration") if thread else board.data
        need(not other.get("pending"),"前次操作未决，先独立读回，禁止冷启")
        previous=front(dev,guard) if args.cold else None
        from review_lane import grant_version,source
        if grant_version(where):
            from review_rebind import healthy,permitted,verify_installed
            grant=source(where,lane)
            if grant.get("rebind"):
                permitted(where,lane,dev,grant,guard)
                verify_installed(dev,grant,where.parent/".mobile-capture",guard)
            need(healthy(grant,guard),"未核清当前取证进程状态，先保护原件")
        ref=secrets.token_hex(12)
        with ledger() as (db,b):
            guard()
            need(not db.get("pending"),"另有待核操作，禁止重置现场")
            op=dict(method="launch",task=args.id,ids=[args.id],target=args.activity,control=initial,
                    serial=lane["serial"],epoch=board.epoch,status="uncertain",at=m.now(),issued=m.now(),
                    cold=args.cold,previous=previous,why=args.why,inputs=digest(extras))
            db.setdefault("ops",{})[ref]=op
            db["pending"]=ref
        raw=dev.shell(*parts,timeout=24).decode(errors="replace")
        need("Status: ok" in raw and "Error:" not in raw,"启动效果待核，保留现场，只用 launch --check")
    current=front(dev,guard)
    need(not op.get("cold") or op["previous"]!=current,"未证实新任务，保留现场，不重复启动")
    with ledger() as (db,b):
        guard()
        need(db.get("pending")==ref,"待核启动已变化")
        db["ops"][ref].update(status="observed",ended=m.now(),new_task=current,effect="foreground")
        db["pending"]=None
        if b:
            b.invalidate("restart")
        else:
            db.pop("scene",None)
    result=dict(task=current,serial=lane["serial"],operation=ref,status="foreground",
                note="仅确认指定安装件前台，输入和业务结果另核")
    try:
        data=ensure(where,lane,dev,guard)
        if data:
            result.update(capture_task=data["task"],restored=True)
    except (ValueError,RuntimeError,OSError,KeyError,TypeError) as exc:
        # The launch was confirmed. Repeating it would destroy a potentially valuable scene.
        result.update(restored=False,reason="前台已确认，取证尚未恢复。保留现场，勿重发启动。"+str(exc))
    return result
