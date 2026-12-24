"""Disposable DevEco API 19 phones. No default target, saved user image or external server."""
import argparse
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time

from assignment import m
from harmony_lab import verify_agent,verify_port
from lab import require
import review_harmony
from review_device import Device

STUDIO=Path("/Applications/DevEco-Studio.app/Contents")
EMULATOR=str(STUDIO/"tools/emulator/Emulator")
HDC=str(STUDIO/"sdk/default/openharmony/toolchains/hdc")
IMAGES=Path.home()/"Library/Huawei/Sdk"
MODEL="HarmonyOS 5.1.1(19)"


def new(kind, *, mac_trial=False, dedicated=False):
    require(kind in ("calibration","lead","assistant"),"机位用途不符")
    require(not mac_trial or kind=="calibration","Mac 窗口实验仅用校准机")
    require(not (dedicated and mac_trial),"两个专机选项不能混用")
    os_name,model,version=("6.1.1","HarmonyOS 6.1.1(24)","6.1.0.126") if mac_trial or dedicated else ("5.1.1",MODEL,"5.1.0.235")
    image=IMAGES/f"system-image/HarmonyOS-{os_name}/phone_all_arm/sdk-pkg.json"
    require(m.read(image)["data"]["version"]==version,"仅使用已验证的指定镜像")
    base=Path(tempfile.mkdtemp(prefix="mobile-hos-"+kind+"-",dir="/private/tmp"))
    instances=base/"instances"
    instances.mkdir()
    name="Mv32"+secrets.token_hex(5)
    args=[EMULATOR,"-create",name,"-deviceType","phone","-osVersion",model,
          "-instancePath",instances,"-imageRoot",IMAGES,"-hotBoot","false"]
    with (base/"create.log").open("xb") as log:
        subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,timeout=65,check=True)
    require((instances/(name+".ini")).is_file(),"创建独立实例失败")
    info=dict(name=name,kind=kind,directory=str(instances),emulator=EMULATOR,image=str(IMAGES))
    if dedicated:info["dedicated"]=True
    if mac_trial:
        info["mac_trial"]=True
    m.write(base/"created.json",info)
    return base


def owned(base):
    require(base.resolve()==base and base.parent==Path("/private/tmp") and
            base.name.startswith("mobile-hos-") and not (base/"STOP").exists(),"仅使用未移交的实验室实例")
    info=m.read(base/"created.json")
    require(info["directory"]==str(base/"instances") and info["emulator"]==EMULATOR and
            info["image"]==str(IMAGES) and base.name.startswith("mobile-hos-"+info["kind"]+"-"),
            "实验机登记有变化")
    return info


def fresh_port():
    for _ in range(25):
        port=12500+secrets.randbelow(4056)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1",port))
                return str(port)
            except OSError:
                continue
    raise ValueError("没有可用的实验端口")


def machine(base):
    info=owned(base)
    current=m.read(base/"calibration.json")
    require(all(current[k]==v for k,v in info.items()),"实例与创建记录不符")
    verify_port(current)
    return current


def stop(base,process=None):
    info=owned(base)
    data=m.read(base/"calibration.json")
    require(all(data[k]==v for k,v in info.items()),"实例登记有变化，未停止")
    verify_agent(data)
    subprocess.run([EMULATOR,"-stop",data["name"],"-instancePath",data["directory"],
                    "-imageRoot",data["image"]],capture_output=True,timeout=25,check=True)
    for _ in range(100):
        if process is not None:
            process.poll()
        try:
            verify_agent(data)
        except subprocess.CalledProcessError:
            m.write(base/"stopped.json",data)
            return
        time.sleep(.15)
    raise ValueError("未确认专用模拟器已经停止")


def boot(base):
    info=owned(base)
    host_window=info.get("mac_trial",False)
    require(not host_window or info["kind"]=="calibration","实验机类型不符")
    host_window=host_window or info.get("dedicated",False)
    require(not (base/"calibration.json").exists() and not (base/"dispatch.json").exists(),
            "只为全新测试机启动一次")
    for run in range(2):
        port=fresh_port()
        cmd=[EMULATOR,"-start",info["name"],"-instancePath",info["directory"],
             "-imageRoot",info["image"],"-hdcPort",port,"-bootmode","coldboot"]
        with (base/("boot"+str(run)+".log")).open("xb") as log:
            proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
        live=dict(info,serial="127.0.0.1:"+port,process=proc.pid)
        m.write(base/"calibration.json",live)
        for _ in range(70):
            time.sleep(.4)
            require(proc.poll() is None,"模拟器启动失败")
            try:
                verify_port(live)
            except subprocess.CalledProcessError:
                continue
            break
        verify_port(live)
        dev=Device("hdc",dict(pkg=review_harmony.COMPANION,serial=live["serial"]),lambda:verify_agent(live))
        for _ in range(45):
            verify_port(live)
            subprocess.run([HDC,"tconn",live["serial"]],timeout=12,capture_output=True)
            try:
                if dev.shell("param get const.ohos.apiversion").strip()==(b"24" if host_window else b"19"):
                    break
            except RuntimeError:
                pass
            time.sleep(1)
        limit=time.monotonic()+98
        while time.monotonic()<limit:
            try:
                if dev.shell("param get bootevent.boot.completed").strip()==b"true" and b"ID: 100:" in dev.shell("bm dump -a"):
                    wm=dev.shell('hidumper -s WindowManagerService -a "-a"').decode()
                    if "SCBDesktop" in wm or "SCBScreenLock" in wm:
                        break
            except RuntimeError:
                pass
            time.sleep(1.2)
        else:
            stop(base,proc)
            proc.wait(timeout=8)
            if run==0:
                continue
            raise ValueError("两次冷启动均未就绪")
        if host_window:
            require(dev.shell("param get const.product.model").strip()==b"emulator" and
                    dev.shell("param get const.ohos.apiversion").strip()==b"24" and
                    dev.shell("param get const.product.software.version").startswith(b"emulator 6.1.0.126"),
                    "非预期的 6.1.1 实验机")
        else:
            review_harmony.calibration(dev)
        require("No Error" in dev.shell("uitest uiInput swipe 550 1820 550 450 1220",timeout=20 if host_window else 5).decode(),
                "初始锁屏未确认")
        time.sleep(1)
        wm=dev.shell('hidumper -s WindowManagerService -a "-a"').decode()
        require("SCBDesktop" in wm,"新机桌面尚未就绪")
        inventory=dev.shell("bm dump -a").decode()
        require(all(pkg not in inventory for pkg in ("cn.lab.berth",review_harmony.COMPANION)),
                "出现已有实验包，不覆盖")
        m.write(base/"ready.json",dict(live,renderer=dev.shell("pidof render_service").decode().strip()))
        return live


def retire(base):
    """Release exactly one disposable calibration instance and its host-side tunnel."""
    from harmony_consent import detach
    from review_lane import source
    root=base/"sample"
    def given_back():
        require(not any((base/f).exists() for f in ("STOP","dispatch.json","stopped.json"))
                and not m.user_controls(root) and not m.manual_stop_pending(root),
                "校准机位已移交、已停止或正在接管")
    given_back()
    phone=machine(base)
    require(phone["kind"]=="calibration","拒绝停止委托机位")
    def guard():
        given_back()
        verify_agent(phone)
    path=base/".mobile-capture"/"sample.json"
    if path.exists():
        state=m.snapshot(root)[0]
        grant=source(root,state)
        require(grant["emulator"]==phone["process"] and grant["serial"]==phone["serial"] and
                grant["mode"]==review_harmony.MODE and type(grant["port"]) is int and
                1024<grant["port"]<65536,"未能核对原校准转发")
        detach(Device("hdc",state,guard),grant["port"])
    guard()
    stop(base)
    path.unlink(missing_ok=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("kind",choices=("calibration","lead","assistant","retire"))
    parser.add_argument("folder",nargs="?",type=Path)
    parser.add_argument("--dedicated",action="store_true",help="新建 6.1.1 专机，录制另需本单授权")
    args=parser.parse_args()
    if args.kind=="retire":
        require(args.folder is not None,"请给出本次校准目录")
        retire(args.folder)
        print("仅已退出对应的校准实例")
        raise SystemExit(0)
    require(args.folder is None,"新建时不接受已有目录")
    folder=new(args.kind,dedicated=args.dedicated)
    print(folder,flush=True)
    print(boot(folder)["serial"],flush=True)
