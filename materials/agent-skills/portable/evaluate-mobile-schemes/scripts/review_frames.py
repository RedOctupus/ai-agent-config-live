"""Decode a few real frames for navigation only. Never write to evidence/ or grade a row."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import mobile_review as m
import review_origin as origin
import review_visual as visual
from review_guidance import INVALID
from review_objections import digest, scope

need = m.need


def tool():
    need(sys.platform=="darwin","此机没有 Swift 视频解码工具，请直接回看原件")
    src = Path(__file__).with_suffix(".swift")
    cache = Path.home()/"Library/Caches/evaluate-mobile-schemes"
    cache.mkdir(mode=0o700,parents=True,exist_ok=True)
    need(not cache.is_symlink() and cache.stat().st_uid==os.getuid() and
         not cache.stat().st_mode & 0o022,"视频预览缓存目录异常")
    binary = cache/("frames-"+hashlib.sha256(src.read_bytes()).hexdigest()[:20])
    if not binary.exists():
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            build = subprocess.run(["/usr/bin/xcrun","swiftc","-parse-as-library",src,"-o",Path(tmp)/"frames"],
                                   capture_output=True,timeout=90)
            need(not build.returncode,"Swift 解码器编译失败 "+build.stderr.decode(errors="replace")[:240])
            os.replace(Path(tmp)/"frames",binary)
    need(not binary.is_symlink() and binary.is_file() and binary.stat().st_uid==os.getuid()
         and not binary.stat().st_mode & 0o022,"视频解码器异常")
    return binary


def directory(root):
    d = root/"review"/"previews"
    need(d.resolve()==d and not d.is_symlink(),"预览目录异常")
    return d


def frame_path(root,item):
    path = item["file"]
    need(re.fullmatch(r"review/previews/sample-[a-z0-9_]+/(?:frame-[0-9]+|overview)\.jpg",path),"预览路径异常")
    p = root/path
    need(p.resolve()==p and p.is_file() and p.stat().st_size<=6*1024*1024 and
         m.sha(p)==item["sha"],"预览帧已变化")
    return path


def lookup(root,state,video,sha):
    try:
        p = directory(root)/(digest(video)+".json")
        need(p.resolve()==p and p.is_file() and p.stat().st_size<32768,"预览不可用")
        info = m.read(p)
        checksum = info.pop("checksum")
        need(digest(info)==checksum and info["sha"]==sha and info["video"]==video and
             info["scope"]==scope(state),"非本轮原件")
        return dict(duration=info["duration"],overview=frame_path(root,info["sheet"]) if info.get("sheet") else None,frames=[
            dict(at_s=r["at_s"],requested_s=r["requested_s"],file=frame_path(root,r)) for r in info["frames"]],
                    sparse=info.get("sparse",False),missed=info["missed"])
    except INVALID:
        return None


def extract(root,state,video,seconds=None,fractions=None):
    need(visual.recording(video) and video.startswith("evidence/"),"请指定本单完整视频原件")
    original = m.evidence(root,video,state)
    receipt = origin.check(root,state,video,True)
    with (root/video).open("rb") as stream:
        need(b"ftyp" in stream.read(64),"此格式请直接回看原件")
    clicks = seconds if seconds else fractions or [.03,.25,.5,.75,.95]
    need(0<len(clicks)<=24 and all(math.isfinite(x) and 0<=x<(86400 if seconds else 1)
                                   for x in clicks),"给 1 至 24 个有效的录像秒数")
    args = [("s" if seconds else "f")+str(x) for x in clicks]
    parent = directory(root)
    parent.mkdir(mode=0o700,exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="sample-",dir=parent))
    try:
        r = subprocess.run([tool(),root/video,target,*args],cwd=target,
                           env=dict(os.environ,MOBILE_REVIEW_OVERVIEW="1"),
                           capture_output=True,timeout=40)
    except subprocess.SubprocessError as exc:
        raise ValueError("本机视频解码未完成，请回看原件") from exc
    need(not r.returncode and len(r.stdout)<32768,"无法解码指定时点，请核对视频时长和本机解码权限")
    data = json.loads(r.stdout)
    need(math.isfinite(data["duration"]) and 0<data["duration"]<86400 and
         0<len(data["frames"])<=len(clicks),"视频时间轴异常")
    for frame in data["frames"]:
        key = frame.pop("name")
        need(re.fullmatch(r"frame-[0-9]+\.jpg",key) and math.isfinite(frame["at_s"]) and
             0<=frame["at_s"]<=data["duration"],"解码结果异常")
        p = target/key
        need(p.resolve()==p and p.is_file() and 0<p.stat().st_size<=6*1024*1024,"解码结果不完整")
        frame.update(file=str(p.relative_to(root)),sha=m.sha(p))
    need(m.evidence(root,video,state)==original and receipt==origin.check(root,state,video,True),
         "解码期间录像或采集回执变化")
    data.update(scope=scope(state),video=video,sha=original,
                sparse=bool(data["missed"]) or any(abs(f["requested_s"]-f["at_s"])>.5 for f in data["frames"]))
    data["arguments"]=args
    if data.pop("overview",False):
        p=target/"overview.jpg"
        data["sheet"]=dict(file=str(p.relative_to(root)),sha=m.sha(p))
        frame_path(root,data["sheet"])
    doc = dict(data,checksum=digest(data))
    # Explicit frame queries do not replace the default overview.
    if not seconds:
        m.write(parent/(digest(video)+".json"),doc)
    m.write(target/"index.json",doc)
    return dict(video=video,duration=data["duration"],frames=data["frames"],missed=data["missed"],
                overview=data.get("sheet",{}).get("file"),
                sparse=data["sparse"],hint=("存在未取到或与请求偏离超过半秒的帧。" if data["sparse"] else "")+
                "Read 总览核对实际时点 at_s。连续性看不清再查原片，采样不能证明帧间变化。")


def background(root,state,data):
    """Called in the existing recording worker after the definitive receipt was published."""
    try:
        if (sys.platform!="darwin" or data.get("status")!="待回看"
                or (root/data["video"]).stat().st_size<1024):
            return
        from review_timeline import clip_points
        extract(root,state,data["video"],fractions=clip_points(root,state,data))
    except INVALID as exc:
        print("预览未就绪，仍可直接核原件。",str(exc)[:180],file=sys.stderr)


def overview(root,state,video,start,duration,issued):
    """One ordinary Read can inspect all representative positions for a short action."""
    try:
        if sys.platform!="darwin" or not duration or (root/video).stat().st_size<1024:
            return
        points=[.02,.5,.98]
        for at in issued:
            for offset in (-.2,.35):
                x=round((at-start+offset)/duration,6)
                if 0<x<1 and len(points)<6 and all(abs(x-y)*duration>.18 for y in points):
                    points.append(x)
        return extract(root,state,video,fractions=sorted(points))["overview"]
    except INVALID+(subprocess.SubprocessError,ArithmeticError):
        return None  # Never lose the operation or original if a preview fails.
