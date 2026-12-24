"""Managed setup for a single APK/HAP. Existing packages are read only, never replaced."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

import mobile_review as m
import review_flow_io as io
from review_verification import enabled

need=m.need


def package_name(path):
    if path.suffix.lower()==".hap":
        try:
            with zipfile.ZipFile(path) as bundle:
                name="module.json" if "module.json" in bundle.namelist() else "config.json"
                need(bundle.getinfo(name).file_size<=2_000_000,"清单过大")
                return json.loads(bundle.read(name))["app"]["bundleName"]
        except (KeyError,zipfile.BadZipFile) as exc:
            raise ValueError("没有可核验的单一 HAP 清单") from exc
    sdk=Path(os.getenv("ANDROID_HOME") or Path.home()/"Library/Android/sdk")
    tool=sdk/"build-tools/35.0.0/aapt2"
    try:
        result=subprocess.run([tool,"dump","packagename",path],timeout=15,capture_output=True)
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError("未能用已配 Android SDK 读取安装件包名") from exc
    need(not result.returncode,"目标 APK 包名无法核实")
    return result.stdout.decode().strip()


def exists(device):
    pkg=device.pkg
    if device.adb:
        lines=device.shell("pm","list","packages","-u",pkg).decode().splitlines()
        need(all(line.startswith("package:") for line in lines),"包管理器未返回可核对的清单")
        return "package:"+pkg in lines
    text=device.shell("bm","dump","-a").decode()
    need(re.search(r"(?m)^ID:\s*\d+:",text),"无法确认当前用户的 HAP 清单")
    return re.search(r"(?<![\w.])"+re.escape(pkg)+r"(?![\w.])",text) is not None


def installed_file(device):
    if device.adb:
        raw=device.shell("pm","path",device.pkg).decode().strip()
        need(re.fullmatch(r"package:/data/app/[a-zA-Z0-9=_.~/+-]+/base\.apk",raw),
             "仅支持可独立回读的单一 APK，保留拆分包或未知路径")
        return raw[8:]
    raw=device.shell("bm","dump","-n",device.pkg).decode()
    paths=set(re.findall(r'"bundlePath"\s*:\s*"([^"]+)"',raw))
    need(len(paths)==1 and re.fullmatch(r"/data/[a-zA-Z0-9_./+-]+\.hap",next(iter(paths))),
         "未能唯一定位可独立取回的 HAP 文件")
    return next(iter(paths))


def measure(device,artifact,allow_install,mark,log):
    """Compare the installed file, or verify one fresh HAP delivery and its OS identity."""
    suffix=".apk" if device.adb else ".hap"
    need(artifact.suffix.lower()==suffix and artifact.is_file() and artifact.stat().st_size,
         "请选择对应平台的单一安装件")
    need(re.fullmatch(r"[a-zA-Z][\w]*(?:\.[a-zA-Z][\w]*)*",device.pkg,re.ASCII),"包名格式不可核实")
    with tempfile.TemporaryDirectory() as tmp:
        source=Path(tmp)/("candidate"+suffix)
        shutil.copyfile(artifact,source)
        want=m.sha(source)
        need(want==m.sha(artifact) and package_name(source)==device.pkg,"安装件与本单包名不符，未发令")
        log("artifact",want)
        present=exists(device)
        log("already_present",present)
        if not present:
            need(allow_install,"目标未安装，未发出安装命令")
            if not device.adb:
                import review_hap
                if review_hap.LOCAL.fullmatch(device.prefix[-1]):
                    outcome=review_hap.install(device,source,want,mark,log)
                    need(m.sha(artifact)==want,"原安装件已变化，暂停绑定")
                    return outcome
            mark(want)
            args=["install","--no-incremental"] if device.adb else ["install"]
            result=device.run(*device.prefix,*args,str(source),timeout=120)
            log("installer",result.decode(errors="replace")[:4096])
        remote=installed_file(device)
        need(".." not in Path(remote).parts,"安装件路径异常")
        log("remote",remote)
        output=Path(tmp)/("installed"+suffix)
        action=["pull"] if device.adb else ["file","recv"]
        device.run(*device.prefix,*action,remote,str(output),timeout=120)
        need(output.is_file() and not output.is_symlink() and output.stat().st_size,"本机未能读回安装件")
        actual=m.sha(output)
        log("readback",actual)
        return dict(match=want==actual==m.sha(artifact),installed_sha=actual,eval_sha=want)


def prepare(root,state,args):
    from review_device import Device
    need(enabled(state) and not state.get("identity"),"只在未绑定的受管新单进行安装核实")
    io.active(root,state,allow_unbound=True)
    generation=io.load(root,state).data["control"]
    def guard():
        io.authorized(root,state,allow_unbound=True)
        current=io.load(root,state).data
        need(current["control"]==generation and not current["pending"],"已交机或有未决操作，停止准备")
    guard()
    need(io.ready(root,state,args.device)["ready"],"设备尚未就绪，未发出安装命令")
    guard()
    device=Device(args.device,state,guard)
    saved=io.load(root,state).data.get("hap_install")
    if not device.adb and saved:
        from review_hap import confirm
        try:
            need(len(saved)==2 and all(m.evidence(root,n,state)==h for n,h in saved.items()),
                 "上次受管送装的证明记录有变化")
            record,=[n for n in saved if n.endswith("/identity.json")]
            raw,=[n for n in saved if n.endswith("/readback.jsonl")]
            confirm(device,m.read(root/record,saved[record])["identity"],m.sha(args.artifact))
            guard()
            return dict(method="hdc-fresh",match=True,identity=record,raw=raw,
                        next="原首装记录仍匹配，bind --artifact 原安装件 --identity "+record+" --raw "+raw)
        except InterruptedError:
            raise
        except (OSError,KeyError,RuntimeError,ValueError) as exc:
            return dict(match=False,reason="未复用或覆盖上次安装。"+str(exc)[:180])
    directory=Path(tempfile.mkdtemp(prefix="package-",dir=root/"evidence"))
    raw=directory/"readback.jsonl"
    raw_name=str(raw.relative_to(root))
    observed={}
    def log(key,value):
        observed[key]=value
        with raw.open("a") as stream:
            stream.write(json.dumps({"at":m.now(),key:value},ensure_ascii=False)+"\n")
    def mark(sha):
        guard()
        with io.edit(root,state) as b:
            need(not b.data.get("package_pending"),"前次安装结果未明，先去掉 --install 进行独立回读")
            b.data["package_pending"]=dict(raw=raw_name,sha=sha,at=m.now())
        log("requested",state["pkg"])
    log("device",dict(serial=state["serial"],package=state["pkg"]))
    report=dict(raw=raw_name,match=False)
    try:
        outcome=measure(device,args.artifact.resolve(strict=True),args.install,mark,log)
        guard()
        identity=directory/"identity.json"
        m.write(identity,dict(serial=state["serial"],pkg=state["pkg"],identity=outcome))
        report.update(match=outcome["match"],identity=str(identity.relative_to(root)))
        if not report["match"]:
            report["reason"]="目标已安装且与交付包不同，未替换、未绑定"
        else:
            report["next"]="bind --artifact 原安装件 --identity "+report["identity"]+" --raw "+raw_name
    except (OSError,ValueError,RuntimeError) as exc:
        report["reason"]=str(exc)[:260]
        log("error",report["reason"])
    with io.edit(root,state) as b:
        if report.get("identity") or not args.install and observed.get("already_present") is False:
            b.data.pop("package_pending",None)
        if report["match"] and outcome.get("method")=="hdc-fresh":
            b.data["hap_install"]={name:m.sha(root/name) for name in (report["identity"],raw_name)}
            report["method"]="hdc-fresh"
        b.history("package_readback",record=raw_name,matched=report["match"])
    return report
