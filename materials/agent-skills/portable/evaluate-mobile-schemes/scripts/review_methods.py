"""Read-only observations from the current product. No navigation, device access or grading."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import review_origin as origin
from review_objections import check, digest, scope

HERE = Path(__file__).resolve().parent
RELEASE = HERE/"review_methods.json"
LIMIT = 8*1024*1024
METHODS = {
    "locate": ("定位当前页面中唯一且启用的可点击控件。仅返回采集时矩形，遮挡与实际命中另核。",
               "控件|定位|点击|按钮|输入|键盘|弹窗|布局|触摸|click|tap|button",
               dict(tree="布局变化后的界面树",page="当前页独有的锚点 ID",target="当前可点击控件的精确 ID")),
    "transition": ("核两棵树中可区分的页面或文字变化。操作时间、归因和中间画面另核。",
                   "切换|关闭|返回|取消|跳转|生效|弹窗|导航|恢复|更新|切页|状态文本|变化|switch|back|dismiss",
                   dict(before="操作前的树",after="操作后的树",start="原页面或对象 ID",target="目标页面或对象 ID",
                        start_text="原文字，跨页时可填 null",target_text="目标文字，跨页时可填 null")),
    "ime": ("同一树内核对输入法画布与控件矩形是否相交。需手看本机画面确认画布，分屏或浮动键盘慎用。",
            "键盘|输入法|keyboard|input method",
            dict(tree="键盘弹出时的树",target="应用控件 ID",ime_pkg="实测输入法窗口包名",canvas="实测键盘画布精确 ID",
                 overlap="预期相交填 true，不相交填 false")),
    "snapshot": ("比较两个已授权读取的 JSON 快照中同一对象的标量。文件相符不能证明发生过重启或 UI 恢复。",
                 "快照|重启|重进|持久|会话恢复|可恢复|落盘|杀进程|重开应用|persist|restart|snapshot",
                 dict(before="动作前快照",after="动作后快照",entity="标识同一对象的键路径数组",identity="对象标识值",
                      path="要核的字段路径数组",old="预期原值",new="预期新值，保持时填相同值")),
}


def release():
    """Only advertise the exact reviewed implementation and its exercised families."""
    try:
        proof=json.loads(RELEASE.read_text())
        fingerprint=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        if proof["sha256"]==fingerprint and proof["verified"]==sorted(METHODS):
            return fingerprint
    except (ValueError,TypeError,OSError,KeyError):
        pass
    return None


def guide(state,specs,rid=None):
    version=release()
    if not version:
        return dict(methods_warning="方法未验或版本已变，暂停推荐。可继续独立核实。")
    if rid is None:
        matches={}
        for key,spec in specs.items():
            if spec.get("type")=="hard-gate" or spec.get("hard_gate"):
                continue
            # Shared evidence boilerplate and low-tier failure descriptions are not test intents.
            anchors=spec.get("anchors")
            aims=[spec.get(k,"") for k in ("rubric","action","title","description")]
            if isinstance(anchors,dict):
                aims.extend(anchors.get(k,"") for k in ("2","3"))
            content=json.dumps(aims,ensure_ascii=False)
            for name,(_,pattern,_) in METHODS.items():
                if re.search(pattern,content,re.I):
                    matches.setdefault(name,[]).append(key)
        return dict(methods=matches,methods_hint="按本轮量表提示，未验证适用性。methods --id 题号 查填参和边界，先手核本包。")
    check(rid in specs,"本轮无此题")
    methods={}
    for name,(purpose,_,fields) in METHODS.items():
        binding=(state.get("identity") or {}).get("sha")
        methods[name]=dict(purpose=purpose,fields=fields,
                           case=digest([scope(state),binding,rid,name,version])[:20])
    return dict(methods=methods,id=rid,pkg=state["pkg"],serial=state["serial"],version=version,
                usage="选一个方法。输入 JSON 填该方法的 case 和 fields 中所有字段。路径用本轮 evidence/ 相对路径。"
                      "页面、控件、预期值从本包独立确认。控件可用完整 ID、id:完整ID、desc:完整描述或 text:精确文字。仅核输入，不定档。")


def unique(pairs):
    result={}
    for k,v in pairs:
        check(k not in result,"JSON 存在重复键")
        result[k]=v
    return result


def nodes(data):
    def aliases(owner,attrs,android=False):
        key=attrs.get("resource-id" if android else "id")
        if isinstance(key,str) and key:
            yield owner,"id:"+key,attrs
        for prefix,name in (("desc","content-desc" if android else "description"),("text","text")):
            value=attrs.get(name)
            if isinstance(value,str) and value.strip() and len(value)<=512:
                yield owner,prefix+":"+value,attrs

    def walk(node,owner="",shown=True):
        a=node["attributes"]
        owner=a.get("bundleName") or a.get("packageName") or owner
        alpha=a.get("opacity","")
        shown=(shown and a.get("visible",True) in (True,"true") and (alpha=="" or 0<float(alpha)<=1)
               and not any(a.get(k) in (True,"true") for k in ("password","isPassword","isPasswordMode")))
        if shown:
            yield from aliases(owner,a)
        for child in node.get("children",[]):
            yield from walk(child,owner,shown)
    if data.lstrip().startswith("<"):
        check("<!" not in data,"仅支持本地原始界面树")
        tree=ET.fromstring(data)
        check(tree.tag=="hierarchy","需要 Android hierarchy 树")
        def android(parent):
            for n in parent.findall("node"):
                a=n.attrib
                if a.get("visible-to-user","true")!="true" or a.get("password")=="true":
                    continue
                yield from aliases(a.get("package"),a,True)
                yield from android(n)
        yield from android(tree)
    else:
        yield from walk(json.loads(data,object_pairs_hook=unique))


def one(tree,owner,key,optional=False):
    check(isinstance(key,str) and key.strip(),"请填精确控件 ID")
    if not key.startswith(("id:","text:","desc:")):
        key="id:"+key
    hits=[a for pkg,ident,a in tree if pkg==owner and ident==key]
    if optional and not hits:
        return None
    check(len(hits)==1,f"指定窗口内 {key[:96]} 命中 {len(hits)} 个，须唯一")
    a=hits[0]
    m=re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]",a.get("bounds",""))
    check(m,"控件矩形缺失或格式异常")
    x,y,r,b=map(int,m.groups())
    check(r>x and b>y,"控件矩形为空")
    return (x,y,r,b),a


def scalar(v):
    return type(v) in (str,bool,int) or (type(v)==float and math.isfinite(v))


def field(data,keys):
    check(isinstance(keys,list) and 0<len(keys)<=20,"键路径须用非空数组")
    for k in keys:
        if type(k)==int and isinstance(data,list) and 0<=k<len(data):
            data=data[k]
        elif isinstance(k,str) and isinstance(data,dict) and k in data:
            data=data[k]
        else:
            raise ValueError("快照找不到字段。核对路径、版本与当前对象。")
    check(scalar(data),"快照字段须为非空值的标量")
    return data


def same(value,expected):
    return type(value) is type(expected) and value==expected


def observe(name,cfg,source,pkg):
    """Check only a fact visible in the supplied files. A mismatch needs independent review."""
    if name=="snapshot":
        check(cfg["path"]!=cfg["entity"] and scalar(cfg["identity"]) and cfg["identity"]!="",
              "指定独立的对象标识和观察字段")
        for which,key in (("before","old"),("after","new")):
            obj=json.loads(source[which],object_pairs_hook=unique)
            check(same(field(obj,cfg["entity"]),cfg["identity"]),"快照对象标识不符")
            check(same(field(obj,cfg["path"]),cfg[key]),which+" 的字段值或类型与预期不同")
        return dict(field=cfg["path"],changed=not same(cfg["old"],cfg["new"]))
    if name=="transition":
        before,after=[list(nodes(source[k])) for k in ("before","after")]
        def match(tree,ident,want,optional=False):
            check(want is None or isinstance(want,str),"预期文字用字符串或 null")
            node=one(tree,pkg,ident,optional)
            return node is not None and (want is None or node[1].get("text")==want)
        a,b=cfg["start"],cfg["target"]
        x,y=cfg["start_text"],cfg["target_text"]
        check(a!=b or (x is not None and y is not None and x!=y),"同控件须核两种不同文字")
        check(match(before,a,x) and match(after,b,y),"操作前或操作后观察与预期不符")
        check(not match(before,b,y,True) and not match(after,a,x,True),
              "目标状态已存在或旧状态仍在，无法确认切换")
        return dict(start=a,target=b,distinct=True)
    tree=list(nodes(source["tree"]))
    (x,y,r,b),a=one(tree,pkg,cfg["target"])
    if name=="locate":
        check(cfg["page"]!=cfg["target"],"请另选一个页面锚点")
        need_page=one(tree,pkg,cfg["page"])
        check(need_page[1] is not a,"页面锚点和目标实际是同一控件")
        check(all(a.get(f)=="true" or a.get(f) is True for f in ("enabled","clickable")),"目标不可点或状态不明")
        return dict(bounds=[x,y,r,b])
    check(name=="ime","无此方法")
    keyboard=cfg["ime_pkg"]
    check(isinstance(keyboard,str) and keyboard.strip() and keyboard not in
          (pkg,"com.ohos.sceneboard","com.android.systemui") and type(cfg["overlap"])==bool,
          "重新核对输入法包和预期相交状态")
    (l,t,w,h),_=one(tree,keyboard,cfg["canvas"])
    intersects=max(x,l)<min(r,w) and max(y,t)<min(b,h)
    check(intersects==cfg["overlap"],f"实际矩形相交={intersects}，画布上沿={t}，请看同轮画面")
    return dict(bounds=[x,y,r,b],canvas=[l,t,w,h],overlap=intersects)


def evaluate(root,state,specs,rid,name,cfg,files):
    from mobile_review import evidence,evidence_path
    check(name in METHODS and isinstance(cfg,dict),"方法名或参数无效")
    card=guide(state,specs,rid).get("methods",{}).get(name)
    check(card and card["case"]==cfg.get("case"),"方法版本或本单参数不符。请重新查看本题 methods。")
    check(set(cfg)==set(card["fields"])|{"case"},"字段不全或多余，请对照 methods")
    source={}
    stats=[]
    for slot in (("tree",) if "tree" in cfg else ("before","after")):
        path=cfg[slot]
        check(origin.canonical(path) and path.startswith("evidence/") and Path(path).name!="capture.json",
              "需要本轮 evidence/ 内的原始文件")
        p,info=evidence_path(root,path,state)
        check(p.resolve()==p and info.st_size<=LIMIT,"单个原件限 8 MB")
        origin.check(root,state,path,False)
        check(not origin.capture_receipt(root,{},path),"采集回执不能当作观察原件")
        sha=evidence(root,path,state)
        files[slot]=dict(path=path,sha256=sha)
        raw=p.read_bytes()
        check(hashlib.sha256(raw).hexdigest()==sha,"检查期间原件发生变化")
        source[slot]=raw.decode("utf-8-sig")
        stats.append(info)
    if len(stats)>1:
        check(not os.path.samestat(*stats) and files["before"]["sha256"]!=files["after"]["sha256"],
              "前后原件相同，无法独立核实两次采集")
        check(stats[0].st_mtime_ns<=stats[1].st_mtime_ns,"文件时间倒置，须先核采集顺序")
    answer=observe(name,cfg,source,state["pkg"])
    for x in files.values():
        check(evidence(root,x["path"],state)==x["sha256"],"检查期间原件发生变化")
    return answer


def invoke(root,state,specs,rid,name,load):
    import review_signals as signals
    check(rid in specs and state.get("workflow")=="2.11","须用本轮题号和 2.11 目录")
    files={}
    result=dict(id=rid,tool=name,files=files,version=release(),scope="仅核所给原件，不证明真实操作、前台、因果或档位")
    try:
        cfg=load()
        result["observation"]=evaluate(root,state,specs,rid,name,cfg,files)
        result["matched"]=True
    except (KeyError,IndexError,TypeError,AttributeError,ValueError,ET.ParseError,OSError,RuntimeError,OverflowError) as exc:
        result.update(matched=False,reason=str(exc)[:400] or "格式无法解析")
        result["fallback"]="停用受影响的判断。先核原件，再按当前授权独立验证最小缺口，勿盲目重试。"
        try:
            result["reported"]=signals.update(root,state,rid=rid,kind="检查异常",
                details=dict(tool=name,version=result["version"],expected=METHODS.get(name,("核对方法",))[0],
                             actual=result["reason"],evidence=files,impact=rid,fallback=result["fallback"]))
        except (ValueError,KeyError,TypeError,OSError,RuntimeError):
            result["tool_warning"]="未写入回报，须在委托交回时直接说明。"
    return result
