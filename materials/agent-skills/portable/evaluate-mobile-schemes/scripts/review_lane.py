"""Per-business-operation media. Use only the capture scope authorised for this device."""
from pathlib import Path
import re
import tempfile
import time

import mobile_review as m
import review_visual as visual
from review_objections import scope
from review_projection import Projector

ERRORS=(OSError,RuntimeError,TypeError,ValueError,KeyError,AttributeError)


def grant_version(root):
    """Reconsider an exception on a changed consent file, without copying credentials."""
    file=root.parent/".mobile-capture"/(root.name+".json")
    try:
        info=file.lstat()
    except FileNotFoundError:
        return None
    return [info.st_ino,info.st_mtime_ns,info.st_size]


def source(root,state):
    file=root.parent/".mobile-capture"/(root.name+".json")
    m.need(file.resolve()==file and file.is_file() and file.stat().st_size<=4096,
           "本机采集未授权，停止必录动作，保留缺口并联系主会话")
    data=m.read(file)
    m.need(data["root"]==str(root) and data["scope"]==scope(state) and data["serial"]==state["serial"] and
           data["target"]==state["pkg"],"采集授权不属于本单机位")
    return data


def authorized(root,state,device,guard):
    data=source(root,state)
    if not device.adb:
        from review_dedicated import Dedicated,MODE
        if data.get("mode")==MODE:
            return Dedicated(data,device,guard,state["identity"]["sha"])
        from review_harmony import HarmonyProjector,check_origin
        from review_verification import enabled
        client=HarmonyProjector(data,device,guard)
        if enabled(state):
            check_origin(data,device,state["identity"]["sha"])
        return client
    if data.get("rebind") and getattr(device,"prepared_grant",None)!=grant_version(root):
        from review_rebind import ensure
        data=ensure(root,state,device,guard) or data
    device.focus()
    top=device.shell("dumpsys","activity","activities").decode(errors="replace")
    current=re.findall(r"(?m)^\s*topResumedActivity=.*?\bu0 "+re.escape(state["pkg"])+r"/\S+ t(\d+)\b",top)
    m.need(current==[str(data["task"])],"采集前台与已授权的应用任务不一致")
    client=Projector(data,state["pkg"],state["serial"],guard)
    if data.get("rebind"):
        client.binding=dict(device="adb",mode="single-task",task=data["task"],
                            subject_sha=data["rebind"]["subject"],single_task=True)

    def partial():
        guard()
        place=folder(root,"clip")
        path=place/"interrupted.mp4"
        receipt(root,place,state,[],"采集失败",reason="原持有进程中断，未核时间范围，仅保留诊断",
                ready=False,partial=rel(root,path),recovered_at=m.now())
        return path
    client.recover_to=partial
    return client


def folder(root,prefix):
    return Path(tempfile.mkdtemp(prefix=prefix+"-",dir=root/"evidence"))


def rel(root,path):
    return str(path.relative_to(root))


def binding(projector):
    facts=getattr(projector,"binding",None)
    return facts if isinstance(facts,dict) else {}


def receipt(root,place,state,ids,status,**kw):
    name=rel(root,place/"capture.json")
    data=dict(device=kw.pop("device","adb"),pkg=state["pkg"],serial=state["serial"],scope=scope(state),
              ids=list(ids),status=status,capture_relative=name,single_task=kw.pop("single_task",True),**kw)
    m.write(root/name,data)
    return data


def frame_window(info,frame,at):
    # The helper timestamps its header before encoding or transmitting the file.
    if "host_frame_s" in info:
        return [info["host_frame_s"]]*2
    if "snapshot_times" in info:
        return info["snapshot_times"]
    age=(info["elapsedNow"]-info[frame])/1000
    lo,hi=info.get("host_window",(at,at))
    m.need(0<=age and lo<=hi,"采集时间不明，保留诊断")
    rounding=.001 if "host_window" in info else 0
    return [lo-age-rounding,hi-age+rounding]


def covers(result,lo,hi,issued):
    # No input can be proven by a sparse, unchanged interval. Include clock uncertainty.
    return hi<=issued<=lo+result["duration"] and not any(
        lo+a<=issued<=hi+b for a,b in result.get("idle_intervals",[]))


def still(root,state,ids,projector,*,device=None,tree=None,mark=None,label="",phase=None,provisional=False):
    place=folder(root,"shot")
    path=place/"screen.png"
    start=m.now()
    frame=projector.image(path)
    image=rel(root,path)
    at=m.now()
    window=frame_window(frame,"elapsed",at)
    values=dict(image=image,started=start,image_at=at,frame_window=window,
                frame_at=window[0] if phase=="after" else window[1],
                phase=phase,ready=not provisional,mark=mark,evidence={image:label or "核对本机画面与本题状态"})
    if device:
        layout=place/("layout.xml" if device.adb else "layout.json")
        values["tree_started"]=m.now()
        device.inspect(layout)
        device.focus()
        tree=rel(root,layout)
    if tree:
        values.update(tree=tree,tree_at=(root/tree).stat().st_mtime)
    return receipt(root,place,state,ids,"采集中" if provisional else "待核图",
                   ended=m.now(),**binding(projector),**values)


def single_photo(root,state,ids,projector,**fields):
    # A complete-looking PNG is not evidence if the OS revokes ownership before shutdown.
    projector.start(photo=True)
    try:
        draft=still(root,state,ids,projector,provisional=True,**fields)
    finally:
        projector.stop()
    draft.update(ready=True,status="待核图",ended=m.now())
    m.write(root/draft["capture_relative"],draft)
    return draft


def standalone(root,state,device,ids,*,photo,tree,label,mark):
    from review_device import Device
    from review_flow_io import Operation
    from review_segment import guard
    from review_verification import enabled
    m.need(enabled(state) and device in ("adb","hdc"),"本轮无受管采集通道")
    m.need(photo,"业务操作自动起录，不能在未限定目标时另开整屏录制")
    operation=Operation(root,state,m.snapshot(root)[1])

    def check():
        guard(root,state)
        operation.check_context()
    dev=Device(device,state,check)
    projector=authorized(root,state,dev,check)
    return single_photo(root,state,ids,projector,device=dev if tree else None,mark=mark,label=label)


class Capture:
    def __init__(self,session):
        self.session=session
        self.root,self.state,self.ids=session.root,session.state,session.ids
        self.projector=None
        self.place=None
        self.events={}
        self.issued={}
        self.gaps={}
        self.error=None
        self.first=None
        rules=(visual.media_rules(session.specs[key]) for key in self.ids)
        self.required=any(rule["video"] or rule["pair"] or rule["either"] for rule in rules)

    def preview(self,tree):
        """Let either role inspect its own single-task pixels without sending an input."""
        current=self.projector or authorized(self.root,self.state,self.session.device,self.session.check)
        if not self.projector:
            return single_photo(self.root,self.state,self.ids,current,tree=tree)
        current.check()
        return still(self.root,self.state,self.ids,current,tree=tree)

    def failure(self,exc):
        self.error=str(exc)[:250] or "未取得应用画面"
        if not self.place:
            self.place=folder(self.root,"clip")
        raw=self.place/"record.mp4"
        self.gap=receipt(self.root,self.place,self.state,self.ids,"采集失败",reason=self.error,
                         single_task=binding(self.projector).get("single_task",True),
                         partial=rel(self.root,raw) if raw.is_file() else None,
                         ready=False,started=self.first or m.now(),ended=m.now(),
                         operations=list(self.events),grant=grant_version(self.root),
                         device="adb" if getattr(self.session.device,"adb",True) else "hdc")

    def before(self,step):
        from review_flow_io import load
        op=step["operation"]
        self.events[op]={}
        live=None if getattr(self.session,"assistant",None) else load(self.root,self.state)
        # A condition can require evidence of a transition even when the rubric only
        # describes its effect. Do not impose a sibling condition on this operation.
        condition=live.tasks[live.data["ops"][op]["task"]].get("condition") if live else None
        media=(condition or {}).get("media",[])
        transition="video" in media or ("image" in media and condition.get("kind") in ("effect","timing"))
        critical=self.required or transition or bool(live and any(
            task.get("window") and (task.get("expensive") or task.get("onsite"))
            for task in live.protected().values()))
        if not self.projector and not self.error:
            # A second Harmony attempt could display a second system authorisation sheet.
            for _ in range(2 if getattr(self.session.device,"adb",True) else 1):
                try:
                    candidate=authorized(self.root,self.state,self.session.device,self.session.check)
                    raw=candidate.start()
                    self.projector=candidate
                    self.start_clock=raw
                    self.first=frame_window(raw,"lastFrame",m.now())[0]
                    self.place=folder(self.root,"clip")
                    receipt(self.root,self.place,self.state,self.ids,"录制中",started=self.first,ready=True,**binding(candidate))
                    self.error=None
                    break
                except InterruptedError:
                    raise
                except ERRORS as exc:
                    self.failure(exc)
                    if "未授权" in self.error or "范围" in self.error:
                        break
        if not self.projector:
            m.need(not critical and (getattr(self.session.device,"adb",True) or grant_version(self.root) is None),
                   "采集受阻，未发令。"+self.error)
            return
        self.projector.check()
        if step.get("window"):
            return  # One uninterrupted clip. Do not lose the live state to synchronous PNG transfer.
        image=still(self.root,self.state,self.ids,self.projector,tree=step["before"],phase="before")
        step["before_image"]=self.events[op]["before_image"]=image["image"]

    def confirm(self,targets,check):
        """Refresh selectors after a system sheet without changing a stored first example."""
        if binding(self.projector).get("device")!="hdc":
            return
        from review_harmony import same_targets
        from review_targets import Layout,LIMIT
        self.projector.check()
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/"again.json"
            self.session.device.inspect(file)
            m.need(file.stat().st_size<=LIMIT,"授权后树过大，未发令")
            current=Layout(file.read_text(encoding="utf-8-sig"),self.state["pkg"])
        current.foreground(self.state["pkg"])
        before=self.session.layout
        same_targets(before,current,self.projector.binding["window"],targets)
        try:
            self.session.layout=current
            check()
        finally:
            self.session.layout=before
        self.projector.check()

    def after(self,step):
        op=step.get("operation")
        if not self.projector or op not in self.events or not step.get("sent") or not step.get("after"):
            return
        self.issued[op]=step.get("issued",step.get("requested",step["sent"]))
        if step.get("window"):
            return
        try:
            self.session.check()
            self.session.device.focus()
            image=still(self.root,self.state,self.ids,self.projector,tree=step["after"],phase="after")
            if image["frame_at"]<self.issued[op]:
                step["capture_gap"]="末帧早于发令，保留诊断，不能算操作后截图"
                self.gaps.setdefault(op,{})["stale_image"]=image["image"]
                image.update(status="旧帧",ready=False)
                m.write(self.root/image["capture_relative"],image)
            else:
                step["image"]=self.events[op]["image"]=image["image"]
        except ERRORS as exc:
            self.error=str(exc)
            step["capture_gap"]=self.error

    def finish(self):
        from review_flow_io import edit
        if not self.events:
            return None
        video=None
        if self.projector:
            raw=self.place/"record.mp4"
            try:
                result=self.projector.stop(raw)
                m.need(result["reason"]=="completed" and not self.error,
                       self.error or "录制提前结束，仅保留有效部分待核")
                lo,hi=frame_window(result,"first",m.now())
                if "host_window" in self.start_clock:
                    origin=dict(self.start_clock,first=result["first"])
                    early,late=frame_window(origin,"first",m.now())
                    lo,hi=max(early,lo),min(late,hi)
                    m.need(lo<=hi,"录制前后时钟范围不一致，保留原片")
                start=(lo+hi)/2
                video=rel(self.root,raw)
                covered=[]
                for ref,issued in self.issued.items():
                    if covers(result,lo,hi,issued):
                        covered.append(ref)
                    else:
                        self.gaps.setdefault(ref,{})["outside_video"]=True
                receipt(self.root,self.place,self.state,self.ids,"待回看",video=video,
                        started=start,start_window=[lo,hi],ended=m.now(),duration=result["duration"],frames=result["frames"],
                        ready=True,decoded=True,audio=False,operations=covered,
                        **{k:result[k] for k in ("idle_intervals","maxGap","arrival_s") if k in result},
                        evidence={video:"专机画面，含系统界面，按接收时间回放" if binding(self.projector).get("single_task") is False
                                  else "单应用实际操作，待目验"},**binding(self.projector))
            except ERRORS as exc:
                self.failure(exc)
        if self.place:
            name=rel(self.root,self.place/"capture.json")
            media={ref:dict(images,capture=name,
                     video=video if ref in self.issued and not self.gaps.get(ref,{}).get("outside_video") else None,
                     error=self.error,gap=self.gaps.get(ref)) for ref,images in self.events.items()}
            if getattr(self.session,"assistant",None):
                self.session.flow.media(media)
            else:
                with edit(self.root,self.state) as b:
                    for ref,files in media.items():
                        b.data["ops"][ref]["media"]=files
            report=dict(capture=name,video=video,error=self.error,operations=self.events,gaps=self.gaps)
            if (video and not self.error and not getattr(self.session,"assistant",None)
                    and self.state.get("workflow_release")=="3.3.1"):
                from review_frames import overview
                report["overview"]=overview(self.root,self.state,video,start,result["duration"],self.issued.values())
            if video and binding(self.projector).get("single_task") is False:
                report.update(clock="host-arrival",max_gap_ms=result["maxGap"],
                              note="已授权专机完整画面，按接收时间回放。帧间变化与精确用时需另证。")
            return report
        return None
