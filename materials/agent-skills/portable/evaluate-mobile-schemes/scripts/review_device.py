"""Bounded transport for explicit, calibrated actions. No shell supplied by the caller."""
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time

from mobile_review import need


def motion_receipt(action,start,end,argument,transport):
    """Only measured input metadata. No labels, rationale, or judgement from the script."""
    if action not in ("swipe","drag","pinch","path") or end is None:
        return None
    data=dict(action=action,at=list(start),to=list(end))
    if action in ("pinch","path"):
        ms,extra=argument
        data["second" if action=="pinch" else "via"]=[list(x) for x in extra]
        data["requested_ms"]=ms
        if isinstance(transport,dict):
            for key in ("fingers","moves","speed","samples","host_ms"):
                if type(transport.get(key)) is int:data[key]=transport[key]
    elif action=="swipe":
        data["requested_ms"]=argument
    elif isinstance(transport,dict):
        if transport.get("backend")=="uinput":
            data["backend"]="uinput"
        for key in ("hold_ms","host_hold_ms","travel_ms","moves"):
            if type(transport.get(key)) is int:
                data[key]=transport[key]
    return data


class Device:
    def __init__(self,device,state,guard):
        need(device in ("adb","hdc"),"需要 adb 或 hdc")
        self.adb=device=="adb"
        self.guard=guard
        self.pkg=state["pkg"]
        fallback=(Path.home()/"Library/Android/sdk/platform-tools/adb" if self.adb else
                  Path("/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc"))
        tool=os.getenv(device.upper()) or shutil.which(device) or str(fallback)
        self.prefix=(tool,"-s" if self.adb else "-t",state["serial"])

    def run(self,*cmd,timeout=5):
        self.guard()
        allowed={"shell","exec-out","pull","install","forward","get-state"} if self.adb else {"shell","file","install","fport"}
        need(len(cmd)>3 and cmd[:3]==self.prefix and cmd[3] in allowed,
             "设备通道、机位或操作不属于当前受管委托，未发令")
        until=time.monotonic()+timeout
        with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as job:
            try:
                while True:
                    self.guard()
                    left=until-time.monotonic()
                    if left<=0:
                        raise RuntimeError("设备命令超时，执行效果待核")
                    try:
                        out,err=job.communicate(timeout=min(left,.10))
                        break
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if job.poll() is None:
                    job.kill()
        self.guard()
        # Never copy user input or the entire foreground dump into diagnostics.
        if job.returncode or re.search(rb"(?im)^(?:error:|failure\b|permission denied|unauthorized|exception occurred|invalid argument)",
                                      err+b"\n"+out[:512]):
            raise RuntimeError(f"设备请求异常（退出 {job.returncode}），请独立核对原件")
        return out

    def shell(self,*parts,timeout=5):
        # Parts here are constants, bounded numbers, generated paths or allow-listed text.
        args=[str(x) for x in parts]
        return self.run(*self.prefix,"shell",*(args if self.adb else [" ".join(args)]),timeout=timeout)

    def focus(self):
        if self.adb:
            dump=self.shell("dumpsys","window").decode(errors="replace")
            focus=re.findall(r"(?m)^\s*mCurrentFocus=([^\r\n]+)",dump)
            # A single-task projection creates a second display with no focus.
            focus=[name for name in focus if name.strip()!="null"]
            need(len(focus)==1 and re.search(r"(?:^|\s)"+re.escape(self.pkg)+r"/",focus[0]),
                 "无法确认当前前台属于本包")
        # Harmony's foreground window is verified in the immediately preceding dump.

    def inspect(self,path):
        token="seg-"+secrets.token_hex(12)
        remote=("/sdcard/"+token+".xml" if self.adb else "/data/local/tmp/"+token+".json")
        if self.adb:
            self.shell("uiautomator","dump",remote,timeout=12)
        else:
            self.shell("uitest","dumpLayout","-p",remote,timeout=12)
        try:
            self.run(*self.prefix,*(["pull"] if self.adb else ["file","recv"]),remote,str(path),timeout=6)
            need(path.is_file() and not path.is_symlink() and path.stat().st_size,"未取回本步界面树")
        finally:
            # Only this call's private dump. On takeover, do not issue even an rm.
            self.guard()
            try:
                self.shell("rm","-f",remote,timeout=2)
            except InterruptedError:
                raise
            except (RuntimeError,OSError):
                # A cleanup failure must not cause a real input to be retried.
                pass

    def held_drag(self,at,endpoint,argument):
        """One Android pointer stream. Host timing does not establish the app's reaction."""
        travel,hold=argument if isinstance(argument,tuple) else (argument,650)
        need(self.adb and type(travel) is int and 50<=travel<=3000 and
             type(hold) is int and 500<=hold<=2500 and at!=endpoint and
             all(len(p)==2 and all(type(x) is int and x>=0 for x in p) for p in (at,endpoint)),
             "长按拖动的时长或起落点无效")

        def wait_until(deadline):
            while True:
                self.guard()
                left=deadline-time.monotonic()
                if left<=0:
                    return
                time.sleep(min(.05,left))

        def motion(kind,point):
            self.focus()
            self.guard()
            self.shell("input","touchscreen","motionevent",kind,*point)

        # Android's general drag helper selects its own long-press delay. Keep DOWN
        # stationary for the requested minimum before sending any movement.
        motion("DOWN",at)
        pressed=time.monotonic()
        wait_until(pressed+hold/1000)
        started=time.monotonic()
        steps=max(2,min(14,travel//55))
        for i in range(1,steps+1):
            wait_until(started+travel*i/(1000*steps))
            point=tuple(round(x+(y-x)*i/steps) for x,y in zip(at,endpoint))
            motion("MOVE",point)
        motion("UP",endpoint)
        return dict(hold_ms=hold,host_hold_ms=round((started-pressed)*1000),travel_ms=travel,moves=steps)

    def send(self,op,at,endpoint=None,argument=None):
        if op=="tap":
            self.shell(*(["input","tap"] if self.adb else ["uinput","-T","-c"]),*at)
        elif op=="swipe":
            self.shell(*(["input","swipe"] if self.adb else ["uinput","-T","-m"]),*at,*endpoint,argument)
        elif op=="drag" and self.adb:
            return self.held_drag(at,endpoint,argument)
        elif op in ("path","pinch","drag"):
            from review_gestures import ready,transmit
            ready(self,op)
            check=self.focus
            if not self.adb:
                from review_harmony import foreground
                identity=foreground(self)
                def check():
                    need(foreground(self)==identity,"手势目标窗口变化")
            return transmit(self,op,at,endpoint,argument,check)
        elif op=="input":
            need(re.fullmatch(r"[a-zA-Z0-9 _.]{1,160}",argument),"通用输入只支持短 ASCII 字符串")
            if self.adb:
                self.shell("input","text",argument.replace(" ","%s"))
            else:
                # hdc's joined shell syntax is deliberately narrower than adb's.
                need(" " not in argument,"hdc 空格输入需本包单独校准")
                self.shell("uitest","uiInput","inputText",*at,argument,timeout=12)
        else:
            raise ValueError("本平台没有该已校准动作")
