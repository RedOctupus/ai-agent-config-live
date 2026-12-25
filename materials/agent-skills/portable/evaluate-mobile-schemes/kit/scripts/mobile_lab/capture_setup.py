"""Manager-only setup of a dedicated Android or HarmonyOS emulator. The plan is offline, never evidence of user approval."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from assignment import m, scope
import consent
from lab import HERE, build, require, fingerprint
import review_flow_io as io
from review_flow_support import Queue
import review_lane
from review_objections import digest
from review_package import installed_file, measure
from review_projection import Projector
from review_verification import enabled
import review_workspace as ws
from review_device import Device


def context(root,role,label,prepare=False,dedicated=None,allow_rebind=False):
    state,specs=m.snapshot(root)
    require(enabled(state) and role in ("lead","assistant") and root.resolve()==root and
            state["root"]==str(root) and m.text(label) and label.isprintable(),"仅限已绑定的新版本单机位")
    io.active(root,state)
    board=io.load(root,state)
    where=root
    serial=state["serial"]
    if role=="assistant":
        where=ws.home(root)/"samples"
        serial=Queue(root,state,specs).contact().get("assistantSerial")
        require(serial and serial!=state["serial"] and not ws.read(root,state,"exploration").get("pending"),
                "原助手未绑定独立机位或尚有未决操作")
    else:
        require(not board.data.get("pending") and not board.protected(),
                "有未决操作或保护中的现场，授权会切前台，请先处理")
    require(isinstance(serial,str) and re.fullmatch(r"[A-Za-z0-9._:-]+",serial) and
            not serial.startswith("-") and where.resolve()==where and
            re.fullmatch(r"[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)*",state["pkg"],re.ASCII) and
            state["pkg"]!=consent.COMPANION,"包、机位或路径无效")
    lane=dict(state,serial=serial)
    plan=dict(role=role,label=label,serial=serial,pkg=state["pkg"],artifact=state["identity"]["sha"],
              scope=scope(lane),control=board.data["control"],generation=board.epoch,
              previous=review_lane.grant_version(where),deadline=state["deadline"])
    harmony=Path(lane["identity"].get("artifact","")).suffix.lower()==".hap"
    require(not prepare or harmony,"准备主入口只适用于授权的鸿蒙新机")
    if allow_rebind:
        require(not harmony and lane.get("workflow_release") in ("3.3.0","3.3.1"),"同权重绑只适用于本版 Android 新单")
        plan["allow_rebind"]=True
    if harmony:
        plan.update(device="hdc",prepare=prepare)
    if dedicated is not None:
        import harmony_machine as machines
        require(harmony and dedicated.is_absolute() and dedicated.resolve()==dedicated,"整机授权仅限本单新建鸿蒙专机")
        info=machines.owned(dedicated)
        ready=m.read(dedicated/"ready.json")
        require(info.get("dedicated") is True and info["kind"] in (role,"calibration")
                and ready["serial"]==serial and ready.get("dedicated") is True and
                all(ready.get(k)==v for k,v in m.read(dedicated/"calibration.json").items()),"对应专机绑定不符")
        plan.update(dedicated=str(dedicated),emulator=ready["process"],capture_mode="harmony-dedicated")
    elif not harmony:
        plan.update(gesture_helper="cn.mobilelab.touch")
    return where,lane,dict(plan,request=digest(plan)[:24])


def describe(root,role,label,prepare=False,dedicated=None,allow_rebind=False):
    """Read only local bindings. A request ID detects a mix-up between roles, runs or handbacks."""
    plan=context(root,role,label,prepare,dedicated,allow_rebind)[2]
    if plan.get("device")=="hdc":
        setup="首次安装助手机的被测 HAP 并启动主入口。" if role=="assistant" else "首次启动已绑定 HAP 的主入口。"
        if dedicated is not None:
            return dict(plan,notice=(setup if prepare else "")+"需本次明确许可，仅此新建的鸿蒙 6.1.1 专机。投放已校验投屏组件，录制该设备完整画面，含输入法和系统弹窗，无音频。不采集 Mac 桌面。")
        return dict(plan,notice="须先向用户明确说明并取得本次许可。"+(setup if prepare else "")+
                    "仅本机位本窗口，安装单窗口辅助 HAP。每段自动确认系统指定窗口授权框，无声音，不选整屏。")
    return dict(plan,notice="须先向用户说明并取得本次许可。仅本机位，安装或复用本单取证及双指测试助手，系统单应用授权，无音轨，不选整屏。"+
                     ("本授权同时允许同一安装件在原机冷启或取证进程确认崩溃后自动恢复，短暂切系统单应用页并核首帧和无声短片。" if allow_rebind else ""))


def helper(folder,name="recorder"):
    out=folder/(name+".apk")
    if out.exists():
        require(out.is_file() and out.resolve()==out and m.read(folder/(name+".json"))["sha"]==fingerprint(out),
                "本机辅助包有变化，未安装")
    else:
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            apk=build(Path(tmp)/"compiled",sources=HERE/("projector" if name=="recorder" else "gestures/driver"),filename=out.name)
            m.write(folder/(name+".json"),dict(sha=fingerprint(apk)))
            apk.replace(out)
    return out


def activate(folder,lane,label,guard):
    dev=Device("adb",lane,guard)
    def adb(*parts):
        return dev.run(*dev.prefix,*parts,timeout=18).decode(errors="replace").strip()
    require(adb("shell","getprop","ro.build.version.sdk")=="35" and
            adb("shell","getprop","ro.kernel.qemu")=="1","仅对已校准的 Android 35 专用模拟器开放")
    dev.focus()
    current=consent.top(adb,lane["pkg"])
    remote=installed_file(dev)
    require(".." not in Path(remote).parts and
            adb("shell","sha256sum",remote).split(maxsplit=1)[0]==lane["identity"]["sha"],
            "前台安装件与本单实装不符，不进行授权")
    require("TYPE_SCREEN_CAPTURE" not in adb("shell","dumpsys","media_projection"),
            "本机已有共享会话，未覆盖，先核实其归属和状态")
    require(lane["pkg"]!="cn.mobilelab.touch","双指助手不能作被测包")
    touch=helper(folder,"touch")
    finger=Device("adb",dict(lane,pkg="cn.mobilelab.touch"),guard)
    require(measure(finger,touch,True,lambda _:guard(),lambda *_:None)["match"],"双指助手不符，拒绝覆盖")
    apk=helper(folder)
    companion=Device("adb",dict(lane,pkg=consent.COMPANION),guard)
    result=measure(companion,apk,True,lambda _:guard(),lambda *args:None)
    require(result["match"],"已有同名异版助手，拒绝覆盖或启动")
    dev.focus()
    require(consent.top(adb,lane["pkg"])==current,"授权前已换任务，暂停")
    return dict(consent.grant(adb,lane["serial"],lane["pkg"],label,apk),pinch_sha=fingerprint(touch))


def enable(root,role,label,permit,prepare=False,dedicated=None,allow_rebind=False):
    where,lane,info=context(root,role,label,prepare,dedicated,allow_rebind)
    require(permit==info["request"],"未明确确认本单对应机位，未触机")
    folder=where.parent/".mobile-capture"
    require(folder.resolve()==folder,"授权目录被重定向")
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=folder/(where.name+".json")
    def guard():
        require(context(root,role,label,prepare,dedicated,allow_rebind)[2]==info,"委托、现场或控制权已变化，停止授权")
    fd=os.open(folder/".approval.lock",os.O_RDWR|os.O_NOFOLLOW|os.O_CREAT,0o600)
    with os.fdopen(fd,"r+") as lock, ExitStack() as stack:
        if lane.get("workflow_release") in ("3.3.0","3.3.1"):
            from review_ownership import reserve
            owner=ws.home(root) if role=="assistant" else root
            stack.enter_context(reserve(owner,"capture_setup"))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        guard()
        require(not path.is_symlink(),"不沿用重定向的授权文件")
        if dedicated is not None:
            from dedicated_setup import authorize
            data=authorize(folder,lane,guard,root,where,prepare,dedicated,info)
        elif info.get("device")=="hdc":
            import harmony_consent
            from review_harmony import HarmonyProjector
            data=harmony_consent.activate(folder,lane,guard,root,where,prepare)
            HarmonyProjector(data,Device("hdc",lane,guard),guard)
        else:
            data=activate(folder,lane,label,guard)
            Projector(data,lane["pkg"],lane["serial"],guard)
            if allow_rebind:
                from review_rebind import boot_id
                data["rebind"]=dict(label=label,subject=lane["identity"]["sha"],role=role,
                                    boot=boot_id(Device("adb",lane,guard)),until=lane["deadline"],control=info["control"])
        guard()
        m.write(path,dict(data,root=str(where),scope=scope(lane)))
    return dict(role=role,serial=lane["serial"],package=lane["pkg"],task=data["task"],
                mode=data["mode"],recording=False)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("plan","enable"))
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--role",choices=("lead","assistant"),required=True)
    parser.add_argument("--label",required=True)
    parser.add_argument("--prepare-target",action="store_true",help="鸿蒙专机另外确认首次准备，助手空机首装并启动，主评仅启动已绑定包")
    parser.add_argument("--allow-rebind",action="store_true",help="须明确授权同机同安装件换任务恢复及静音短片核实")
    parser.add_argument("--user-approved",help="仅在用户明确许可后填本次 plan 返回的 request，不能代替用户同意")
    parser.add_argument("--dedicated",type=Path,help="仅用显式授权的鸿蒙 6.1.1 新专机目录，包含系统画面")
    args=parser.parse_args()
    inputs=(args.root.absolute(),args.role,args.label)
    try:
        result=(describe(*inputs,args.prepare_target,args.dedicated,args.allow_rebind) if args.action=="plan" else
                enable(*inputs,args.user_approved,args.prepare_target,args.dedicated,args.allow_rebind))
    except (OSError,KeyError,IndexError,TypeError,ValueError,RuntimeError) as exc:
        raise SystemExit("未完成单应用授权，请核本机状态。"+(str(exc) if type(exc)==ValueError else type(exc).__name__))
    print(json.dumps(result,ensure_ascii=False))
