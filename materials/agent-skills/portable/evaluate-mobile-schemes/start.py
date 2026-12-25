"""Unpack the v3.3.1 evaluation workspace without touching a global installation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
SKILL = "evaluate-mobile-schemes"
SO = "e1b8e75fad983aa29640784ee4b457fe7ac1c916a15f72c8b899d5a7716da651"
WHEEL = "1c80f0da8d497d4e034f9873e966e8b2d8ef23ecc376c64c839c1493a813980e"
URL = ("https://files.pythonhosted.org/packages/a2/b5/55bdfe4d669558331499848dbc68269506abb9b4a771e3524a65f9845127/"
       "xdevice_devicetest-6.1.0.210-py3-none-any.whl")
ASSET = Path.home() / "Library/Caches" / SKILL / ("uitest-" + SO + ".so")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def payload():
    files = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    for key, expected in files.items():
        path = HERE / key
        require(path.is_relative_to(HERE) and path.resolve() == path and path.is_file()
                and digest(path) == expected, "文件缺失或内容变化，请重新取得完整目录 " + key)
    return files


def dependencies():
    sdk = Path(os.getenv("ANDROID_HOME") or Path.home() / "Library/Android/sdk")
    java = Path(os.getenv("LAB_JAVA") or "/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home")
    studio = Path("/Applications/DevEco-Studio.app/Contents")
    images = Path.home() / "Library/Huawei/Sdk/system-image"
    return dict(macos=sys.platform == "darwin", python=sys.version.split()[0],
                android35=all((sdk / part).is_file() for part in (
                    "platform-tools/adb", "emulator/emulator", "platforms/android-35/android.jar",
                    "build-tools/35.0.0/aapt2","build-tools/35.0.0/d8",
                    "build-tools/35.0.0/zipalign","build-tools/35.0.0/apksigner")),
                jdk=(java / "bin/javac").is_file() and (java / "bin/keytool").is_file(),
                hdc=(studio / "sdk/default/openharmony/toolchains/hdc").is_file(),
                harmony_emulator=(studio / "tools/emulator/Emulator").is_file(),
                harmony_images=[v for v in ("5.1.1","6.1.1") if
                    (images / ("HarmonyOS-"+v) / "phone_all_arm/sdk-pkg.json").is_file()],
                harmony611_agent=ASSET.is_file() and not ASSET.is_symlink() and digest(ASSET)==SO,
                host_check="正式派单前由主会话核 T3、模型路由、设备所有权及本次授权。")


def cache_agent(source):
    require(ASSET.parent.resolve()==ASSET.parent and not ASSET.is_symlink(),"缓存路径异常")
    if ASSET.exists():
        require(ASSET.is_file() and digest(ASSET)==SO,"已有其他版本，不覆盖")
        return
    with tempfile.TemporaryDirectory() as tmp:
        if source == "download":
            import urllib.request
            path = Path(tmp)/"agent.whl"
            with urllib.request.urlopen(URL, timeout=35) as response:
                path.write_bytes(response.read(3000000))
        else:
            path = Path(source)
        require(path.is_file() and path.stat().st_size < 3000000 and digest(path)==WHEEL,
                "xdevice-devicetest 6.1.0.210 wheel 摘要不符")
        with zipfile.ZipFile(path) as archive:
            raw = archive.read("devicetest/res/prototype/native/uitest_agent_v1.2.2.so")
        require(hashlib.sha256(raw).hexdigest()==SO, "投屏组件摘要不符")
        ASSET.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=ASSET.parent) as staging:
            cache=Path(staging)/"agent.so"
            cache.write_bytes(raw)
            os.link(cache, ASSET)


def initialize(dest, files):
    dest=Path(dest).expanduser().absolute()
    require(not dest.exists() and not dest.is_symlink(), "工作区已存在。续单请从该目录运行 scripts/mobile_skill_release.py sop，不覆盖原件")
    dest=dest.resolve()
    require(not dest.is_relative_to(HERE), "请将工作区放到技能目录外")
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.mkdir(mode=0o700)
    receipt={}
    for key, fingerprint in files.items():
        if key=="start.py":
            continue
        rel = Path(key).relative_to("kit") if key.startswith("kit/") else Path("skills")/SKILL/key
        path=dest/rel
        require(path.is_relative_to(dest) and not path.exists(),"目标冲突 "+key)
        path.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(HERE/key,path)
        require(digest(path)==fingerprint,"复制失败 "+key)
        receipt[rel.as_posix()]=fingerprint
    (dest/"release-files.json").write_text(json.dumps(receipt,sort_keys=True,indent=2)+"\n")
    result=subprocess.check_output([sys.executable,"-B","scripts/mobile_skill_release.py","sop"],cwd=dest)
    return json.loads(result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--init",metavar="NEW_DIR",help="创建独立工作区，拒绝覆盖已有目录")
    parser.add_argument("--prepare-hos",metavar="WHEEL_OR_download",help="校验本地 wheel 或按需下载并缓存鸿蒙投屏组件，不连接设备")
    args=parser.parse_args()
    require(sys.version_info>=(3,10),"请使用 Python 3.10 或更高版本")
    files=payload()
    if args.prepare_hos:
        cache_agent(args.prepare_hos)
    result={"version":"v3.3.1","checked_files":len(files),"environment":dependencies()}
    if args.init:
        result.update(initialize(args.init,files))
    else:
        result.update(next="python3 -B start.py --init /path/to/new-workspace")
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,KeyError,subprocess.CalledProcessError,zipfile.BadZipFile) as exc:
        raise SystemExit(str(exc))
