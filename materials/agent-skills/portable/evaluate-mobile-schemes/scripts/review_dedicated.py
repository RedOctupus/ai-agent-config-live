"""Explicitly authorised, disposable HarmonyOS 6.1.1 device. Never a window fallback."""
import json
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from mobile_review import need
from review_harmony import foreground
from review_projection import check_original
import review_jpeg as mux

MODE="harmony-dedicated"
AGENT="e1b8e75fad983aa29640784ee4b457fe7ac1c916a15f72c8b899d5a7716da651"
DEST="localabstract:uitest_socket"

def permitted(meta):
    if meta.get("mode")!=MODE:
        return meta.get("single_task") is True
    return (meta.get("single_task") is False and meta.get("device")=="hdc" and
            meta.get("approved_device") is True and meta.get("agent")==AGENT and
            meta.get("clock")=="host-arrival" and
            all(type(meta.get(k)) is int and meta[k]>0 for k in ("window","window_pid","emulator")) and
            isinstance(meta.get("subject_sha"),str) and bool(re.fullmatch("[a-f0-9]{64}",meta["subject_sha"])))

def check_machine(dev,owner):
    from review_capture import emulator_pid
    need(not dev.adb and emulator_pid(dev.prefix[-1])==owner and
         dev.shell("param get const.ohos.apiversion").strip()==b"24" and
         dev.shell("param get const.product.model").strip()==b"emulator" and
         dev.shell("param get const.product.software.version").startswith(b"emulator 6.1.0.126"),
         "仅限授权的鸿蒙 6.1.1 新建专机")

def jpeg_stream(sock,stopped):
    buf=bytearray()
    while not stopped.is_set():
        try: part=sock.recv(262144)
        except socket.timeout:continue
        need(part,"投屏连接断开")
        buf.extend(part)
        while len(buf)>=2:
            if buf[0]==10:
                del buf[0]
                continue
            need(buf.startswith(b'\xff\xd8') and len(buf)<8000000,"投屏数据异常")
            end=buf.find(b'\xff\xd9',2)
            if end<0:break
            frame=bytes(buf[:end+2])
            del buf[:end+2]
            yield frame

def tool(command,guard):
    guard()
    with subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as job:
        deadline=time.monotonic()+45
        try:
            while job.poll() is None:
                guard()
                need(time.monotonic()<deadline,"处理专机媒体超时")
                time.sleep(.12)
        finally:
            if job.poll() is None:job.kill()
        need(job.returncode==0,"专机媒体转换失败")
    guard()

def verify_video(path,tmp,guard):
    """Decode a short sample with the system converter before marking a clip ready."""
    need(path.is_file() and path.stat().st_size>1024,"无有效录像")
    sample=Path(tmp)/"decode.m4v"
    tool(["/usr/bin/avconvert","--source",path,"--preset","PresetLowQuality","--duration","0.25",
          "--output",sample],guard)
    need(sample.is_file() and sample.stat().st_size>1024,"专机录像无法解码")


class Dedicated:
    def __init__(self,source,dev,guard,artifact):
        need(source.get("mode")==MODE and source.get("approved_device") is True and
             source.get("agent")==AGENT and source.get("target")==dev.pkg and not dev.adb and
             source.get("serial")==dev.prefix[-1] and source.get("scope"),"没有本单专机授权")
        self.binding=dict(mode=MODE,device="hdc",single_task=False,approved_device=True,agent=AGENT,
                          clock="host-arrival",window=source["task"],window_pid=source["pid"],
                          emulator=source["emulator"],subject_sha=artifact)
        need(permitted(self.binding),"专机身份字段不全")
        self.dev,self.guard,self.source=dev,guard,source
        self.frames=[]
        self.times=[]
        self.first=threading.Event()
        self.done=threading.Event()
        self.error=None
        self.conn=self.reader=self.port=self.watch=None

    def forward(self,*args):
        return self.dev.run(*self.dev.prefix,"fport",*args,timeout=6).decode()
    def routes(self):
        return [row.split() for row in self.forward("ls").splitlines()
                if row.split()[:1]==[self.source["serial"]] and DEST in row.split()]
    def live(self):
        self.guard()
        need(self.error is None and not self.done.is_set(),self.error or "专机录像已结束")
    def check(self):
        self.live()
        foreground(self.dev,self.source)
    def monitor(self):
        try:
            while not self.done.wait(.25):
                self.guard()
        except Exception:
            self.error="已接管、超时或控制权变化，停止专机录制"
            self.done.set()
            self.first.set()
    def receive(self):
        size=0
        try:
            for frame in jpeg_stream(self.conn,self.done):
                t=time.time()
                if self.done.is_set():return
                size+=len(frame)
                need(size<=96*1024**2 and mux.size_of(frame)==(640,1380),"片段过大或尺寸变化")
                self.frames.append(frame)
                self.times.append(t)
                self.first.set()
        except Exception as exc:
            if not self.done.is_set():
                self.error="投屏中断 "+str(exc)[:100]
                self.first.set()
    def connect(self):
        d=self.dev
        need(not self.routes(),"专机投屏通道已占用，未抢占")
        def running():return b'@uitest_socket' in d.shell('cat /proc/net/unix | grep uitest_socket')
        if not running():
            d.shell('uitest start-daemon singleness',timeout=12)
            for _ in range(12):
                time.sleep(.2)
                if running():break
            else:raise ValueError("投屏服务未就绪，未发令")
        with socket.socket() as tmp:
            tmp.bind(("127.0.0.1",0))
            n=tmp.getsockname()[1]
        need("result:OK" in self.forward("tcp:"+str(n),DEST),"投屏连接未建立")
        self.port=n
        d.capture_port=n
        self.conn=socket.create_connection(("127.0.0.1",n),timeout=5)
        with self.conn.makefile("rb",buffering=0) as f:
            def call(method,params):
                self.guard()
                payload=dict(module="com.ohos.devicetest.hypiumApiHelper",method=method,params=params,
                             request_id=str(time.time_ns()),call="xdevice",client="127.0.0.1")
                self.conn.sendall(json.dumps(payload,separators=(",",":")).encode()+b"\n")
                return json.loads(f.readline(4096))["result"]
            driver=call("callHypiumApi",dict(api="Driver.create",this="Driver#0",args=[],message_type="hypium"))
            need(isinstance(driver,str) and driver.startswith("Driver#"),"触控服务未就绪")
            need(call("Captures",dict(api="startCaptureScreen",args={"options":{"scale":0.5}})) is True,
                 "设备投屏未开始")
        self.conn.settimeout(.45)
        self.reader=threading.Thread(target=self.receive,daemon=True)
        self.reader.start()
        need(self.first.wait(6),"未收到首帧")
        self.live()
        need(self.times,"投屏未取得首帧")

    def start(self,*,photo=False):
        from review_hap import confirm
        from review_gestures import ready
        check_machine(self.dev,self.source["emulator"])
        confirm(self.dev,self.source["subject"],self.binding["subject_sha"])
        ready(self.dev,"path")
        self.check()
        self.photo=photo
        if photo:return {}
        try:
            self.watch=threading.Thread(target=self.monitor,daemon=True)
            self.watch.start()
            self.connect()
            self.check()
            return {"host_frame_s":self.times[0]}
        except BaseException:
            self.close()
            raise

    def image(self,path):
        self.check()
        remote="/data/local/tmp/capture-"+secrets.token_hex(10)+".jpeg"
        with tempfile.TemporaryDirectory() as temp:
            jpeg=Path(temp)/"frame.jpeg"
            before=time.time()
            try:
                need(b"success" in self.dev.shell("snapshot_display","-f",remote),"设备截图失败")
                after=time.time()
                self.dev.run(*self.dev.prefix,"file","recv",remote,str(jpeg))
            finally:
                self.dev.guard()
                self.dev.shell("rm","-f",remote)
            self.check()
            tool(["/usr/bin/sips","-s","format","png",jpeg,"--out",path],self.guard)
            check_original(path)
        return dict(snapshot_times=[before,after])

    def close(self):
        self.done.set()
        if self.conn:
            try:self.conn.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            self.conn.close()
        for thread in (self.reader,self.watch):
            if thread:thread.join(2)
        if self.port:
            self.dev.capture_port=None
            self.guard()
            tcp="tcp:"+str(self.port)
            if [self.source["serial"],tcp,DEST,"[Forward]"] in self.routes():
                need("success" in self.forward("rm",tcp,DEST),"专机转发未释放")
            self.port=None

    def stop(self,path=None):
        try:self.check()
        finally:self.close()
        self.guard()
        if self.photo:return {}
        need(path and not self.error and len(self.frames)>1,"缺动态原帧，保留截图")
        durations=mux.intervals(self.times)
        with tempfile.TemporaryDirectory() as tmp:
            mov=Path(tmp)/"raw.mov"
            mov.write_bytes(mux.build_movie(self.frames,durations))
            tool(["/usr/bin/avconvert","--source",mov,"--preset","PresetHighestQuality","--output",path],self.guard)
            verify_video(path,tmp,self.guard)
        return dict(reason="completed",host_frame_s=self.times[0],duration=self.times[-1]-self.times[0],
                    frames=len(self.frames),maxGap=max(durations)/1000,
                    arrival_s=[round(t-self.times[0],6) for t in self.times])
