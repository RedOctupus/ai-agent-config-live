"""Match an HDC focus to the visible main window of one named foreground ability."""
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import zlib

from mobile_review import need


BUNDLE=re.compile(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)*",re.ASCII)


def select_window(rows,pids,missions,pkg,expected=None):
    """The window title is arbitrary and may include whitespace. Fail closed on multi-window."""
    reason="未能唯一确认本单应用的前台主窗口"
    need(BUNDLE.fullmatch(pkg),reason)
    pid=pids.strip()
    need(re.fullmatch(r"[1-9][0-9]*",pid),reason)
    focused=re.findall(r"(?m)^[ \t]*Focus window:[ \t]*([0-9]+)[ \t\r]*$",rows)
    need(len(focused)==1 and int(focused[0])>0,reason)
    windows=[]
    for line in rows.splitlines():
        before,sep,rect=line.partition("[")
        fields=before.split()
        if not sep or len(fields)<9:
            continue
        display,owner,win,kind,mode,_,_,_=fields[-8:]
        if win==focused[0] or (owner==pid and kind=="1"):
            need((display,owner,win,kind,mode)==("0",pid,focused[0],"1","1"),reason)
            need(rect.partition("]")[0].split()==["0","0",str(2*WIDTH),str(2*HEIGHT)],reason)
            windows.append(win)
    need(windows==focused,reason)
    tasks=re.split(r"(?m)^[ \t]*Mission ID #",missions)[1:]
    owned=[m for m in tasks if m.startswith(focused[0]+" ")]
    need(len(owned)==1,reason)
    block=owned[0].split("\n }",1)[0]
    main=re.match(r"\d+[ \t]+mission name #\[#"+re.escape(pkg)+
                  r":([A-Za-z0-9_.]+):([A-Za-z0-9_.]+)\]",block)
    need(main and re.search(r"(?m)^\s*bundle name \["+re.escape(pkg)+r"\]\s*$",block)
         and re.search(r"(?m)^\s*state #FOREGROUND\b",block),reason)
    result=dict(task=int(focused[0]),pid=int(pid),ability=main[2],module=main[1])
    if expected is not None:
        need(all(expected.get(k)==v for k,v in result.items()),"应用窗口已变化，请重新确认单窗口授权")
    return result


def foreground(device,expected=None):
    need(not device.adb and BUNDLE.fullmatch(device.pkg),"采集平台或包名不匹配")
    pid=device.shell("pidof",device.pkg).decode()
    tasks=device.shell("aa","dump","-a").decode()
    rows=device.shell('hidumper -s WindowManagerService -a "-a"').decode()
    return select_window(rows,pid,tasks,device.pkg,expected)

COMPANION="cn.mobilelab.windowcapture"
SYSTEM="com.ohos.sceneboard"
WIDTH,HEIGHT=628,1380
IMAGE_BYTES=WIDTH*HEIGHT*4
MODE="harmony-window"


def calibration(device):
    """Stock 6.0.0 and 6.1.1 can silently repurpose the capture as a blank extended display."""
    need(not device.adb and re.fullmatch(r"127\.0\.0\.1:[1-9]\d{3,4}",device.prefix[-1]),
         "仅校准本机专用鸿蒙模拟器")
    ident=tuple(device.shell("param","get",key).decode().strip() for key in
                ("const.product.model","const.ohos.apiversion","const.product.software.version"))
    need(ident==("emulator","19","emulator 5.1.0.235(SP3DEVC00E235R4P11)"),
         "该鸿蒙镜像未通过单窗口动态验证，禁止全屏代录。已校准 DevEco 5.1.1（19）5.1.0.235")
    need(not device.shell("pidof","com.huawei.emulatormultiscreen").strip(),
         "模拟器多屏组件会接管录制通道，禁止采集")


def check_origin(source,device,artifact):
    from review_capture import emulator_pid
    from review_device import Device
    from review_hap import confirm
    need(source.get("emulator")==emulator_pid(device.prefix[-1]),"模拟器进程变化，未沿用授权")
    confirm(device,source["subject"],artifact)
    companion=Device("hdc",dict(serial=device.prefix[-1],pkg=COMPANION),device.guard)
    confirm(companion,source["helper"],source["helper"]["eval_sha"])


def nodes(device):
    # Read only the approval or pairing sheet into a private temporary directory.
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/"notice.json"
        device.inspect(path)
        need(path.stat().st_size<4_000_000,"授权页异常")
        stack=[json.loads(path.read_bytes())]
        result=[]
        while stack:
            item=stack.pop()
            stack.extend(item.get("children",[]))
            result.append(item.get("attributes",{}))
        return result


def permission(items,rows,system_pid):
    fail="无法唯一确认系统单窗口授权页，未发令"
    focus=re.findall(r"(?m)^[ \t]*Focus window:[ \t]*(\d+)[ \t\r]*$",rows)
    pid=system_pid.strip()
    need(len(focus)==1 and re.fullmatch("[1-9][0-9]*",pid),fail)
    matches=[s.split()[:6] for s in rows.splitlines() if re.match(r"^SCBSysDialogDefault\d*\s",s)
             and s.split()[1:6]==["0",pid,focus[0],"2104","1"]]
    need(len(matches)==1,fail)
    for item in items:
        need(item.get("text") not in ("整个屏幕","共享系统声音","共享音频","共享整个屏幕"),fail)
    def unique(label,kind,button=None):
        hits=[item for item in items if item.get("text")==label]
        need(len(hits)==1 and hits[0].get("type")==kind and hits[0].get("hostWindowId")==focus[0],fail)
        if button:
            need(hits[0].get("id")==button and hits[0].get("clickable")==hits[0].get("enabled")=="true",fail)
        return hits[0]
    unique("允许“窗口核验”使用你的屏幕？","Text")
    unique("不允许","Button","advanced_dialog_button_0")
    yes=unique("允许","Button","advanced_dialog_button_1")
    bounds=re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]",yes.get("bounds",""))
    need(bounds,fail)
    left,top,right,bottom=map(int,bounds.groups())
    need(0<=left<right<=2*WIDTH and 0<=top<bottom<=2*HEIGHT,fail)
    return (left+right)//2,(top+bottom)//2


def approve(device,source,guard):
    need(source.get("auto_window") is True,"本单未授权确认系统单窗口弹窗")
    limit=time.monotonic()+5
    while time.monotonic()<limit:
        guard()
        time.sleep(.12)
        items=nodes(device)
        if any(it.get("text")=="允许“窗口核验”使用你的屏幕？" for it in items):
            break
        foreground(device,source)
    else:
        raise ValueError("未出现可确认的系统单窗口授权页")
    pid=device.shell("pidof",SYSTEM).decode()
    rows=device.shell('hidumper -s WindowManagerService -a "-a"').decode()
    x,y=permission(items,rows,pid)
    guard()
    need(b"No Error" in device.shell("uitest","uiInput","click",x,y),"系统授权结果不明")
    for _ in range(10):
        try:
            foreground(device,source)
            return
        except ValueError:
            time.sleep(.075)
    raise ValueError("系统授权后没有回到原应用窗口")


def same_targets(before,current,task,targets):
    """A consent sheet can outlive the button that prompted the original action."""
    fail="授权后窗口、对象或控件状态变化，未发令"
    for layout in (before,current):
        need(layout.device=="hdc" and len(layout.focused)==1 and layout.focused[0][1]==str(task),fail)
    for node in targets:
        idx=next((i for i,n in enumerate(before.nodes) if n is node),None)
        choice=before.choice(idx) if idx is not None else None
        need(choice and node.window==before.focused[0],fail)
        new=current.resolve(choice,stable=True)
        need(node.attrs.get("bounds")==new.attrs.get("bounds") and
             all(node.value(k)==new.value(k) for k in
                 ("enabled","clickable","focused","checked","selected","checkable")),fail)


def png(rgba):
    def chunk(tag,body):
        return struct.pack(">I",len(body))+tag+body+struct.pack(">I",zlib.crc32(tag+body))
    need(len(rgba)==IMAGE_BYTES,"无完整单窗口原始帧")
    header=struct.pack(">IIBBBBB",WIDTH,HEIGHT,8,6,0,0,0)
    filtered=b"".join(b"\0"+rgba[i:i+WIDTH*4] for i in range(0,len(rgba),WIDTH*4))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+chunk(b"IDAT",zlib.compress(filtered,2))+
            chunk(b"IEND",b""))



def command(source,request):
    with socket.create_connection(("127.0.0.1",source["port"]),timeout=3) as link:
        link.sendall((request+"\n").encode())
        with link.makefile("rb") as reader:
            result=reader.readline(96)
            need(result.endswith(b"\n"),"单窗口助手回执中断")
            return result.decode().strip()


def inflate(data):
    block=zlib.decompressobj()
    try:
        frame=block.decompress(data,IMAGE_BYTES+1)
    except zlib.error as exc:
        raise ValueError("单窗口原始帧损坏") from exc
    need(block.eof and not block.unused_data and len(frame)==IMAGE_BYTES,"单窗口原始帧大小异常")
    return frame


class Writer:
    def __init__(self,guard):
        script=Path(__file__).with_suffix(".swift")
        self.dir=tempfile.TemporaryDirectory()
        self.path=Path(self.dir.name)/"window.mp4"
        self.process=subprocess.Popen(["/usr/bin/xcrun","swift","-O",script,self.path],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL,bufsize=0)
        try:
            deadline=time.monotonic()+90
            os.set_blocking(self.process.stdin.fileno(),False)
            while not select.select([self.process.stdout],[],[],.12)[0]:
                guard()
                need(time.monotonic()<deadline,"编码器启动超时，未请求设备录制")
            need(self.process.stdout.read(1)==b"R","编码器未就绪，未请求设备录制")
        except BaseException:
            self.close(None)
            raise

    def push(self,stamp,raw):
        proc=self.process
        start=time.monotonic()
        for part in (struct.pack("<q",stamp),raw):
            view=memoryview(part)
            while view:
                need(time.monotonic()-start<3 and select.select([],[proc.stdin],[],1)[1],"单窗口编码停滞")
                try:
                    n=os.write(proc.stdin.fileno(),view[:16384])
                except BlockingIOError:
                    continue
                need(n>0,"传入编码器的帧中断")
                view=view[n:]
        need(select.select([proc.stdout],[],[],2)[0] and proc.stdout.read(1)==b"+","视频帧未获编码回执")

    def close(self,path):
        proc=self.process
        try:
            if path is None:
                proc.terminate()
            try:
                out,_=proc.communicate(timeout=45)
            except subprocess.TimeoutExpired as exc:
                proc.kill()
                proc.communicate()
                raise RuntimeError("单窗口编码结束超时") from exc
            if path is not None:
                if self.path.is_file():
                    with self.path.open("rb") as source,path.open("xb") as dest:
                        shutil.copyfileobj(source,dest)
                need(not proc.returncode and path.is_file() and path.stat().st_size>0,
                     "单窗口成片未能独立解码")
                return json.loads(out)
        finally:
            self.dir.cleanup()


def idle_interval(first,last,stamp,previous,current):
    # This compositor delivers an unchanged window roughly every 1–2 seconds.
    # Only exact, independently received pixels can bridge a short idle interval.
    if not last or stamp-last<=1_250_000:
        return None
    need(stamp-last<=3_200_000,f"窗口回调中断 {(stamp-last)/1e6:.2f} 秒，过程未证实")
    need(previous==current,f"间隔 {(stamp-last)/1e6:.2f} 秒的两端画面不同，过程未证实")
    return [(last-first)/1e6,(stamp-first)/1e6]


class HarmonyProjector:
    """Device time comes from OS surface callbacks, never from requested durations."""
    def __init__(self,source,device,guard):
        need(source.get("mode")==MODE and source.get("target")==device.pkg and not device.adb and
             source.get("serial")==device.prefix[-1] and source.get("auto_window") is True and
             BUNDLE.fullmatch(device.pkg) and device.pkg!=COMPANION and
             type(source.get("port")) is int and 1024<source["port"]<65536 and
             all(type(source.get(k)) is int and source[k]>0 for k in ("task","pid","helper_pid")) and
             re.fullmatch("[0-9a-f]{48}",source.get("ticket","")),"本机位没有匹配的单窗口授权")
        self.binding=dict(device="hdc",mode=MODE,window=source["task"],window_pid=source["pid"])
        self.source=source
        self.device=device
        self.guard=guard
        self.lock=threading.Condition()
        self.done=threading.Event()
        self.live=threading.Event()
        self.failure=None
        self.socket=self.monitor=self.reader=self.writer=None
        self.first=self.last=self.count=self.max_gap=0
        self.idle=[]
        self.latest=None
        self.ended=False

    def abort(self,error):
        with self.lock:
            if self.failure is None:
                self.failure=error
            self.done.set()
            self.lock.notify_all()
        if self.socket:
            try:
                self.socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def alive(self):
        self.guard()
        if self.failure:
            raise self.failure
        need(not self.done.is_set(),"单窗口采集已经终止")

    def heartbeat(self):
        due=0
        try:
            while not self.done.wait(.055):
                self.guard()
                if time.monotonic()<due:
                    continue
                if self.live.is_set():
                    foreground(self.device,self.source)
                if not self.done.is_set():
                    self.socket.sendall(b"h")
                due=time.monotonic()+.18
        except Exception as exc:
            if not self.done.is_set():
                self.abort(exc)

    def frames(self):
        try:
            while True:
                line=self.channel.readline(96)
                if line.startswith(b"END ") and self.done.is_set():
                    self.ended=True
                    return
                m=re.fullmatch(rb"F (\d{1,18}) (\d{1,9})\n",line)
                need(m,"单窗口来源中断、被遮蔽或已撤销")
                stamp,length=int(m[1]),int(m[2])
                need(self.last<stamp and 0<length<=IMAGE_BYTES+32768,"视频时钟回退或包长异常")
                data=self.channel.read(length)
                need(len(data)==length,"单窗口视频数据不完整")
                if self.failure:
                    return
                raw=inflate(data)
                # No evidence before the original task is in front after OS approval.
                if not self.live.is_set() or self.interval(stamp)[0]<self.authorized_at:
                    continue
                lag=time.time()-self.interval(stamp)[1]
                need(-.025<=lag<1.25,"视频传送延迟异常，保留诊断")
                self.guard()
                gap=idle_interval(self.first,self.last,stamp,self.latest,raw)
                if gap:
                    self.idle.append(gap)
                if self.last:
                    self.max_gap=max(self.max_gap,(stamp-self.last)/1e6)
                if self.writer:
                    self.writer.push(stamp,raw)
                with self.lock:
                    if not self.first:
                        self.first=stamp
                    self.latest=raw
                    self.count+=1
                    self.last=stamp
                    self.lock.notify_all()
        except Exception as exc:
            self.abort(exc)

    def interval(self,stamp):
        return [x+(stamp-self.origin)/1_000_000 for x in self.clock]

    def timed(self,stamp):
        # Carry the full host uncertainty through review_lane.frame_window.
        window=self.interval(stamp)
        return dict(elapsed=stamp/1000,elapsedNow=stamp/1000,lastFrame=stamp/1000,host_window=window)

    def start(self,*,photo=False):
        self.alive()
        calibration(self.device)
        if not photo:
            self.writer=Writer(self.guard)
        try:
            foreground(self.device,self.source)
            need(self.device.shell("pidof",COMPANION).decode().strip()==str(self.source["helper_pid"]),
                 "单窗口辅助进程已经变化，请重新授权")
            self.socket=socket.create_connection(("127.0.0.1",self.source["port"]),timeout=6)
            self.channel=self.socket.makefile("rb")
            start=time.time()
            self.socket.sendall(("OPEN "+self.source["ticket"]+"\n").encode())
            data=self.channel.readline(96)
            self.clock=(start,time.time())
            ack=re.fullmatch(rb"READY (\d+) (\d{1,18})\n",data)
            need(ack and int(ack[1])==self.source["task"] and 0<=self.clock[1]-start<1,
                 "窗口、授权或设备校时未通过")
            self.origin=int(ack[2])
            self.monitor=threading.Thread(target=self.heartbeat,daemon=True)
            self.monitor.start()
            self.reader=threading.Thread(target=self.frames,daemon=True)
            self.reader.start()
            approve(self.device,self.source,self.alive)
            self.authorized_at=time.time()
            self.live.set()
            with self.lock:
                self.lock.wait_for(lambda:self.failure or self.count>=2 and self.last-self.first>=150000,timeout=4)
                self.alive()
                need(self.count>=2 and self.last-self.first>=150000,"未收到连续可用的应用画面")
                result=self.timed(self.last)
                result.update(encoded=0 if photo else self.count,window=self.source["task"],active=True,
                              ready=True,visible=True,initialized=True)
            self.check()
            return result
        except BaseException as exc:
            self.abort(exc)
            self._finish(None)
            raise


    def check(self):
        self.alive()
        foreground(self.device,self.source)
        self.alive()
        with self.lock:
            if self.last and time.time()-self.interval(self.last)[0]>.55:
                previous=self.last
                self.lock.wait_for(lambda:self.failure or self.last>previous,timeout=3.4)
                self.alive()
                need(self.last>previous,"当前录制画面已经过期")
            need(self.last and time.time()-self.interval(self.last)[0]<.8,"当前画面不再新鲜")

    def image(self,path):
        self.check()
        requested=time.time()
        with self.lock:
            self.lock.wait_for(lambda:self.failure or self.interval(self.last)[0]>=requested,timeout=3.4)
            self.alive()
            stamp=self.last
            data=self.latest
            need(data and self.interval(stamp)[0]>=requested,"未收到本次请求后的单窗口画面")
        original=png(data)
        self.check()
        with path.open("xb") as out:
            out.write(original)
        return dict(self.timed(stamp),active=True,visible=True,pixels=WIDTH*HEIGHT)

    def _finish(self,path):
        self.done.set()
        if self.monitor:
            self.monitor.join(timeout=1.2)
        if self.socket and not self.failure:
            try:
                self.socket.sendall(b"q")
            except OSError as exc:
                self.abort(exc)
        if self.reader:
            self.reader.join(timeout=4)
            if self.reader.is_alive():
                self.abort(RuntimeError("采集端未按时停止"))
                self.reader.join(timeout=4)
        if self.socket:
            self.channel.close()
            self.socket.close()
        self.latest=None
        if self.writer:
            return self.writer.close(path)

    def stop(self,path=None):
        try:
            self.alive()
            foreground(self.device,self.source)
        except Exception as exc:
            self.abort(exc)
        receipt=self._finish(path)
        self.guard()
        if self.failure:
            raise self.failure
        need(self.ended,"未确认指定窗口已停止")
        result=dict(self.timed(self.last),first=self.first/1000,last=self.last/1000,reason="completed")
        if path is not None:
            need(receipt and receipt["frames"]==self.count and self.count>=2 and
                 receipt["audio"] is False and receipt["decoded"] is True and
                 abs(receipt["lastTime"]-(self.last-self.first)/1_000_000)<.004 and
                 0<receipt["maxGap"] and abs(receipt["maxGap"]-self.max_gap)<.004,
                 "动态原片断帧或时间不连续，保留诊断")
            result.update(receipt,idle_intervals=self.idle)
            # Never extend an event past the last sample by the container's final-frame hold.
            result["duration"]=min(receipt["duration"],receipt["lastTime"])
        return result
