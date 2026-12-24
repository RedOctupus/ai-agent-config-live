"""Identity of a first HAP install on a dedicated HDC emulator.

The protected installed archive may not be readable. Observe the exact staged file,
the installer and the bundle manager separately. Never report an installed-file hash
for this method. An already installed bundle needs its original proof or direct bytes.
"""
import json
from pathlib import Path
import re
import secrets
import zipfile

import mobile_review as m

need=m.need
METHOD="hdc-fresh"
LOCAL=re.compile(r"127\.0\.0\.1:[1-9][0-9]{3,4}")


def manifest(path):
    try:
        with zipfile.ZipFile(path) as hap:
            need(hap.namelist().count("module.json")==1 and hap.getinfo("module.json").file_size<=2_000_000,
                 "仅支持单一可核对的 Stage 主模块")
            raw=json.loads(hap.read("module.json"))
        app,module=raw["app"],raw["module"]
        name,pkg=module["name"],app["bundleName"]
        need(module["type"]=="entry" and re.fullmatch(r"[A-Za-z0-9_]+",name) and
             type(app["versionCode"]) is int and bool(module["mainElement"]),"HAP 主模块或版本不明")
        return dict(name=pkg,versionCode=app["versionCode"],module=name,ability=module["mainElement"])
    except (KeyError,TypeError,zipfile.BadZipFile) as exc:
        raise ValueError("无法核实 HAP 主模块清单") from exc


def stamp(device):
    pkg=device.pkg
    need(not device.adb and re.fullmatch(r"[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)*",pkg,re.ASCII),
         "仅允许已确认包名的鸿蒙设备")
    text=device.shell("bm","dump","-n",pkg).decode()
    reason="本机 HAP 名称、主模块或安装时间不唯一"
    heading,sep,body=text.partition("{")
    need(sep and heading.strip()==pkg+":",reason)
    try:
        d=json.loads(sep+body)
        need(d["name"]==pkg and d["appIndex"]==0 and len(d["hapModuleInfos"])==1,reason)
        info=d["hapModuleInfos"][0]
        module=info["moduleName"]
        need(d["hapModuleNames"]==[module] and info["bundleName"]==pkg and info["moduleType"]==1 and
             info["hapPath"]==f"/data/app/el1/bundle/public/{pkg}/{module}.hap" and
             all(type(d[k]) is int and d[k]>0 for k in ("versionCode","uid","installTime")) and
             d["firstInstallTime"]==d["installTime"]==d["updateTime"],reason)
        return dict(name=pkg,versionCode=d["versionCode"],uid=d["uid"],installed=d["installTime"],
                    module=module,ability=info["mainElementName"])
    except (KeyError,TypeError,IndexError) as exc:
        raise ValueError(reason) from exc


def valid(data,serial,pkg,digest):
    """All three reads must describe the one file named in the acknowledged install."""
    try:
        return (bool(LOCAL.fullmatch(serial)) and data["method"]==METHOD and data["serial"]==serial and
                data["match"] is True and data["installed_sha"] is None and data["stamp"]["name"]==pkg and
                data["start"]<=data["stamp"]["installed"]<=data["end"] and
                data["eval_sha"]==data["staged_sha"]==data["readback"]==data["after_sha"]==digest and
                data["result"]=="install bundle successfully." and data["absent"] is True and
                bool(re.fullmatch("/data/local/tmp/mobile-[0-9a-f]{32}\\.hap",data["source"])))
    except (KeyError,TypeError):
        return False


def confirm(device,data,digest):
    need(valid(data,device.prefix[-1],device.pkg,digest) and stamp(device)==data["stamp"],
         "安装证明、机位或当前 HAP 状态不符，未沿用授权")


def verify_bind(root,state,args,data,digest):
    from review_flow_io import load
    from review_verification import enabled
    if not (enabled(state) and args.artifact.suffix.lower()==".hap" and
            valid(data,state["serial"],state["pkg"],digest)):
        return False
    receipt=load(root,state).data.get("hap_install")
    return receipt=={p:m.sha(root/p) for p in (args.identity,args.raw)} and all(
            data["stamp"].get(k)==v for k,v in manifest(args.artifact).items())


def install(device,source,want,mark,log):
    expected=manifest(source)
    need(device.pkg==expected["name"] and LOCAL.fullmatch(device.prefix[-1]),"目标 HAP 或机位不匹配")
    remote="/data/local/tmp/mobile-"+secrets.token_hex(16)+".hap"
    mirror=source.with_name("staged.hap")
    def sha():
        result=device.shell("sha256sum",remote,timeout=90).decode().strip().split()
        need(result==[want,remote],"送装件摘要或路径变化，无法确认安装")
        return result[0]
    def clock():
        raw=device.shell("date","+%s%3N").decode().strip()
        need(re.fullmatch("[0-9]{13}",raw),"设备安装时钟不可核实")
        return int(raw)

    log("source",remote)
    try:
        device.run(*device.prefix,"file","send",str(source),remote,timeout=120)
        first=sha()
        log("staged_sha",first)
        device.run(*device.prefix,"file","recv",remote,str(mirror),timeout=120)
        need(mirror.is_file() and not mirror.is_symlink() and m.sha(mirror)==want==m.sha(source),
             "独立回读的送装件和原件不符，未发令")
        log("readback",want)
        inventory=device.shell("bm","dump","-a").decode()
        need(re.findall(r"(?m)^ID:[ \t]*([0-9]+):",inventory)==["100"] and
             re.search(r"(?m)^\s*[A-Za-z0-9_]+\.[\w.]+\s*$",inventory) and
             not re.search(r"(?<![\w.])"+re.escape(device.pkg)+r"(?![\w.])",inventory),
             "无法确认当前用户下已无同包，拒绝覆盖")
        log("absent",True)
        mark(want)
        start=clock()
        log("start",start)
        response=device.shell("bm","install","-p",remote,timeout=120).decode().strip()
        end=clock()
        log("installer",dict(result=response[:512],path=remote,end=end))
        need(response=="install bundle successfully.","安装未确认，不可重复发令")
        last=sha()
        log("after_sha",last)
        actual=stamp(device)
        log("stamp",actual)
        data=dict(method=METHOD,serial=device.prefix[-1],match=True,installed_sha=None,eval_sha=want,
                  source=remote,absent=True,staged_sha=first,readback=want,after_sha=last,start=start,
                  result=response,end=end,stamp=actual)
        need(valid(data,device.prefix[-1],device.pkg,want) and
             all(actual[k]==v for k,v in expected.items()),"安装件主模块、版本或首装时间不符")
        return data
    finally:
        device.guard()
        try:
            device.shell("rm","-f",remote)
        except InterruptedError:
            raise
        except (OSError,RuntimeError):
            log("cleanup_pending",remote)
