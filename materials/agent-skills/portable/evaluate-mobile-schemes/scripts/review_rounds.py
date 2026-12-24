"""Count declared operations, then test whether their evidence separates those operations."""
from collections import defaultdict
from decimal import Decimal
import re
import unicodedata

DASH = r"(?:--?>|→|to|[-‐‑‒–—−~～至到]|\.{2})"
LINE = re.compile(r"(?:(?:行|lines?|l)(\d+)(?:行?(?:" + DASH +
                  r"|:)(?:第|行|lines?|l)?(\d+))?行?|(?:第)?(\d+)(?:行?" +
                  DASH + r"(?:第)?(\d+))?行)")
TIME = r"((?:\d+:){0,2}\d+(?:[.,]\d+)?|(?:\d+时)?\d+分\d+(?:\.\d+)?)(毫秒|ms|秒|s)?"
SPAN = re.compile(TIME + DASH + TIME)
VIDEO = {".mp4",".mov",".webm",".mkv",".avi",".m4v",".3gp"}
TEXT = {".log",".txt",".jsonl",".ndjson",".trace",".csv",".tsv",".out"}


def require(ok, message):
    if not ok:
        raise ValueError("三档复查 · " + message)


def count(plan, outcome, checks):
    """Structural checks also used by the status and read-only progress views."""
    if outcome not in ("通过","推断"):
        return
    runs = defaultdict(set)
    targets = plan.get("targets",[])
    required = plan["rounds"] if outcome=="通过" else 1
    for check in checks:
        require(isinstance(check,dict),"每个观察点须为一条记录")
        ident = check.get("round",None if required>1 else 1)
        require(type(ident) is int and ident>0,"多轮实测为每条 check 写正整数 round，同一轮的多份原件用同一编号")
        target = check.get("target","") if targets else ""
        require(not targets or target in targets,"target 需指定 " + "、".join(targets))
        runs[target].add(ident)
    needed = plan.get("min_targets",len(targets) or 1)
    require(len(runs)>=needed, f"不同对象不足 {len(runs)}/{needed}。按实际触发的分支分别登记 target")
    for target,ids in runs.items():
        require(len(ids)>=required, f"{target}有效轮次不足 {len(ids)}/{required}。可先记进行中，确认反例无需凑轮")


def seconds(value, unit):
    clock = ":" in value or "分" in value
    require(not clock or unit not in ("毫秒","ms"),"时间码不能同时使用毫秒单位")
    fields = value.replace(",",".").replace("时",":").replace("分",":").split(":")
    require(len(value)<24 and all(Decimal(x)<60 for x in fields[1:]),"秒段格式无效")
    result = Decimal(0)
    for field in fields:
        result = result*60 + Decimal(field)
    return result/1000 if unit in ("毫秒","ms") else result


def span(path, text):
    """Only a complete, typed locator can divide one source into distinct events."""
    s = unicodedata.normalize("NFKC",text).lower()
    if len(s)>128 or re.search(r"\d\s+\d",s):
        return None
    s = re.sub(r"\s+","",s)
    if path.suffix.lower() in VIDEO:
        match = SPAN.fullmatch(s)
        if not match:
            return None
        a,b,c,d = match.groups()
        lo,hi = seconds(a,b or d),seconds(c,d or b)
        require(lo<hi,"秒段起止顺序无效")
        return ("time",lo,hi)
    match = LINE.fullmatch(s)
    if not match:
        return None
    a,b,c,d = match.groups()
    lo,hi = int(a or c),int(b or d or a or c)
    require(0 < lo <= hi,"行号范围无效")
    with path.open("rb") as f:
        require(any(i==hi for i,_ in enumerate(f,1)),"行号超出原件")
    return ("line",lo,hi)


def separate(a,b):
    if not a or not b or a[0]!=b[0]:
        return False
    if a[0]=="time":
        return a[2]<=b[1] or b[2]<=a[1]
    return a[2]<b[1] or b[2]<a[1]


def shared_log(a,b):
    """Detect snapshots of the same append-only log, even under different names."""
    if not ({a.suffix.lower(),b.suffix.lower()} & TEXT or
            ("snapshots" in a.parts and "snapshots" in b.parts and
             a.suffix.lower() not in VIDEO and b.suffix.lower() not in VIDEO)):
        return False
    short,long = sorted((a,b),key=lambda p:p.stat().st_size)
    if short.stat().st_size==long.stat().st_size:
        return False
    with short.open("rb") as before, long.open("rb") as after:
        while True:
            chunk = before.read(65536)
            if not chunk:
                return True
            if after.read(len(chunk))!=chunk:
                return False


def validate(root, plan, outcome, checks, hashes, stills):
    """After count() has checked round and target coverage, test reused material."""
    if outcome not in ("通过","推断") or len(checks)<2:
        return
    previous,related,intervals = [],{},{}
    def position(name,at):
        key = name,at
        if key not in intervals:
            intervals[key] = None if name in stills else span(root/name,at)
        return intervals[key]

    branch = plan.get("min_targets",1)>1
    if not branch and (outcome=="推断" or plan["rounds"]==1):
        return
    for check in checks:
        name = check["file"]
        path = root/name
        target = check.get("target","") if plan.get("targets") else ""
        run = (target,check.get("round",1))
        at = check["at"]
        for other,other_at,prior in previous:
            if run==prior or (run[0]!=prior[0] and not branch):
                continue
            key = tuple(sorted((name,other)))
            if key not in related:
                related[key] = hashes[name]==hashes[other] or shared_log(path,root/other)
            if related[key]:
                require(separate(position(name,at),position(other,other_at)),
                        "不同轮次或失败出口复用了同一画面、重叠区间或无法区分的原件。共用日志给出不重叠行号，视频给出独立秒段")
        previous.append((name,at,run))


def repeated_order(record):
    """Local event numbers may start at one in every run. Flag for review, never count them."""
    seen = {}
    for check in record.get("checks",[]):
        if isinstance(check,dict) and check.get("order") and check.get("round"):
            key = (check.get("target",""),tuple(check["order"]))
            if seen.setdefault(key,check["round"]) != check["round"]:
                return True
    return False
