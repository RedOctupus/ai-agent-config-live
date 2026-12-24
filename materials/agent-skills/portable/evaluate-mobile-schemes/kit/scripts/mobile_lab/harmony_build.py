"""Build a single DevEco debug HAP locally, without editing the SDK or the evaluated app."""
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

SOURCES=Path(__file__).resolve().parent/"harmony"
COMPANION="cn.mobilelab.windowcapture"
SUBJECT="cn.lab.berth"


def project(root,name):
    base=SOURCES
    if name not in ("scope","berth","still","windowtrial","tempo","pathboard"):
        raise ValueError("仅支持窗口助手或校准应用")
    native=name=="scope"
    pkg=COMPANION if native else SUBJECT
    def put(rel,body):
     p=root/rel
     p.parent.mkdir(parents=True,exist_ok=True)
     p.write_text(body if isinstance(body,str) else json.dumps(body,ensure_ascii=False,indent=2))
    def main(rel,body):put("entry/src/main/"+rel,body)
    put("AppScope/app.json5",dict(app=dict(bundleName=pkg,vendor="MobileLab",versionCode=1000000,versionName="1.0.0",icon="$media:icon",label="$string:app_name")))
    put("AppScope/resources/base/element/string.json",dict(string=[dict(name="app_name",value="窗口核验" if native else "泊位牌")]))
    put("AppScope/resources/base/media/icon.svg",'<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96"><rect width="96" height="96" rx="18" fill="#12436B"/><path fill="#E8E1C4" d="M20 22H76V35H55V76H41V35H20Z"/></svg>')
    put("build-profile.json5",{"app":{"products":[{"name":"default","compatibleSdkVersion":"5.1.1(19)","targetSdkVersion":"6.1.1(24)","runtimeOS":"HarmonyOS"}],"buildModeSet":[{"name":"debug"},{"name":"release"}]},"modules":[{"name":"entry","srcPath":"./entry","targets":[{"name":"default","applyToProducts":["default"]}]}]})
    put("hvigor/hvigor-config.json5",dict(modelVersion="6.0.0",dependencies={}))
    for pre,kind in (("","appTasks"),("entry/","hapTasks")):
     put(pre+"hvigorfile.ts","import { "+kind+" } from '@ohos/hvigor-ohos-plugin';\nexport default { system: "+kind+", plugins: [] };\n")
     put(pre+"oh-package.json5",dict(modelVersion="6.0.0",name="entry" if pre else name,version="1.0.0",description="Isolated scope calibration",dependencies={}))
    opts=dict(externalNativeOptions=dict(path="./src/main/cpp/CMakeLists.txt",arguments="",cppFlags="",abiFilters=["arm64-v8a"])) if native else {}
    put("entry/build-profile.json5",dict(apiType="stageMode",buildOption=opts,targets=[dict(name="default")]))
    ability=dict(name="EntryAbility",srcEntry="./ets/entryability/EntryAbility.ets",icon="$media:icon",label="$string:app_name",startWindowIcon="$media:icon",startWindowBackground="$color:background",exported=True,skills=[dict(entities=["entity.system.home"],actions=["action.system.home"])])
    module=dict(name="entry",type="entry",mainElement="EntryAbility",deviceTypes=["phone"],deliveryWithInstall=True,installationFree=False,pages="$profile:main_pages",abilities=[ability])
    if native:module.update(requestPermissions=[dict(name="ohos.permission.INTERNET")])
    main("module.json5",dict(module=module))
    main("resources/base/element/color.json",dict(color=[dict(name="background",value="#FFFFFF")]))
    main("resources/base/profile/main_pages.json",dict(src=["pages/Index"]))
    main("ets/entryability/EntryAbility.ets",(base/"Handler.ets").read_text())
    main("ets/pages/Index.ets",(base/(name+".ets")).read_text())
    if native:
     for fn in ("CMakeLists.txt","scope.cpp"):main("cpp/"+fn,(base/fn).read_text())
     put("entry/oh_modules/libscope.so/oh-package.json5",dict(name="libscope.so",version="1.0.0",types="./index.d.ts"))
     put("entry/oh_modules/libscope.so/index.d.ts",(base/"scope.d.ts").read_text())


def build(root,name="scope"):
    dev=Path(os.environ.get("DEVECO_HOME","/Applications/DevEco-Studio.app/Contents"))
    env=dict(os.environ,DEVECO_SDK_HOME=str(dev/"sdk"),JAVA_HOME=str(dev/"jbr/Contents/Home"))
    env["PATH"]=":".join(str(dev/elem) for elem in ("tools/node/bin","tools/ohpm/bin","tools/hvigor/bin",
                        "jbr/Contents/Home"))+":"+env["PATH"]
    root.mkdir(parents=True,exist_ok=False)
    project(root,name)
    args=[dev/"tools/hvigor/bin/hvigorw","--mode","module","-p","module=entry@default",
          "-p","product=default","-p","buildMode=debug","assembleHap","--no-daemon","--offline"]
    with (root/"build.log").open("xb") as log:
        result=subprocess.run(args,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=150)
    hap=root/"entry/build/default/outputs/default/entry-default-unsigned.hap"
    if result.returncode or not hap.is_file():
        raise ValueError("DevEco 离线构建未通过，检查本机 SDK 和构建记录")
    with zipfile.ZipFile(hap) as bundle:
        app=json.loads(bundle.read("module.json"))["app"]
        if app["bundleName"]!=(COMPANION if name=="scope" else SUBJECT) or app["minAPIVersion"]%1000!=19:
            raise ValueError("辅助工程身份或 API 不匹配")
    return hap
