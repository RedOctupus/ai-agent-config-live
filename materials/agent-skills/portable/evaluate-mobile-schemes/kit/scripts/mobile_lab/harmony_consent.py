"""Local HarmonyOS 19 setup. A system dialog is still required for each window stream."""
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import tempfile
import time

from assignment import m
from lab import require
import harmony_build
import review_hap as hap
import review_harmony as window
from review_capture import emulator_pid
from review_device import Device
from review_package import measure


def forward(dev,*args):
    return dev.run(*dev.prefix,"fport",*args,timeout=8).decode()


def mapping(dev,port):
    tcp="tcp:"+str(port)
    expected=[dev.prefix[-1],tcp,tcp,"[Forward]"]
    return [s.split() for s in forward(dev,"ls").splitlines()].count(expected)==1


def pairing(items,owner,target):
    visible=[row.get("text","") for row in items if row.get("hostWindowId")==str(owner["task"])]
    codes=[code[5:] for code in visible if re.fullmatch("本机配对 [0-9a-f]{32}",code)]
    require(visible.count("窗口核验")==1 and visible.count("仅窗口 "+str(target))==1 and len(codes)==1,
            "没有唯一的本机窗口配对页")
    return codes[0]


def checked_install(dev,source,record,install):
    """Resume only a recorded installation on this same lane. Never replace a pre-existing app."""
    sha=m.sha(source)
    require(record.resolve()==record,"本机位安装证明路径异常")
    if record.is_file():
        data=m.read(record)
        hap.confirm(dev,data,sha)
        return data
    require(install,"缺本机位独立安装记录，请先确认该测试机的首次准备")
    def log(k,v):
        with record.with_suffix(".jsonl").open("a") as log:
            import json
            log.write(json.dumps({"at":m.now(),k:v},ensure_ascii=False)+"\n")
    data=measure(dev,source,True,lambda _:dev.guard(),log)
    hap.confirm(dev,data,sha)
    m.write(record,data)
    return data


def subject(folder,dev,lane,prepare,root):
    info=lane["identity"]
    source=Path(info["artifact"])
    require(source.suffix.lower()==".hap" and source.is_file() and source.resolve()==source and
            info["sha"]==m.sha(source) and hap.manifest(source)["name"]==lane["pkg"],
            "实装件不是本单原始 HAP")
    lead=m.snapshot(root)[0]
    if dev.prefix[-1]==lead["serial"]:
        require(info==lead["identity"] and (root/info["record"]).resolve()==root/info["record"],
                "缺主评机位的原始安装记录")
        data=m.read(root/info["record"],info["files"][info["record"]])["identity"]
        hap.confirm(dev,data,info["sha"])
        return data
    return checked_install(dev,source,folder/"subject.json",prepare)


def helper(folder,dev):
    file=folder/"recorder.hap"
    desc=folder/"recorder.json"
    require(file.resolve()==file and desc.resolve()==desc,"辅助包路径被重定向")
    if not file.exists():
        with tempfile.TemporaryDirectory() as tmp:
            built=harmony_build.build(Path(tmp)/"project")
            m.write(desc,dict(sha=m.sha(built)))
            with file.open("xb") as out,built.open("rb") as source:
                shutil.copyfileobj(source,out)
    require(m.sha(file)==m.read(desc)["sha"] and hap.manifest(file)["name"]==window.COMPANION,
            "本地辅助包与本单不符")
    return checked_install(dev,file,folder/"capture-install.json",True)


def enter(dev,identity):
    info=identity["stamp"]
    require(all(re.fullmatch(r"[a-zA-Z0-9_.]+",info[k]) for k in ("ability","module")),
            "未识别主入口，请自行进入目标前台")
    result=dev.shell("aa","start","-b",dev.pkg,"-a",info["ability"],"-m",info["module"])
    require(result.strip()==b"start ability successfully.","无法启动已核对的单一主入口")
    return await_front(dev)


def await_front(device):
    until=time.monotonic()+8
    while time.monotonic()<until:
        time.sleep(.18)
        try:
            return window.foreground(device)
        except ValueError:
            device.guard()
    raise ValueError("未能确认本单应用已在前台，重新核查机位")


def detach(dev,port):
    if mapping(dev,port):
        tcp="tcp:"+str(port)
        forward(dev,"rm",tcp,tcp)
        require(not mapping(dev,port),"单窗口转发尚未释放")


def release(dev,old):
    """Revoke this exact previous grant. Do not touch a different app, port or process."""
    port=old["port"]
    require(old["serial"]==dev.prefix[-1] and old["mode"]==window.MODE and
            type(port) is int and 1024<port<65536,"已有授权属于其他机位")
    pid=dev.shell("pidof",window.COMPANION).decode().strip()
    if pid:
        require(pid==str(old["helper_pid"]) and mapping(dev,port),"辅助进程或转发归属不明")
        require(window.command(old,"CHECK "+old["ticket"])=="IDLE "+str(old["task"]),
                "录制占用中，未打断现有会话")
        require(window.command(old,"END "+old["ticket"])=="CLOSED","未确认关闭上次配对")
        # A new ability instance needs a new onCreate. Stop only the matching, idle test helper.
        if dev.shell("pidof",window.COMPANION).decode().strip()==pid:
            dev.shell("aa","force-stop",window.COMPANION)
    detach(dev,port)


def activate(folder,lane,guard,root,where,prepare):
    dev=Device("hdc",lane,guard)
    serial=dev.prefix[-1]
    require(lane["pkg"]!=window.COMPANION,"辅助包不能作为评测目标")
    owner=emulator_pid(serial)
    window.calibration(dev)
    private=folder/(where.name+"-"+serial.split(":")[-1])
    require(private.resolve()==private,"辅助包目录异常")
    private.mkdir(exist_ok=True,mode=0o700)
    subject_proof=subject(private,dev,lane,prepare,root)
    if prepare and not dev.shell("pidof",dev.pkg).strip():
        enter(dev,subject_proof)
    current=window.foreground(dev)
    companion=Device("hdc",dict(lane,pkg=window.COMPANION),guard)
    proof=helper(private,companion)
    prior=folder/(where.name+".json")
    if prior.exists():
        old=m.read(prior)
        require(old["root"]==str(where) and old["target"]==dev.pkg and old["emulator"]==owner,
                "旧授权不是该测试机本单，禁止代关")
        release(dev,old)
    require(not dev.shell("pidof",window.COMPANION).strip(),"辅助包有未核会话，未覆盖")
    window.foreground(dev,current)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    tcp="tcp:"+str(port)
    data=dict(current,serial=serial,target=dev.pkg,mode=window.MODE,auto_window=True,
              ticket=secrets.token_hex(24),port=port,emulator=owner,subject=subject_proof,helper=proof)
    result=dev.shell("aa","start","-b",window.COMPANION,"-a","EntryAbility",
                     "--pi","window",current["task"],"--pi","port",port)
    require(result.strip()==b"start ability successfully.","未能打开配对页")
    paired=False
    try:
        peer=await_front(companion)
        data["helper_pid"]=peer["pid"]
        code=pairing(window.nodes(companion),peer,current["task"])
        window.foreground(companion,peer)
        require("result:OK" in forward(dev,tcp,tcp) and mapping(dev,port),"机位转发未确认")
        guard()
        require(window.command(data,"PAIR "+code+" "+data["ticket"])=="PAIRED "+str(current["task"]),
                "辅助应用未确认当前窗口")
        guard()
        require(enter(dev,subject_proof)==current,"原窗口变化，未保存配对")
        window.check_origin(data,dev,lane["identity"]["sha"])
        guard()
        require(window.command(data,"CHECK "+data["ticket"])=="IDLE "+str(current["task"]),
                "转发或窗口状态不明")
        paired=True
        return data
    finally:
        if not paired:
            guard()
            detach(dev,port)
