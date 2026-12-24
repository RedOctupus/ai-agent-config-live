"""Separate advisory storage. Lead commands only read it, never wait on its locks."""
from contextlib import contextmanager
import fcntl
import json
import os

import mobile_review as m
from review_objections import digest,scope

BOOKS={"routes","alerts","checks","samples","offers","expectations","requests","readings","audits","methods","exploration","supplements"}
MAX_BYTES=2*1024*1024


def home(root):
    a=root.parent/".mobile-support"/root.name
    m.need(root.is_absolute() and root.resolve()==root and root.name not in ("",".mobile-support") and
           a.resolve()==a and not a.is_symlink() and (not a.exists() or a.is_dir()),"支持目录异常")
    return a


def read(root,state,book):
    m.need(book in BOOKS,"未知支持记录")
    path=home(root)/(book+".json")
    m.need(not path.is_symlink(),"支持记录不能是链接")
    if not path.exists():
        return {}
    m.need(path.is_file() and path.stat().st_size<=MAX_BYTES,"支持记录大小异常")
    data=m.read(path)
    m.need(isinstance(data,dict) and data.get("kind")==book and data.get("case")==scope(state) and
           data.get("version")==1 and isinstance(data.get("rows"),dict)
           and data.pop("checksum",None)==digest(data),"支持记录不属于本单或校验失败")
    return data["rows"]


def active(root,state):
    m.need(not (m.user_controls(root) or m.manual_stop_pending(root) or state.get("closed") or
                state.get("halt") or state.get("gate_pending") or m.now()>=m.capture_end(state)),"本单停手，支持仅核对既有材料")


@contextmanager
def edit(root,state,book,*,live=False):
    m.need(book in BOOKS,"未知支持记录")
    folder=home(root)
    folder.mkdir(parents=True,mode=0o700,exist_ok=True)
    fd=os.open(home(root)/".support.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        current,_=m.snapshot(root)
        m.need(scope(current)==scope(state) and current["start"]==state["start"],"工作区已更换")
        if live:
            active(root,current)
        rows=read(root,current,book)
        old=digest(rows)
        yield rows
        if digest(rows)==old:
            return
        data=dict(kind=book,version=1,case=scope(current),rows=rows)
        data["checksum"]=digest(data)
        m.need(len(json.dumps(data,ensure_ascii=False,indent=1).encode())<=MAX_BYTES,"支持记录过大")
        if live:
            active(root,m.snapshot(root)[0])
        m.write(home(root)/(book+".json"),data)


def material(root,state,name):
    """A diagnostic may cite the assistant's samples. They can never become lead evidence."""
    if isinstance(name,str) and name.startswith("samples/"):
        a=home(root)
        path=a/name
        m.need(str(path.relative_to(a))==name and len(path.parts)>len(a.parts)+1 and
               path.resolve()==path and path.is_file() and 0<path.stat().st_size<=32*1024*1024 and
               state["start"]<=path.stat().st_mtime<=min(m.now()+1,m.capture_end(state)),
               "请使用本轮支持目录 samples/ 下的独立原件")
        return path,m.sha(path)
    return m.evidence_path(root,name,state)[0],m.evidence(root,name,state)
