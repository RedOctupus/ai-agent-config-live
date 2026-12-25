"""Local evidence identity checks. Verify managed receipts before pinning an original."""
import json
import os
from pathlib import Path
import re

from review_visual import MOVIES, STILLS

# Permission and chooser UI may legitimately be the entire foreground window.
SYSTEM_PANELS = {
    "com.android.permissioncontroller", "com.google.android.permissioncontroller",
    "com.android.packageinstaller", "com.google.android.packageinstaller",
    "com.ohos.permissionmanager", "com.huawei.permissionmanager",
    "com.ohos.permissionmanager.dialog", "com.android.intentresolver",
}


def canonical(name):
    return (isinstance(name,str) and str(Path(name))==name and ".." not in Path(name).parts
            and not Path(name).is_absolute())


def packages(path):
    if path.suffix.lower() not in {".json", ".xml", ".uitree"}:
        return set()
    with path.open("rb") as f:
        sample = f.read(2_000_000).decode(errors="ignore")
    return set(re.findall(r"""(?:bundleName|bundle_name|packageName|package)["\s]*[:=]\s*["']([^"']+)""",sample))


def gate_material(root, identity, name, digest):
    """A real installation log may document failure even before bind succeeds."""
    if not name.startswith("evidence/") or Path(name).name=="capture.json":
        return False
    ids = identity.get("files",{})
    record = identity.get("record",next(iter(ids),None))
    if digest in (identity.get("sha"),ids.get(record)):
        return False
    path = root/name
    if path.suffix.lower()==".json" and path.stat().st_size<=2_000_000:
        try:
            data = json.loads(path.read_bytes())
        except (ValueError,RecursionError):
            return True  # Raw output can be incomplete JSON.
        if (isinstance(data,dict) and "serial" in data and "pkg" in data
                and isinstance(data.get("identity"),dict) and "eval_sha" in data["identity"]):
            return False
    return True


def capture_receipt(root,row,name):
    """Recognise pinned and renamed capture receipts as diagnostics, not runtime behaviour."""
    if not name.startswith("evidence/"):
        return False
    original = row.get("receipts",{}).get(name,{}).get("original",name)
    path = root/name
    if Path(original).name=="capture.json" or path.name=="capture.json":
        return True
    if path.suffix.lower() in STILLS | MOVIES or path.stat().st_size>65536:
        return False
    raw = path.read_bytes().lstrip()
    if not raw.startswith(b"{") or b'"status"' not in raw:
        return False
    try:
        data = json.loads(raw)
    except (ValueError,RecursionError):
        return False
    return (isinstance(data,dict) and "serial" in data and "pkg" in data
            and data.get("status") in ("待回看","待核图","已停止","采集失败","录制中","已发起设备录屏","准备中")
            and any(key in data for key in ("stopped","ready","video","image","tree","device")))


def remember(state, saved, binding):
    """Pin source identity even if an attempt is rejected or the row is later replaced."""
    if not binding or not saved.startswith("evidence/snapshots/"):
        return
    index = state.setdefault("snapshot_receipts",{})
    if index.setdefault(saved,binding)!=binding:
        # Identical bytes from unrelated captures share storage, not provenance.
        index[saved] = None


def receipt(root, state, name, previous=None):
    """Only persisted bindings are trusted. Re-submitting a pin must check its capture too."""
    from mobile_review import read, need, sha
    index = state.get("snapshot_receipts",{})
    if previous is None and name in index:
        previous = index[name]
        need(previous,"相同快照来自多次采集，请按受管原件路径提交")
    original = previous["original"] if previous else name
    need(canonical(original) and original.startswith("evidence/"),"采集回执路径异常")
    src = root/original
    path = src.with_name("capture.json")
    managed = path.parent.name.startswith(("shot-","clip-"))
    if not previous and not path.is_symlink() and not path.exists():
        need(not (managed and src.stem in ("layout","screen","window","native")),"受管采集缺少回执")
        return None
    need(path.resolve()==path and path.is_file(),"采集回执缺失或路径异常")
    digest = sha(path)
    data = read(path,digest)
    need(isinstance(data,dict),"采集回执无效")
    if "scope" in data:
        from review_objections import scope
        need(data["scope"]==scope(state),"采集回执不属于本轮")
    need(data.get("serial",None if managed else state["serial"])==state["serial"],"采集回执 serial 与本轮机位冲突")
    need(data.get("pkg",None if managed else state["pkg"])==state["pkg"],"采集回执 pkg 与本轮包名冲突")
    if previous:
        need(digest==previous["sha256"],"采集回执已变化")
    if managed and src!=path:
        from review_dedicated import MODE,permitted
        if data.get("mode")==MODE:
            need(permitted(data) and data.get("subject_sha")==state.get("identity",{}).get("sha") and
                 data.get("scope") and state.get("workflow_release") in ("3.2.0","3.3.1"),
                 "专机录制范围、安装件或设备凭据不符")
        elif state.get("workflow_release")=="3.3.1" and "task" in data and data.get("device")=="adb":
            need(data.get("mode")=="single-task" and data.get("single_task") is True and
                 type(data["task"]) is int and data["task"]>0 and data.get("scope") and
                 data.get("subject_sha")==state.get("identity",{}).get("sha"),
                 "单应用采集任务、授权范围或安装件有变化")
        elif state.get("workflow_release") in ("3.2.0","3.3.1") and (
                data.get("device")=="hdc" or data.get("mode")=="harmony-window"):
            need(data.get("device")=="hdc" and data.get("mode")=="harmony-window" and
                 data.get("single_task") is True and
                 all(type(data.get(k)) is int and data[k]>0 for k in ("window","window_pid")),
                 "鸿蒙原件未确认本次指定窗口和进程")
        ext = src.suffix.lower()
        kind = "image" if ext in STILLS else "video" if ext in MOVIES else "tree" if ext in {".json",".xml",".uitree"} else None
        if kind:
            status = "待回看" if kind=="video" else "待核图"
            # Only the final worker event confirms a complete recording.
            fallback = None if kind=="video" and state.get("audit_version",0)>=3 else status
            need(not data.get("stopped") and data.get("ready",True) is True and
                 data.get("status",fallback)==status,"采集停止、失败或未完成，残留文件不得作为成功画面")
            need(data.get(kind)==original,"采集回执未关联此原件")
    return dict(original=original,sha256=digest)


def check(root, state, name, gate, external=None, previous=None):
    from mobile_review import need, evidence_path, proof_hash
    from tier3_review import SYSTEM, detail
    path,info = evidence_path(root,name,state)
    bound = state.get("identity") or {}
    if not gate:
        excluded = bound.get("files",{})
        forbidden = list(excluded.values()) + [bound.get("sha")]
        for identifier in excluded:
            if name==identifier or os.path.samestat(info,(root/identifier).stat()):
                raise ValueError("身份材料不可充当业务证据")
        need(proof_hash(path,info.st_size,info.st_mtime_ns,info.st_ctime_ns) not in forbidden,
             "安装件或身份材料副本不可充当业务证据")
    if not name.startswith("evidence/"):
        return None
    binding = receipt(root,state,name,previous)
    seen = packages(path)
    if seen and state["pkg"] not in seen and seen - SYSTEM - SYSTEM_PANELS:
        need(detail(external),"UI 树仅发现其他应用，核实前台。合法跨应用动作请用 external 按文件说明")
    return binding
