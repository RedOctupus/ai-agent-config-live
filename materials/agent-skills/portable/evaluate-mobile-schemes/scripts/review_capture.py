"""Bounded capture on the run's device. No scoring, auto-attachment or screenshot movies."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

from mobile_review import capture_end, manual_stop_pending, snapshot, user_controls, write
from review_visual import required

LOCAL = re.compile(r"127\.0\.0\.1:([1-9][0-9]{0,4})")
EMULATOR = "/Applications/DevEco-Studio.app/Contents/tools/emulator/Emulator"


def hints(specs, pending):
    selected = []
    for rid in pending:
        spec = specs[rid]
        text = " ".join(str(spec.get(k, "")) for k in ("evidence", "rubric", "action", "anchors"))
        if required(spec) or re.search(r"拖动|拖拽|滑动|长按|连点|切屏|横竖屏|动效|动画|行车|进度变化|screen\s*record", text, re.I):
            selected.append(rid)
    if selected:
        return dict(items=selected, hint="动作前 review_mobile record hdc 或 adb。无视频时关键状态用 shot hdc --tree 或 shot adb --tree，核对画面、逐项挂载。")


def emulator_pid(serial, processes=None):
    match = LOCAL.fullmatch(serial)
    if sys.platform != "darwin" or not match or int(match[1]) > 65535:
        raise ValueError("单窗口录屏只适用于本机 DevEco 模拟器，须核实 hdc 端口")
    if processes is None:
        processes = subprocess.check_output(["/bin/ps","-axww","-o","pid=,command="],
                                            timeout=4, text=True, errors="replace")
    matches = []
    for line in processes.splitlines():
        args = line.split()
        if len(args) < 6 or args[1] != EMULATOR or not args[0].isdecimal():
            continue
        if "-start" not in args or args.count("-hdcPort") != 1:
            continue
        i = args.index("-hdcPort")
        if i+1 < len(args) and args[i+1] == match[1]:
            matches.append(int(args[0]))
    if len(matches) != 1:
        raise ValueError("无法唯一匹配本单 -hdcPort 和 DevEco 进程，未采集。请核对机位")
    return matches[0]


def window_tool():
    src = Path(__file__).with_name("review_window.swift")
    cache = Path.home()/"Library/Caches/evaluate-mobile-schemes"
    cache.mkdir(mode=0o700,parents=True,exist_ok=True)
    if cache.is_symlink() or cache.stat().st_uid != os.getuid() or cache.stat().st_mode & 0o022:
        raise ValueError("单窗口录屏缓存目录不安全")
    binary = cache/("window-"+hashlib.sha256(src.read_bytes()).hexdigest()[:20])
    if not binary.exists():
        with tempfile.TemporaryDirectory(dir=cache) as work:
            result = subprocess.run(["/usr/bin/xcrun","swiftc","-parse-as-library",src,"-o",Path(work)/"window"],
                                    capture_output=True,timeout=90)
            if result.returncode:
                raise RuntimeError("Swift 编译失败 " + result.stderr.decode(errors="replace")[:250])
            os.replace(Path(work)/"window", binary)
    if binary.is_symlink() or not binary.is_file():
        raise ValueError("单窗口录屏工具异常")
    return binary


def capture(root, state, device, seconds=25, *, photo=False, tree=False, label="", window_id=None,
            ids=(), mark=None):
    if user_controls(root):
        return {"skipped": "用户接管中，不启动采集"}
    if manual_stop_pending(root):
        return {"skipped": "人工硬门槛停手，不启动采集"}
    if state.get("closed") or state.get("halt") or capture_end(state) - time.time() < 2 or seconds < 1:
        return {"skipped": "已停评、到期或可采集时间不足"}
    from review_verification import enabled
    if enabled(state):
        from review_lane import standalone
        return standalone(root,state,device,ids,photo=photo,tree=tree,label=label,mark=mark)
    if not photo and device=="hdc" and sys.platform=="darwin" and LOCAL.fullmatch(state["serial"]):
        device = "window"
    if window_id is not None and (window_id < 1 or device != "window"):
        raise ValueError("--window-id 只接受本机模拟器所属窗口的正整数编号")
    folder = Path(tempfile.mkdtemp(prefix="shot-" if photo else "clip-", dir=root/"evidence"))
    if state.get("flow"):
        from review_flow_io import active,load
        active(root,state)
        write(folder/"control.json",dict(control=load(root,state).data["control"]))
    log = folder/"capture.json"
    write(log, {"status":"准备中"})
    if photo:
        worker(folder,device,seconds,state["start"],photo=True,tree=tree,label=label,ids=ids,mark=mark)
    else:
        with (folder/"worker.log").open("wb") as out:
            job = subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),str(folder),device,
                                    str(min(seconds,180)),str(state["start"]),str(window_id or 0),
                                    json.dumps([list(ids),mark])],
                                   start_new_session=True,stdin=subprocess.DEVNULL,stdout=out,stderr=out)
        # Never tell the operator to act until ScreenCaptureKit acknowledges actual recording.
        until = time.monotonic() + (115 if device=="window" else 6)
        while job.poll() is None and time.monotonic() < until:
            if json.loads(log.read_text())["status"] != "准备中":
                break
            time.sleep(.08)
    result = json.loads(log.read_text())
    result["capture"] = str(log)
    result["capture_relative"] = str(log.relative_to(root))
    if result["status"]=="准备中":
        result["reason"]="未收到启动回执，请检查 capture.json 和 worker.log，暂勿开始操作"
    if "reason" in result:
        if not photo and not result.get("stopped"):
            result["hint"]="可采集时用 review_mobile shot " + ("adb" if device=="adb" else "hdc") + " --tree 留关键状态。禁止采集时停止。"
    else:
        result["hint"]=("核图后把 evidence 合并到本项。截图和树是相邻时刻。" if photo else
                        "操作后核对 capture.json 最终状态、视频内容和动作秒段，按题挂载。")
    return result


def window_record(folder, state, seconds, window_id, check, publish):
    pid = emulator_pid(state["serial"])
    binary = window_tool()
    check()
    if pid != emulator_pid(state["serial"]):
        raise InterruptedError("模拟器进程已变更")
    n = min(seconds, int(capture_end(state) - time.time() - 3))
    if n < 1:
        raise InterruptedError("剩余时间不足")
    dest = folder/"window.mp4"
    events, errors = folder/"events.jsonl", folder/"window.log"
    args = [binary,str(pid),str(window_id),str(n),dest]
    started = False
    limit = time.monotonic()+n+17
    with events.open("wb") as out, errors.open("wb") as err, subprocess.Popen(args,stdout=out,stderr=err) as job:
        try:
            while job.poll() is None:
                check()
                if time.monotonic()>limit:
                    raise RuntimeError("单窗口录制超时")
                if not started and events.stat().st_size:
                    lines = events.read_text()
                    if "\n" in lines:
                        info = json.loads(lines.splitlines()[0])
                        if info.get("pid") != pid or not info.get("ready") or (window_id and info.get("window_id")!=window_id):
                            raise RuntimeError("单窗口回执不匹配")
                        started = True
                        publish("录制中",mode="ScreenCaptureKit 单窗口",seconds=n,**info)
                time.sleep(.1)
        finally:
            if job.poll() is None:
                job.kill()
    check()
    if job.returncode:
        raise RuntimeError(errors.read_text(errors="replace").strip()[:300] or "单窗口录制失败")
    rows = events.read_text().splitlines()
    if len(rows) != 2 or not started:
        raise RuntimeError("单窗口录制缺少回执")
    info = json.loads(rows[-1])
    if not info.get("decoded_width") or info.get("audio") is not False or not info.get("duration",0)>0:
        raise RuntimeError("单窗口视频轨校验失败")
    mp4(dest)
    publish("待回看",video=str(dest.relative_to(folder.parent.parent)),ended=time.time(),**info)


def mp4(dest):
    with dest.open("rb") as f:
        if b"ftyp" not in f.read(64):
            raise RuntimeError("未取得 MP4 容器")


def worker(folder, device, seconds, start, *, photo=False, tree=False, label="", window_id=0,
           ids=(), mark=None):
    root = folder.parent.parent
    log = folder/"capture.json"
    data = {}
    adb = device == "adb"
    fallback = (Path.home()/"Library/Android/sdk/platform-tools/adb" if adb else
                Path("/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc"))
    binary = os.getenv(device.upper()) or shutil.which(device) or str(fallback)

    def publish(status, **fields):
        data.update(fields, status=status)
        write(log, data)

    def check():
        if user_controls(root):
            raise InterruptedError("用户接管，停止采集")
        if manual_stop_pending(root):
            raise InterruptedError("人工硬门槛停手，停止采集")
        state, _ = snapshot(root)
        if state.get("flow"):
            from review_flow_io import load
            expected=json.loads((folder/"control.json").read_text())["control"]
            if state.get("gate_pending") or load(root,state).data["control"]!=expected:
                raise InterruptedError("机位已交接或门槛待核，停止采集")
        if (state["start"] != start or state.get("closed") or state.get("halt")
                or time.time() >= capture_end(state)):
            raise InterruptedError("本段取证已停止")
        return state

    def run(*cmd, timeout=4,recording=None):
        check()
        limit = min(timeout, deadline - time.time())
        if limit <= 0:
            raise InterruptedError("本段取证已停止")
        stop = time.monotonic() + limit
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            try:
                if recording is not None:
                    data.update(started=time.time(),seconds=recording)
                while True:
                    try:
                        out, err = p.communicate(timeout=min(limit, .25))
                        break
                    except subprocess.TimeoutExpired:
                        check()
                        limit = stop - time.monotonic()
                        if limit <= 0:
                            raise RuntimeError("命令超时 " + str(cmd[0])) from None
                        if recording is not None:
                            # A live transport is not a verdict on what the eventual clip shows.
                            publish("已发起设备录屏")
                            recording=None
            finally:
                if p.poll() is None:
                    p.kill()
        check()
        output = (err + out[:500]).decode(errors="replace").strip()
        if re.search(r"permission denied|not authorized|unauthorized|forbidden|禁止录屏|not allowed to record", output, re.I):
            raise PermissionError(output[:300])
        if p.returncode:
            raise RuntimeError(output[:300] or f"exit {p.returncode}")
        return out

    def shell(*args, **kwargs):
        # hdc accepts a single command string. All fragments are generated here.
        return run(*dev, "shell", *(args if adb else [" ".join(args)]), **kwargs)

    def pull(remote, target):
        try:
            run(*dev, *(["pull"] if adb else ["file","recv"]), remote, target)
            if not target.is_file() or not target.stat().st_size:
                raise RuntimeError("设备未返回文件")
        finally:
            # Unique path owned by this capture only.
            try:
                shell("rm", "-f", remote, timeout=1)
            except (OSError, RuntimeError):
                pass

    try:
        state = check()
        deadline = capture_end(state)
        dev = [binary, "-s" if adb else "-t", state["serial"]]
        data.update(serial=state["serial"], pkg=state["pkg"], device=device)
        from review_objections import scope
        data.update(scope=scope(state),ids=list(ids))
        if mark:
            data.update(mark=mark,marked_at=time.time())
        if device == "window":
            if photo:
                raise ValueError("截图仅允许 adb 或 hdc 设备")
            window_record(folder,state,seconds,window_id,check,publish)
            return
        remote = ("/sdcard/" if adb else "/data/local/tmp/") + folder.name
        if photo:
            target = folder/("screen.png" if adb else "screen.jpeg")
            data["started"] = time.time()
            if adb:
                target.write_bytes(run(*dev,"exec-out","screencap","-p",timeout=10))
            else:
                tmp = remote+".jpeg"
                shell("snapshot_display","-f",tmp,timeout=10)
                pull(tmp,target)
            check()
            with target.open("rb") as f:
                if not f.read(8).startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
                    raise RuntimeError("未取得有效截图")
            name = str(target.relative_to(root))
            label = label.strip() or "核实截图后填写可见状态"
            data.update(image=name,evidence={name:label},image_at=time.time())
            if tree:
                ext = ".xml" if adb else ".json"
                layout = folder/("layout"+ext)
                try:
                    data["tree_started"] = time.time()
                    if adb:
                        shell("uiautomator","dump",remote+ext,timeout=12)
                    else:
                        shell("uitest","dumpLayout","-p",remote+ext,timeout=12)
                    pull(remote+ext,layout)
                    if adb:
                        ET.parse(layout)
                    elif not isinstance(json.loads(layout.read_bytes()), (dict,list)):
                        raise ValueError("布局树格式异常")
                    data["tree"] = str(layout.relative_to(root))
                    data["evidence"][data["tree"]] = "相邻 UI 树 · " + label
                except (InterruptedError, PermissionError):
                    raise
                except (OSError,ValueError,RuntimeError,ET.ParseError) as exc:
                    data["tree_error"] = str(exc)[:300]
            check()
            publish("待核图",mode="设备截图",finished=time.time())
            return
        dest = folder/"native.mp4"
        if not adb:
            help_text = shell("screenrecord", "--help", timeout=3)
            if b"--time-limit" not in help_text:
                raise RuntimeError("未发现支持限时的 screenrecord " + help_text.decode(errors="replace")[:160])
        check()
        n = min(seconds, int(deadline-time.time()-1))
        if n < 1:
            raise InterruptedError("剩余时间不足")
        shell("screenrecord","--time-limit",str(n),remote+".mp4",timeout=n+3,recording=n)
        data["ended"]=time.time()
        check()
        pull(remote+".mp4",dest)
        check()
        mp4(dest)
        publish("待回看",video=str(dest.relative_to(root)),mode="原生录屏")
    except (ValueError,KeyError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        stopped = isinstance(exc,(InterruptedError, PermissionError))
        if stopped:
            for key in ("evidence","image","tree","video"):
                data.pop(key,None)
        publish("已停止" if stopped else "采集失败",reason=str(exc)[:400],stopped=stopped,ready=False)
    finally:
        if data.get("status")=="待回看":
            from review_frames import background
            background(root,state,data)


if __name__ == "__main__":
    ids,mark=json.loads(sys.argv[6]) if len(sys.argv)>6 else ([],None)
    worker(Path(sys.argv[1]),sys.argv[2],int(sys.argv[3]),float(sys.argv[4]),window_id=int(sys.argv[5]),
           ids=ids,mark=mark)
