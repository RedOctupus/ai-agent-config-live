"""One bounded on/off control, sampled via a documented Android JSON interface."""
import json
from pathlib import Path
import re
import time

import mobile_review as m
from review_decision import enabled
from review_objections import digest
from review_targets import rect

need=m.need
LIMIT=2000000


def contract(state,name):
    need(enabled(state) and m.text(name) and re.fullmatch(r"files/[A-Za-z0-9_][\w-]{0,80}\.json",name,re.ASCII),
         "仅可读取本包题面公开的单层 JSON 状态文件")
    artifact=Path(state["identity"]["artifact"])
    document=artifact.parent/"instruction.md"
    need(document.resolve()==document and document.is_file() and document.stat().st_size<=4000000
         and re.search(r'(?m)^#{1,6}\s+[`"]?'+re.escape(name)+r'[`"]?\s*$',document.read_text()),
         "交付说明未以独立标题声明该状态接口，停止读取")
    return m.sha(document)


def anchor(text,pkg,key):
    """Only a native, enabled, unique view in a single visible activity can be reused."""
    windows=re.findall(r"(?m)^\s*ACTIVITY\s+(\S+)\s+(\w+)\s+pid=",text)
    need(len(windows)==1 and windows[0][0].startswith(pkg+"/") and text.count("View Hierarchy:")==1,
         "当前活动或窗口不唯一")
    stack=[]
    matches=[]
    for line in text.split("View Hierarchy:",1)[1].splitlines():
        match=re.match(r"^( +)\S+?\{[\da-f]+ (\S+) \S+ (-?\d+),(-?\d+)-(-?\d+),(-?\d+)(.*)$",line)
        if not match:
            if line.strip() and stack:
                break
            continue
        level=len(match[1])
        flags=match[2]
        while stack and stack[-1][0]>=level:
            stack.pop()
        x1,y1,x2,y2=map(int,match.groups()[2:6])
        ox,oy=stack[-1][1:3] if stack else (0,0)
        visible=flags.startswith("V") and (not stack or stack[-1][3])
        stack.append((level,ox+x1,oy+y1,visible))
        if re.search(r"\s(?:app|"+re.escape(pkg)+r"):id/"+re.escape(key)+r"(?:\s|\})",match[7]):
            need(visible and flags[2:3]=="E" and flags[6:7]=="C" and x2>x1 and y2>y1,
                 "目标不可见、不可点击或已禁用")
            matches.append((*windows[0],(ox+x1,oy+y1,ox+x2,oy+y2)))
    need(len(matches)==1,"短窗控件无法唯一定位，未发后续动作")
    return matches[0]


def locate(session,key):
    dev=session.device
    dev.focus()
    # Resolve the actual foreground component without shell interpolation.
    text=dev.shell("dumpsys","activity","activities").decode(errors="replace")
    pkg=dev.pkg
    names=re.findall(r"(?m)^\s*topResumedActivity=.*?\bu0 ("+re.escape(pkg)+r"/[.\w]+) t\d+\b",text)
    need(len(names)==1,"本包前台不唯一")
    tree=dev.shell("dumpsys","activity",names[0],timeout=2).decode(errors="replace")
    return anchor(tree,pkg,key)


def fetch(session,name):
    """Read only an explicitly published file. Store original bytes, including original field names."""
    dev=session.device
    dev.focus()
    path=dev.shell("run-as",dev.pkg,"realpath",name,timeout=2).decode().strip()
    need(path in ("/data/data/"+dev.pkg+"/"+name,"/data/user/0/"+dev.pkg+"/"+name),
         "本包状态文件已重定向或不可读")
    raw=dev.run(*dev.prefix,"exec-out","run-as",dev.pkg,"head","-c",str(LIMIT+1),name,timeout=2)
    need(0<len(raw)<=LIMIT,"公开快照长度异常")
    return raw


def read(session,name,*,field=None,expected=None):
    need(session.kind=="adb","快速状态接口仅适用于 Android")
    sha=contract(session.state,name)
    end=time.monotonic()+.65
    while True:
        session.check()
        raw=fetch(session,name)
        session.reads+=1
        dest=session.folder/f"public-{session.reads}.json"
        with dest.open("xb") as output:
            output.write(raw)
        data=m.read(dest)
        need(isinstance(data,dict),"公开状态不是 JSON 对象")
        if field is None or data.get(field) is expected or time.monotonic()>=end:
            break
        time.sleep(.045)
    session.check()
    session.device.focus()
    return dict(file=str(dest.relative_to(session.root)),contract=sha,data=data)


def pulse(session,request):
    """No blind double tap. Each side is a different, durably recorded operation."""
    from review_rebind import ensure
    need(enabled(session.state) and session.kind=="adb" and not session.records,
         "短窗口仅用于新受管 Android 脚本的首个动作")
    need(set(request)=={"op","target","file","field","start","protect","ms"} and
         type(request["start"]) is bool and type(request["ms"]) is int and 0<=request["ms"]<=1800,
         "给定公开布尔字段的起态及中间停留时长 0–1800 毫秒")
    target=request["target"]
    key=re.fullmatch(r"id:(?:"+re.escape(session.state["pkg"])+r":id/)?(\w+)",target,re.ASCII)
    need(key,"须用本包唯一原生资源 ID")
    name,field,start,keep=(request[k] for k in ("file","field","start","protect"))
    need(m.text(field) and isinstance(keep,list) and keep and all(m.text(k) for k in keep) and field not in keep,
         "须指定布尔变化字段及界面身份保护字段")
    contract(session.state,name)
    ensure(session.root,session.state,session.device,session.check)
    session.read()
    node=session.target(target,action=True)
    bounds=tuple(rect(node.attrs["bounds"]))
    before=read(session,name)
    need(before["data"].get(field) is start and all(k in before["data"] for k in keep),
         "实际起态或保护字段不符，未发令")
    fixed={k:before["data"][k] for k in keep}
    wanted=(not start,) if request["op"]=="toggle" else (not start,start)
    session.left=len(wanted)
    first=None
    for index,want in enumerate(wanted):
        if index:
            time.sleep(request["ms"]/1000)
        session.check()
        view=locate(session,key[1])
        need(view[2]==bounds and (not first or first==view),"控件位置或活动发生变化，停止后续动作")
        first=view
        ref=session.flow.prepare(session.rid,"tap",[target],before["file"],target=target,
                                 premise=digest([view,before["file"],field,not want]))
        step=dict(operation=ref,target=target,before=before["file"],expected=want,
                  window=index+1,contract=before["contract"],protected=fixed,field=field)
        session.records.append(step)
        try:
            session.capture.before(step)
            need(session.capture.projector,"短时变化缺授权录像，未发令")
            session.device.focus()
            session.flow.sending(ref)
            step["issued"]=m.now()
            session.left-=1
            session.device.send("tap",node.center())
            step["sent"]=m.now()
            after=read(session,name,field=field,expected=want)
            actual=after["data"]
            need(before["contract"]==after["contract"],"公开快照契约变化，先核现场")
            step.update(after=after["file"],value=actual.get(field))
            need(all(k in actual and actual[k]==v for k,v in fixed.items()),"保护字段有变化，不继续")
            need(actual.get(field) is want,"布尔结果未确认，停止后续动作")
            session.confirmed+=1
            step["outcome"]="observed"
            before=after
        except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
            step.update(reason=str(exc)[:200],outcome="mismatch" if step.get("after") else
                        "unknown" if step.get("issued") else "not_sent")
            raise
        finally:
            session.capture.after(step)
            session.flow.complete(ref,step.get("after"),step.get("outcome","unknown"),
                                  valid=bool(step.get("after")),reason=step.get("reason"),
                                  **({} if session.assistant else dict(returned=step.get("sent"))))
            with (session.folder/"events.jsonl").open("a") as stream:
                stream.write(json.dumps(step,ensure_ascii=False)+"\n")
    return dict(operations=[s["operation"] for s in session.records],file=before["file"],value=wanted[-1])
