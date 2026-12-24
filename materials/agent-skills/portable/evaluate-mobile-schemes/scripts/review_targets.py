"""Local selection from a real first example. Re-resolve references, never replay coordinates."""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import mobile_review as m
import review_origin as origin
from review_methods import LIMIT, unique
from review_objections import digest, scope

REF = re.compile(r"e([a-f0-9]{16})\.([0-9]{1,5})")
FIELDS = ("text","desc","id","enabled","clickable","focused","checked","selected","checkable","type")
need = m.need


def flag(v):
    if v is True or v=="true":
        return True
    if v is False or v=="false":
        return False
    return None


def rect(raw):
    match=re.fullmatch(r"\[([0-9]{1,6}),([0-9]{1,6})\]\[([0-9]{1,6}),([0-9]{1,6})\]",str(raw))
    if match:
        x,y,r,b=map(int,match.groups())
        if 0<=x<r<=65535 and 0<=y<b<=65535:
            return [x,y,r,b]


@dataclass
class Node:
    attrs: dict
    parents: tuple
    enabled: object
    private: bool
    window: object

    @property
    def text(self):
        return self.value("text")

    def value(self,key):
        need(key in FIELDS,"不支持的观察字段")
        if key=="enabled":
            return self.enabled
        if key in ("checked","clickable","checkable","selected","focused"):
            return flag(self.attrs.get(key))
        if self.private:
            return None
        value=self.attrs.get({"desc":"content-desc","id":"resource-id","type":"class"}.get(key,key),
                             self.attrs.get({"desc":"description"}.get(key,key)))
        return value if isinstance(value,str) else None

    def keys(self):
        return tuple((k,self.value(k)) for k in ("id","desc","text")
                     if self.value(k) and self.value(k).strip() and len(self.value(k))<=512)

    def center(self):
        b=rect(self.attrs.get("bounds"))
        need(b, "控件没有有效边界")
        return ((b[0]+b[2])//2,(b[1]+b[3])//2)


@dataclass(frozen=True)
class Choice:
    key: tuple
    parent: tuple
    kind: str
    label: str
    description: str
    context: tuple
    identifier: str

    def object_key(self):
        return digest([self.key,self.parent,self.kind,self.identifier,self.label,self.description,self.context])[:20]


class Layout:
    def __init__(self,raw,pkg):
        need(len(raw)<=LIMIT,"界面树过大")
        self.nodes=[]
        self.index=defaultdict(list)
        self.owners=set()
        self.focused=[]
        self.require_focus=False
        self.device="adb" if raw.lstrip().startswith("<") else "hdc"
        try:
            if self.device=="adb":
                need("<!" not in raw,"不接受 XML 声明或实体")
                tree=ET.fromstring(raw)
                need(tree.tag=="hierarchy","需要 Android hierarchy")
                for child in tree.findall("node"):
                    self._add(child,pkg)
            else:
                self._add(json.loads(raw,object_pairs_hook=unique),pkg)
        except (ET.ParseError,KeyError,TypeError,AttributeError,OverflowError,RecursionError) as exc:
            raise ValueError("界面树无法解析") from exc

    def _add(self,node,pkg,parents=(),owner="",disabled=False,private=False,depth=0,window=None):
        need(depth<=120 and len(self.nodes)<30000,"界面树过深或过大")
        if self.device=="adb":
            a=node.attrib
            children=node.findall("node")
        else:
            a=node["attributes"]
            children=node.get("children",[])
        need(isinstance(a,dict) and isinstance(children,list),"界面树节点格式不符")
        opacity=a.get("opacity","")
        if (any(k in a and flag(a[k]) is not True for k in ("visible-to-user","visible"))
                or (opacity!="" and not 0<float(opacity)<=1)):
            return
        owner=(a.get("package") if self.device=="adb" else a.get("bundleName") or a.get("packageName")) or owner
        if owner:
            self.owners.add(owner)
        if self.device=="hdc":
            if depth==0 or a.get("type")=="root" or a.get("abilityName") or a.get("bundleName"):
                window=(owner,a.get("hostWindowId"),id(node))
                if flag(a.get("focused")) is True:
                    self.focused.append(window)
            elif a.get("hostWindowId") and window and a["hostWindowId"]!=window[1]:
                window=None
        disabled=disabled or flag(a.get("enabled")) is False
        private=private or any(flag(a.get(k)) is True for k in ("password","isPassword","isPasswordMode"))
        if owner==pkg:
            idx=len(self.nodes)
            value=Node(a,parents,False if disabled else flag(a.get("enabled")),private,window)
            self.nodes.append(value)
            for key in value.keys():
                self.index[key].append(idx)
            parents=(idx,)+parents
        for child in children:
            self._add(child,pkg,parents,owner,disabled,private,depth+1,window)

    def foreground(self,pkg):
        need(self.nodes,"未找到本包前台界面")
        if self.device=="hdc":
            need(len(self.focused)==1 and self.focused[0][0]==pkg,"无法从聚焦窗口确认本包")
            self.require_focus=True
        else:
            need(self.owners=={pkg},"界面树含其他窗口，请核对前台及遮挡")

    def choice(self,idx):
        n=self.nodes[idx]
        keys=n.keys()
        if not keys or n.private or not rect(n.attrs.get("bounds")):
            return None

        def found(key,parent=(),context=()):
            return Choice(key,parent,n.value("type"),n.text,n.value("desc"),context,n.value("id"))

        for key in keys:
            if len(self.index[key])==1:
                return found(key)
        for parent in n.parents:
            for scope_key in self.nodes[parent].keys():
                if len(self.index[scope_key])!=1:
                    continue
                for key in keys:
                    matches=[i for i in self.index[key] if parent in self.nodes[i].parents]
                    if len(matches)==1:
                        p=self.nodes[parent]
                        return found(key,scope_key,(p.value("type"),p.text,p.value("desc")))
        return None

    def read_changed_label(self,before,choice,field):
        """One post-action measurement. Never turn an accessibility node into an action selector."""
        fail="无法绑定同窗同一状态控件，保留前后图树，不重发动作"
        need(before.device==self.device=="hdc" and before.require_focus and self.require_focus and
             before.focused[0][:2]==self.focused[0][:2] and choice.key[0]==field and field in ("text","desc"),fail)
        old=before.resolve(choice,stable=True)
        win=old.attrs.get("hostWindowId")
        key=old.attrs.get("accessibilityId")
        need(old.value("type") in ("Text","Button") and isinstance(win,str) and isinstance(key,str)
             and re.fullmatch("[1-9][0-9]*",key) and re.fullmatch("[1-9][0-9]*",win),fail)

        def identity(layout):
            hits=[n for n in layout.nodes if n.window==layout.focused[0] and n.attrs.get("accessibilityId")==key]
            need(len(hits)==1 and layout.focused[0][1]==win,fail)
            node=hits[0]
            need(not node.private and node.attrs.get("hashcode")==win+":"+key and rect(node.attrs.get("bounds")),fail)
            path=[]
            for part in [node,*(layout.nodes[i] for i in node.parents)]:
                a=part.attrs
                need(part.window==layout.focused[0] and a.get("hostWindowId")==win and
                     a.get("hierarchy") and a.get("hashcode") and a.get("type"),fail)
                path.append(tuple(a.get(k) for k in ("hierarchy","hashcode","type","id","displayId","abilityName")))
            return node,path

        first,start=identity(before)
        last,end=identity(self)
        need(first is old and start==end and all(first.value(k)==last.value(k)
             for k in ("text","desc","id") if k!=field),fail)
        return last.value(field)

    def resolve(self,choice,*,action=False,stable=False):
        need(isinstance(choice,Choice),"首例没有可靠定位依据")
        hits=self.index.get(choice.key,[])
        if choice.parent:
            parents=self.index.get(choice.parent,[])
            need(len(parents)==1,"首例所属区域不再唯一")
            p=self.nodes[parents[0]]
            need(choice.context==(p.value("type"),p.text,p.value("desc")),"首例所属区域已变化")
            hits=[i for i in hits if parents[0] in self.nodes[i].parents]
        need(len(hits)==1,f"当前定位命中 {len(hits)} 项，须唯一")
        n=self.nodes[hits[0]]
        need(not self.require_focus or n.window==self.focused[0],"目标不属于当前聚焦窗口")
        need(not n.private and choice.kind==n.value("type") and choice.identifier==n.value("id"),
             "控件标识或类型已变，或字段敏感")
        if action or stable:
            need(choice.label==n.text and choice.description==n.value("desc"),"控件文字或描述已变，请重核目标")
            n.center()
        if action:
            need(n.enabled is True and n.value("clickable") is True,"目标未启用、不可点击或未知")
        return n


def sample(root,state,path):
    need(origin.canonical(path) and path.startswith("evidence/") and
         Path(path).suffix.lower() in (".xml",".json",".uitree"),"请给本单 evidence/ 内 XML 或 JSON 树")
    p,info=m.evidence_path(root,path,state)
    need(info.st_size<=LIMIT and not origin.capture_receipt(root,{},path),"需要原始界面树，非采集回执")
    origin.check(root,state,path,False)
    raw=p.read_bytes()
    key=hashlib.sha256(raw).hexdigest()
    need(key==m.evidence(root,path,state),"读树期间原件已变")
    layout=Layout(raw.decode("utf-8-sig"),state["pkg"])
    need(layout.nodes,"树中缺少本包可见节点")
    return layout,dict(source=path,sha256=key,case=scope(state),epoch=state["start"],
                       installed=(state.get("identity") or {}).get("sha"),version=1)


def catalog(root,state,path,match="",point=None):
    layout,record=sample(root,state,path)
    fingerprint=digest(record)[:16]
    can_bind=(state.get("identity") and not (state.get("closed") or state.get("halt"))
              and m.clock(state)[0]>0)
    if can_bind:
        folder=root/"review"/"targets"
        need(folder.resolve()==folder and not folder.is_symlink(),"定位索引路径异常")
        folder.mkdir(mode=0o700,exist_ok=True)
        dest=folder/(fingerprint+".json")
        need(not dest.is_symlink(),"定位索引异常")
        if dest.exists():
            need(dest.is_file() and dest.stat().st_size<8192 and m.read(dest)==record,"定位索引冲突")
        else:
            m.write(dest,record)
    choices=[]
    for idx,n in enumerate(layout.nodes):
        bounds=rect(n.attrs.get("bounds"))
        if not bounds or n.private or not n.keys():
            continue
        x,y,right,bottom=bounds
        if point and not (x<=point[0]<right and y<=point[1]<bottom):
            continue
        if match and not any(match in value for _,value in n.keys()):
            continue
        row=dict(bounds=bounds)
        for field in ("id","text","desc","clickable","enabled","checked","focused","selected","type"):
            v=n.value(field)
            if v is not None and v!="":
                row[field]=v[:128] if isinstance(v,str) else v
        selector=layout.choice(idx)
        if selector and can_bind:
            row.update(ref=f"e{fingerprint}.{idx}",by=selector.key[0])
            if selector.parent:
                row["within"]=list(selector.parent)
        else:
            row["reason"]="未绑定、已收尾或本树无法唯一识别"
        choices.append(row)
    return dict(device=layout.device,tree=path,targets=choices,
                hint="只列首例候选。核对页面、行、对象、遮挡和状态后选 ref，本次坐标不复用。")


class References:
    """A reference resolves only against its immutable first example from this job."""
    def __init__(self,root,state,device):
        self.root,self.state,self.device=root,state,device
        self.examples={}

    def get(self,ref):
        match=REF.fullmatch(ref) if isinstance(ref,str) else None
        need(match,"对象须用本单 targets 返回的 ref")
        prefix,index=match[1],int(match[2])
        if prefix not in self.examples:
            path=self.root/"review"/"targets"/(prefix+".json")
            need(path.resolve()==path and path.is_file() and path.stat().st_size<8192,"找不到本单首例")
            record=m.read(path)
            need(digest(record)[:16]==prefix,"首例索引已变")
            layout,check=sample(self.root,self.state,record["source"])
            need(check==record and layout.device==self.device,"本单、设备、安装件或首例原件已变")
            self.examples[prefix]=layout
        layout=self.examples[prefix]
        need(index<len(layout.nodes),"首例序号无效")
        choice=layout.choice(index)
        need(choice is not None,"首例无法唯一定位")
        return choice
