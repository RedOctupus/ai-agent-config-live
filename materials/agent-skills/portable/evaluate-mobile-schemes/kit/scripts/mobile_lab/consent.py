"""Single-app system chooser. The lab installer accepts only new, unassigned emulators."""
import argparse
import json
from pathlib import Path
import re
import secrets
import socket
import time
from xml.etree import ElementTree as ET

from lab import Pair, HERE, build, PACKAGE, require, fingerprint

COMPANION="cn.lab.projection"


def remote(port,ticket,command):
    with socket.create_connection(("127.0.0.1",int(port)),timeout=6) as sock:
        sock.sendall((ticket+" "+command+"\n").encode())
        with sock.makefile("rb") as stream:
            line=stream.readline()
        if not line:
            raise EOFError("取证端尚无状态回执")
        return json.loads(line)


def top(adb,pkg):
    records=[s for s in adb("shell","dumpsys","activity","activities").splitlines()
             if re.match(r"^\s*topResumedActivity=ActivityRecord\{",s)]
    require(len(records)==1,"无法确认唯一的前台任务")
    found=re.search(r"\bu0 "+re.escape(pkg)+r"/\S+ t(\d+)\b",records[0])
    require(found,"目标应用未在本机位前台")
    return int(found[1])


def projection_active(adb):
    info=adb("shell","dumpsys","media_projection")
    return bool(re.search(r"\("+re.escape(COMPANION)+r",\s*uid=\d+\): TYPE_SCREEN_CAPTURE",info))


def recorder_ready(adb,pkg,expected,port,ticket):
    """The OS reports the projection before Recorder.serve accepts connections.

    Repeat only a read-only status on the same forward, never a system choice or grant.
    """
    def still_authorized():
        require(top(adb,pkg)==expected,"等待取证端时任务已切换")
        require(projection_active(adb),"等待取证端时原授权服务已退出")

    for delay in (0,.1,.2,.4,.8):
        if delay:
            time.sleep(delay)
            still_authorized()
        try:
            reply=remote(port,ticket,"status")
        except (EOFError,ConnectionError):
            continue
        require(isinstance(reply,dict) and reply.get("target")==pkg and reply.get("active") is False
                and not reply.get("error"),"取证端与原授权不符或已开始采集")
        still_authorized()
        return
    raise ValueError("单应用授权后取证端仍未就绪，未开始采集")


def confirm_task(adb,pkg,expected):
    """System UI may dismiss before MediaProjection has attached. Never tap a second time."""
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        try:
            current=top(adb,pkg)
        except ValueError:
            time.sleep(.25)
            continue
        require(current==expected,"同一应用已切换任务，拒绝绑定")
        if projection_active(adb):
            require(top(adb,pkg)==expected,"授权检查期间前台任务发生变化")
            return expected
        time.sleep(.25)
    raise ValueError("原任务或单应用授权服务未就绪，未启动采集")


def prepare(pair,role="lead",*,pkg=PACKAGE,label="港湾工坊",compile=True,apk=None):
    require(pair.owned(role) and pair.devices[role].get("apk") and not pair.data.get("assessment"),
            "仅可为尚未交付的新实验机准备单应用授权")
    pair.ready(role)
    folder=pair.root
    adb=lambda *args:pair.adb(role,*args)
    if compile:
        apk=build(folder/("rec"+str(time.time_ns())),sources=HERE/"projector",
                  filename="review.apk",signing=folder/"projector-key")
    require(apk is not None and apk.resolve().is_relative_to(folder),"只安装本机编译的测试辅助包")
    require("Success" in adb("install","--no-incremental","-r","-t",str(apk)),"辅助包未安装")
    data=grant(adb,pair.devices[role]["serial"],pkg,label,apk)
    path=folder/("consent.json" if role=="lead" else "aid-consent.json")
    with path.open("x") as stream:
        path.chmod(0o600)
        json.dump(data,stream)
    return path


def single_app(tree,label):
    """The recents list can arrive after the picker shell. No input during discovery."""
    for attempt in range(4):
        ui=tree()
        system=[x for x in ui if x.get("package")=="com.android.systemui"]
        require(any(x.get("text")=="Share or record an app" for x in system),"非选择单应用页面")
        matching=[x for x in system if label in (x.get("text"),x.get("content-desc"))]
        targets=[x for x in matching if not x.get("resource-id")]
        require(len(targets)<=1,"同名单应用授权目标不唯一，停止选择")
        if targets:
            return targets[0]
        if attempt<3:
            time.sleep(.32)
    raise ValueError(f"单应用最近任务未就绪。系统节点 {len(system)}，同名 {len(matching)}，可选 0")


def grant(adb,serial,pkg,label,apk):
    """Requires a verified helper, explicit authority and a guarded command runner."""
    expected=top(adb,pkg)

    def tree():
        raw=adb("exec-out","uiautomator","dump","/dev/tty")
        return list(ET.fromstring(raw[raw.index("<hierarchy"):raw.index("</hierarchy>")+12]).iter("node"))

    def choose(nodes):
        require(len(nodes)==1 and nodes[0].get("package")=="com.android.systemui","必须唯一命中系统单应用授权项")
        bounds=nodes[0].get("bounds","")
        require(re.fullmatch(r"\[\d+,\d+\]\[\d+,\d+\]",bounds),"授权控件边界不明")
        a,b,c,d=map(int,re.findall(r"\d+",bounds))
        require(a<c and b<d,"授权控件不可见")
        adb("shell","input","tap",str((a+c)//2),str((b+d)//2))

    ticket=secrets.token_hex(24)
    adb("shell","am","start","-W","-n",COMPANION+"/.Approve","--es","target",pkg,"--es","ticket",ticket)
    ui=tree()
    require(any(x.get("package")=="com.android.systemui" and
                x.get("resource-id")=="com.android.systemui:id/screen_share_dialog_title" and
                "本单取证" in x.get("text","") for x in ui) and
            any(x.get("package")=="com.android.systemui" and x.get("text")=="A single app" for x in ui) and
            not any(x.get("text")=="Entire screen" for x in ui),"非单应用系统确认页，停止")
    choose([x for x in ui if x.get("resource-id")=="android:id/button1" and x.get("text")=="Start"])
    choose([single_app(tree,label)])
    confirm_task(adb,pkg,expected)
    port=int(adb("forward","tcp:0","localabstract:review_"+ticket))
    recorder_ready(adb,pkg,expected,port,ticket)
    return dict(mode="single-task",serial=serial,target=pkg,task=expected,
                ticket=ticket,port=port,sha=fingerprint(apk),created=time.time())


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("pair",type=Path)
    p.add_argument("--role",choices=["lead","aid"],default="lead")
    a=p.parse_args()
    print(prepare(Pair(a.pair),a.role))
