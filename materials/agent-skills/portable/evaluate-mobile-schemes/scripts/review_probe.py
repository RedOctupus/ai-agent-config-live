"""One tree from a separately delegated test device. This endpoint never installs, launches or taps."""
import tempfile
from pathlib import Path

import mobile_review as m
import review_device as transport
import review_workspace as book
from review_objections import scope
from review_targets import LIMIT,Layout

need=m.need


def capture(root,state,device,serial,artifact):
    need(device in ("hdc","adb") and isinstance(serial,str) and serial.strip()==serial and serial
         and not serial.startswith("-") and not any(c.isspace() for c in serial)
         and serial!=state["serial"],"探索只可指定独立授权机位")
    need(artifact.is_file() and not artifact.is_symlink(),"须给独立机位使用的安装件路径")
    sha=m.sha(artifact)
    if state.get("flow"):
        from review_flow_support import Queue
        import review_flow_io as io
        assigned=Queue(root,state,{}).contact()
        need(assigned.get("assistantSerial")==serial,"先由主会话登记本单助手专用机位，禁止借机")
        version=io.load(root,state).epoch
    def guard():
        current,_=m.snapshot(root)
        need(scope(current)==scope(state) and current["start"]==state["start"],"本单授权工作区已变")
        book.active(root,current)
        if state.get("flow"):
            need(Queue(root,current,{}).contact()==assigned and io.load(root,current).epoch==version,
                 "探索授权或现场有变，先核实再取样")
            need(not current.get("identity") or current["identity"]["sha"]==sha,"安装件与主评绑定不符")
    guard()
    folder=book.home(root)/"samples"
    need(folder.resolve()==folder,"样本路径异常")
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    target=Path(tempfile.mkdtemp(prefix="probe-",dir=folder))/("tree.xml" if device=="adb" else "tree.json")
    dev=transport.Device(device,dict(state,serial=serial),guard)
    guard()
    dev.focus()
    dev.inspect(target)
    guard()
    name=str(target.relative_to(book.home(root)))
    p,proof=book.material(root,state,name)
    need(p.stat().st_size<=LIMIT,"独立机位树过大")
    tree=Layout(p.read_text(encoding="utf-8-sig"),state["pkg"])
    tree.foreground(state["pkg"])
    need(tree.device==device and m.sha(p)==proof,"样本不属于本平台或已变动")
    record=dict(serial=serial,device=device,sha=proof,artifact=sha,pkg=state["pkg"],start=state["start"],at=m.now())
    with book.edit(root,state,"samples",live=True) as rows:
        rows[name]=record
    return dict(file=name,nodes=len(tree.nodes),**record,
                hint="树已从独立机位取回，安装件摘要按指定文件计算，仍需人工核实送装、版本与前台。")


def validate(root,state,name,*,serial=None,device=None):
    record=book.read(root,state,"samples").get(name)
    if state.get("flow"):
        from review_flow_support import Queue
        need(record and Queue(root,state,{}).contact().get("assistantSerial")==record["serial"],
             "探索机位变更，须重新验证")
    need(record and record.get("serial") and record["serial"]!=state["serial"] and
         (serial is None or serial==record["serial"]) and (device is None or device==record["device"])
         and state.get("identity") and record["artifact"]==state["identity"]["sha"] and
         record["pkg"]==state["pkg"] and record["start"]==state["start"],
         "须用独立机位 probe 的本包样本，另核安装件与机位")
    path,sha=book.material(root,state,name)
    need(sha==record["sha"],"独立读树原件已变化")
    return path,sha
