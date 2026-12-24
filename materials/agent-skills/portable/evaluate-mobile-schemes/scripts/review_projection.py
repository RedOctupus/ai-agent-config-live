"""Local link to a single-task, video-only Android recorder with an existing consent."""
import json
import struct
import zlib
import re
import socket
import threading
import time

from mobile_review import need


MAX_IMAGE=128*1024*1024


def check_screenshot(raw):
    """Check the complete RGB/RGBA PNG stream from our Android Bitmap encoder."""
    fail="应用截图不完整或像素不可解码，保留取证缺口"
    need(8<len(raw)<=MAX_IMAGE and raw.startswith(b"\x89PNG\r\n\x1a\n"),fail)
    offset=8
    remaining=None
    stream=zlib.decompressobj()
    while offset+12<=len(raw):
        length,kind=struct.unpack_from(">I4s",raw,offset)
        end=offset+8+length
        need(end+4<=len(raw) and zlib.crc32(memoryview(raw)[offset+4:end])==
             struct.unpack_from(">I",raw,end)[0],fail)
        body=memoryview(raw)[offset+8:end]
        if kind==b"IHDR":
            need(offset==8 and length==13,fail)
            w,h,bits,color,compression,mode,interlace=struct.unpack(">IIBBBBB",body)
            need(w and h and bits==8 and color in (2,6) and compression==mode==interlace==0,fail)
            stride=1+w*(3 if color==2 else 4)
            remaining=stride*h
            need(remaining<=MAX_IMAGE,fail)
        elif remaining is None:
            raise ValueError(fail)
        elif kind==b"IDAT":
            try:
                data=stream.decompress(body,remaining+1)
            except zlib.error as exc:
                raise ValueError(fail) from exc
            need(len(data)<=remaining and not stream.unused_data and
                 all(code<=4 for code in data[remaining%stride::stride]),fail)
            remaining-=len(data)
        elif kind==b"IEND":
            need(length==0 and end+4==len(raw) and stream.eof and remaining==0,fail)
            return
        else:
            need(kind==b"PLTE" or kind[:1].islower(),fail)
        offset=end+4
    raise ValueError(fail)


def check_original(path):
    need(path.stat().st_size<=MAX_IMAGE,"应用截图超出单帧上限")
    check_screenshot(path.read_bytes())


class Projector:
    def __init__(self,source,pkg,serial,guard):
        need(source.get("mode")=="single-task" and source.get("target")==pkg and
             source.get("serial")==serial and type(source.get("task")) is int
             and type(source.get("port")) is int and 1024<source["port"]<65536 and
             re.fullmatch("[0-9a-f]{48}",source.get("ticket","")),"本机位没有可用的单应用授权")
        self.source=source
        self.guard=guard
        self.done=threading.Event()
        self.live=None
        self.failure=None
        self.owner=None
        self.recover_to=None

    def watch(self):
        self.guard()
        need(self.owner is None,"上次录制仍在处置")
        sock=socket.create_connection(("127.0.0.1",self.source["port"]),timeout=5)
        try:
            sock.sendall((self.source["ticket"]+" watch\n").encode())
            with sock.makefile("rb") as stream:
                answer=json.loads(stream.readline(4096))
            need(answer.get("target")==self.source["target"] and answer.get("watch") is True,
                 "单应用录制端未确认停手连接，停止本次采集")
            self.owner=sock
            return answer
        except BaseException:
            sock.close()
            raise

    def disconnect(self):
        owner,self.owner=self.owner,None
        if owner:
            owner.close()

    def request(self,command,dest=None):
        self.guard()
        with socket.create_connection(("127.0.0.1",self.source["port"]),timeout=6) as sock:
            sent=time.time()
            sock.sendall((self.source["ticket"]+" "+command+"\n").encode())
            with sock.makefile("rb") as stream:
                header=stream.readline(16384)
                received=time.time()
                need(header.endswith(b"\n") and sent<=received,"单应用录制回执中断或主机时间回拨")
                row=json.loads(header)
                row["host_window"]=[sent,received]
                need(not row.get("error") and row.get("target")==self.source["target"],
                     row.get("error") or "录制对象变化")
                if dest is not None:
                    if command=="image":
                        need(row.get("active") and row.get("visible") and row.get("pixels",0)>0,
                             "应用不可见，不留图")
                    raw=stream.read(128*1024*1024+1)
                    need(0<len(raw)<=128*1024*1024,"媒体大小异常")
                    if command=="image":
                        check_screenshot(raw)
                    else:
                        need(raw[4:8]==b"ftyp","原片不可用")
                    self.guard()
                    with dest.open("xb") as f:
                        f.write(raw)
        return row

    def status(self):
        return self.request("status")

    def heartbeat(self):
        due=time.monotonic()+.4
        while not self.done.wait(.06):
            try:
                self.guard()
                if time.monotonic()>=due:
                    info=self.request("beat")
                    self.validate(info)
                    due=time.monotonic()+.4
            except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
                self.failure=exc
                self.done.set()
                self.disconnect()

    @staticmethod
    def validate(info):
        need(info["active"] and info["visible"] and info["initialized"] and info["ready"]
             and not info.get("problem") and not info.get("codec"),
             info.get("problem") or info.get("reason") or info.get("codec") or
             "未取得应用实际画面，未就绪 "+",".join(k for k in ("active","visible","initialized","ready")
                                                   if not info.get(k)))

    def start(self,*,photo=False):
        try:
            return self.attach(photo=photo)
        except ValueError as exc:
            # A portrait chooser may report the landscape size only after the first
            # sink attaches. No business input has been issued at this point.
            if not self.source.get("rebind") or str(exc)!="window resized":
                raise
            status=self.status()
            if (status.get("active") is not False or not status.get("initialized") or
                    not status.get("visible") or status.get("problem") or status.get("codec") or
                    status.get("reason")!="window resized"):
                raise
            self.guard()
            return self.attach(photo=photo)

    def attach(self,*,photo=False):
        self.guard()
        self.done.clear()
        self.failure=None
        previous=self.watch()
        if previous.get("partial"):
            try:
                need(self.recover_to is not None,"上次中断录像待保存，不能启动新采集")
                target=self.recover_to()
                need(not target.exists(),"不可覆盖中断录制的原件")
                self.request("stop",target)
            except BaseException:
                self.disconnect()
                raise
        try:
            raw=self.request("photo" if photo else "start")
            begin=time.monotonic()
            refreshed=False
            while (raw["active"] and time.monotonic()-begin<4 and
                   (not raw["ready"] or not raw["initialized"])):
                time.sleep(.055)
                # Rebind only a still-empty sink of this same authorized task.
                # No user gesture, new consent, second owner, or encoder restart.
                if (not refreshed and time.monotonic()-begin>=.85 and raw.get("visible")
                        and raw.get("initialized") and raw.get("lastFrame")==0
                        and not any(raw.get(k) for k in ("encoded","codec","problem"))):
                    refreshed=True
                    raw=self.request("refresh")
                else:
                    raw=self.request("beat")
            self.validate(raw)
            if not photo:
                need(raw["encoded"]>0,"首帧尚未编码")
            self.ready=time.time()
            self.live=threading.Thread(target=self.heartbeat,daemon=True)
            self.live.start()
            return raw
        except BaseException:
            self.done.set()
            try:
                self.request("stop")
            except (OSError,RuntimeError,ValueError):
                pass
            finally:
                self.disconnect()
            raise

    def image(self,path):
        need(not self.failure,"录制中断，请核实前台")
        return self.request("image",path)

    def check(self):
        self.guard()
        need(not self.failure and not self.done.is_set(),"录制已断，保留部分原件")
        self.validate(self.status())

    def stop(self,path=None):
        self.done.set()
        if self.live:
            self.live.join(timeout=1)
        try:
            info=self.request("stop",path)
        finally:
            self.disconnect()
        self.guard()
        if path is not None:
            need(info["decoded"] and info["frames"]>1 and info["duration"]>0 and not info["audio"]
                 and info["last"]>info["first"],"无可用动态片段，仅留诊断")
        return info
