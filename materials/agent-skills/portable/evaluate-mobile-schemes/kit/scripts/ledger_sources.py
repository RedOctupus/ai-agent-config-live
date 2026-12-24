"""Read only receipts and source fingerprints. Never run a submitted tool or open a user inbox."""
from collections import Counter
import json
import math
from pathlib import Path
import re
import sys

import reuse_audit as audit

sys.path.insert(0, str(audit.SKILL))
try:
    from review_signals import digest, scope, read as read_signals
finally:
    sys.path.pop(0)


DATA_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError,
               OverflowError, RuntimeError)
METHODS = ("locate", "transition", "ime", "snapshot")
OPS = {"ensure", "only", "tap", "input", "swipe", "drag", "read"}
OUTCOMES = {"sent", "already", "prepared", "adjusted", "observed", "read",
            "interrupted", "mismatch", "blocked"}
PART = re.compile(r"part-[a-z0-9_]{8}")
MEDIA = re.compile(r"(clip|shot)-[a-z0-9_]{8}")
SCRIPT_DIRS = ("scripts", "tools", "work")
EXCLUDE = audit.SKIP | {"review", "experience", "task", "solution", "artifacts", "src-release", "avd", "emu-data",
                        "objections", "user-feedback", "gradle", "dist", "outputs", "cache"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def regular(p, limit):
    """All roots are canonical. Never follow a link out of the run or open a special file."""
    require(p.resolve() == p and not p.is_symlink() and p.is_file(), "文件缺失或路径异常")
    info = p.stat()
    require(info.st_nlink == 1 and info.st_size <= limit, "文件过大或有其他硬链接")
    return p


def read_file(p, limit=8 * 1024 * 1024):
    return regular(p, limit).read_bytes()


def directory(p):
    require(not p.is_symlink() and p.resolve() == p and p.is_dir(), "目录缺失或路径异常")
    return p


def relative(name):
    p = Path(name)
    require(isinstance(name, str) and name and str(p) == name and not p.is_absolute() and
            p.parts and not any(v.startswith(".") or "objection" in v.lower() or
                                any(not c.isprintable() for c in v) for v in p.parts), "非规范路径")
    return p


def state_of(root):
    directory(root)
    review = directory(root / "review")
    raw = read_file(review / "state.json", 64 * 1024 * 1024)
    require(audit.sha(raw) == read_file(review / "state.sha256", 256).decode().strip(),
            "本轮摘要不符")
    state = json.loads(raw)
    require(state["root"] == str(root), "本轮目录不符")
    return state, scope(state)


def report_rows(root, state):
    # Project the allowlist only. Free-form tool names, payloads and resolutions stay in the run.
    p = root / "review/tool-reports.json"
    if p.exists() or p.is_symlink():
        regular(p, 16 * 1024 * 1024)
    rows = []
    for entry in read_signals(root, state):
        details = entry["details"]
        tool = details.get("tool")
        item = dict(ref=entry["ref"], kind=entry["kind"], handled=bool(entry.get("resolution")))
        if entry["kind"] == "检查异常" and tool in METHODS + ("segment",):
            item["tool"] = tool
            if re.fullmatch("[0-9a-f]{64}", str(details.get("version"))):
                item["version"] = details["version"]
        if entry["kind"] == "命令异常":
            item["tool"] = "run"
        rows.append(item)
    return rows


def within(state, at):
    windows = state.get("windows", []) + [[state["start"], state["deadline"]]]
    return (any(a <= at <= b for a, b in windows) and
            not any(a < at < b for a, b in state.get("closed_intervals", [])) and
            at <= (state.get("closed_at") or state["deadline"]))


def segment(root, state, path):
    """Count log facts only. A receipt is neither a verified business result nor an evidence review."""
    key = path.stem
    require(PART.fullmatch(key), "分段编号异常")
    data = json.loads(read_file(path))
    signed = data.pop("checksum")
    require(digest(data) == signed and data["part"] == key and
            data["scope"] == digest([scope(state), (state.get("identity") or {}).get("sha")]),
            "分段身份或校验不符")
    log = f"evidence/{key}/events.jsonl"
    require(data["log"] == log and within(state, data["started"]), "分段路径或时间不符")
    raw = read_file(root / log, 32 * 1024 * 1024)
    require(audit.sha(raw) == data["files"][log], "动作日志摘要不符")
    counts, commands, ops, outcomes = Counter(), Counter(), Counter(), Counter()
    gaps = []
    methods = {}
    for i, line in enumerate(raw.splitlines(), 1):
        row = json.loads(line)
        op, result = row.get("op"), row["outcome"]
        require(row["line"] == i and row["ids"] and set(row["ids"]) <= set(data["ids"]) and
                result in OUTCOMES and (op in OPS or (op is None and result in ("interrupted", "blocked"))),
                "分段行与回执不符")
        outcomes[result] += 1
        # Only the version, dispatch and observed condition survive into the ledger.
        # Method names, selectors and assertion text are specific to the product.
        if "method" in row:
            method = row["method"]
            version = method["version"]
            require(re.fullmatch("[a-f0-9]{16}", version) and
                    data.get("pinned_methods", {}).get(method["name"]) == version,
                    "方法与本段固定版本不符")
            observed = method.get("matched")
            require(observed is None or type(observed) is bool, "方法回读值异常")
            case = methods.setdefault(version, dict(selected=0, sent=0, matched=0, missed=0))
            case["selected"] += 1
            case["sent"] += int(row.get("sent") is not None)
            case["matched"] += int(observed is True)
            case["missed"] += int(observed is False)
        if op:
            ops[op] += 1
        if row.get("sent") is not None:
            command = row["command"]
            require(command in ("tap", "input", "swipe", "drag") and
                    command == ("tap" if op in ("only", "ensure") else op), "发令类型异常")
            commands[command] += 1
            if "gap_ms" in row:
                gaps.append(row["gap_ms"])
        elif row.get("requested") is not None:
            counts["uncertain"] += 1
    profile = data["profile"]
    seconds = round(data["ended"] - data["started"], 3)
    require(outcomes and 0 <= seconds < math.inf and profile["elapsed_s"] == seconds and
            profile["actions_by_type"] == dict(commands) and data["sent"] == sum(commands.values())
            and profile["largest_gap_ms"] == max(gaps, default=None), "分段计数不符")
    return dict(seconds=seconds, sent=data["sent"], commands=dict(commands), ops=dict(ops),
                outcomes=dict(outcomes), uncertain=counts["uncertain"], checksum=signed,
                **({"methods":methods} if methods else {}))


def capture(root, state, folder):
    rec = json.loads(read_file(folder / "capture.json"))
    require(rec["serial"] == state["serial"] and rec["pkg"] == state["pkg"] and
            within(state, rec["started"]), "采集身份或时间异常")
    photo = folder.name.startswith("shot-")
    status = rec["status"]
    if status in ("采集失败", "已停止"):
        return "failed" if status == "采集失败" else "interrupted"
    field, ready = ("image", "待核图") if photo else ("video", "待回看")
    require(status == ready, "无有效采集终态")
    target = root / relative(rec[field])
    require(target.parent == folder and regular(target, 2**40).stat().st_size, "无本段媒体文件")
    if photo:
        return "shot"
    if "single_task" in rec:
        # Projection has its own scoped receipt. Count the file, never infer what it proves.
        window = (rec.get("device") == "hdc" and rec.get("mode") == "harmony-window" and
                  all(type(rec.get(k)) is int and rec[k] > 0 for k in ("window", "window_pid")))
        require(rec["single_task"] is True and (window or rec["device"] == "adb") and rec["scope"] == scope(state)
                and rec["capture_relative"] == str((folder / "capture.json").relative_to(root))
                and rec["ready"] is True and rec["decoded"] is True and rec["audio"] is False
                and type(rec["frames"]) is int and rec["frames"] > 0
                and type(rec["duration"]) in (int, float) and math.isfinite(rec["duration"])
                and rec["duration"] > 0 and rec["ended"] >= rec["started"]
                and target.name == "record.mp4", "单应用录屏回执不完整")
        return "clip"
    if "连拍" in rec.get("mode", "") or "burst" in target.name:
        return "burst"
    if rec.get("mode") in ("原生录屏", "ScreenCaptureKit 单窗口"):
        return "clip"
    raise ValueError("采集模式未知")


def operations(root, state, warnings):
    result = {}
    parts = root / "review/segments"
    if parts.exists() or parts.is_symlink():
        for p in sorted(directory(parts).glob("part-*.json")):
            try:
                result[p.stem] = segment(root, state, p)
            except DATA_ERRORS:
                warnings.append("分段回执待核 " + p.name)
    media = Counter()
    evidence = root / "evidence"
    if evidence.exists() or evidence.is_symlink():
        for d in sorted(directory(evidence).iterdir()):
            if MEDIA.fullmatch(d.name):
                try:
                    media[capture(root, state, directory(d))] += 1
                except DATA_ERRORS:
                    warnings.append("采集回执待核 " + d.name)
    rows = [r for r in state.get("runs", []) if not (r.get("handoff") or r.get("human_stop"))]
    failed = [r for r in rows if r["exit"]]
    require(all(type(r["seconds"]) in (int, float) and 0 <= r["seconds"] < math.inf for r in rows),
            "命令时间异常")
    managed = dict(count=len(rows), failed=len(failed),
                   failed_s=round(sum(r["seconds"] for r in failed), 3))
    return dict(segments=result, media=dict(media), managed=managed)


def sources(root, extra, warnings, *, evidence=True):
    """Only known hand-in folders, immediate evidence scripts and explicit extra paths."""
    def visit(p, descend):
        name = str(p.relative_to(root))
        if p.is_symlink():
            warnings.append("跳过链接 " + name)
        elif p.is_dir() and descend:
            for child in sorted(directory(p).iterdir()):
                if child.name.startswith(".") or child.name in EXCLUDE or "objection" in child.name.lower():
                    continue
                yield from visit(child, True)
        elif p.suffix.lower() in audit.SCRIPT and p.is_file():
            relative(name)
            yield p
    for n in SCRIPT_DIRS:
        p = root / n
        if p.exists() or p.is_symlink():
            yield from visit(p, True)
    for folder in ([root, root / "evidence"] if evidence else [root]):
        if folder.exists():
            for p in sorted(directory(folder).iterdir()):
                if p.suffix.lower() in audit.SCRIPT and not p.name.startswith("."):
                    yield from visit(p, False)
    for name in extra:
        rel = relative(name)
        require(not set(rel.parts) & (EXCLUDE - {"evidence"}) and
                (rel.parts[0] != "evidence" or len(rel.parts) >= 2), "仅接受本单交回的脚本或目录")
        p = root / rel
        if not p.exists():
            warnings.append("补充脚本缺失 " + name)
        else:
            require(p.resolve() == p and (p.is_dir() or p.suffix.lower() in audit.SCRIPT),
                    "补充路径不是本单脚本")
            yield from visit(p, True)


def fingerprints(paths, label, old, warnings):
    values = {}
    for p in sorted(set(paths)):
        key = label(p)
        try:
            raw = read_file(p, 2_000_000)
            hit = old.get(key)
            info = hit if hit and hit["sha256"] == audit.sha(raw) else audit.describe(p, raw)
            values[key] = info
            if info.get("warning"):
                warnings.append(info["warning"] + " " + key)
        except DATA_ERRORS:
            warnings.append("脚本未解析 " + key)
    return values


def support_root(root):
    return root.parent / ".mobile-support" / root.name


def support_files(root, state, prior, warnings):
    """Only tool sources and redacted route versions. Never index assistant samples or opinions."""
    if not state.get("workflow_release") or not (state.get("closed") or state.get("halt")):
        return {}
    folder = support_root(root)
    if not folder.is_symlink() and not folder.exists():
        return {}
    try:
        directory(folder)
        routes = folder / "routes.json"
        if routes.exists() or routes.is_symlink():
            raw = json.loads(read_file(routes, 2 * 1024 * 1024))
            check = raw.pop("checksum")
            require(digest(raw) == check and raw["case"] == scope(state) and
                    raw["kind"] == "routes" and raw["version"] == 1, "本单方法归属待核")
            versions = []
            for name, route in raw["rows"].items():
                body = dict(route)
                version = body.pop("version")
                require(digest(body)[:16] == version and body["rule"]["name"] == name and
                        body["scope"] == raw["case"] and body["start"] == state["start"] and
                        body["rule"]["artifact"] == state["identity"]["sha"], "本包方法版本待核")
                versions.append(version)
        else:
            versions = []
        paths = [p for p in sources(folder, (), warnings, evidence=False) if within(state,p.stat().st_mtime)]
        scripts = fingerprints(paths, lambda p: str(p.relative_to(folder)), prior.get("scripts", {}), warnings)
        return dict(scripts=scripts, versions=sorted(versions)) if scripts or versions else {}
    except DATA_ERRORS:
        warnings.append("后台助手工具路径、方法或轮次待核，未归入本单")
        return {}


def job(root, state, prior, extra=()):
    reports = report_rows(root, state)
    if not (state.get("closed") or state.get("halt")):
        # During a live round only update dispositions. No walk of scripts or media.
        return dict(prior, reports=reports, final=False)
    warnings = []
    paths = sorted(set(prior.get("extra", [])) | set(extra))
    scripts = fingerprints(sources(root, paths, warnings), lambda p: str(p.relative_to(root)),
                           prior.get("scripts", {}), warnings)
    improvements = root / "experience/EVAL-IMPROVEMENTS.md"
    experience = None
    if improvements.exists() or improvements.is_symlink():
        try:
            experience = audit.sha(read_file(improvements))
        except DATA_ERRORS:
            warnings.append("本单经验路径异常")
    data = operations(root, state, warnings)
    support = support_files(root, state, prior.get("support", {}), warnings)
    if support:
        data["support"] = support
    return dict(final=True, extra=paths, scripts=scripts, experience=experience, reports=reports,
                warnings=warnings, **data)


def library(project, old):
    warnings = []
    def label(p):
        if p.parent == audit.SKILL:
            return "skill/" + p.name
        return str(p.relative_to(project))
    entries = fingerprints(audit.default_libraries(project, audit.SKILL), label, old.get("files", {}), warnings)
    # Verify the installed file against the release receipts. No dynamic import of candidate code.
    checks = {}
    try:
        proof = json.loads(read_file(audit.SKILL / "review_methods.json"))
        require(proof["verified"] == sorted(METHODS) and
                proof["sha256"] == entries["skill/review_methods.py"]["sha256"], "实现已变")
        for method in METHODS:
            counts = proof["replay"][method]
            require(all(type(counts[k]) is int and counts[k] > 0 for k in ("observed", "needs_review")),
                    "回放计数不完整")
            checks[method] = [counts["observed"], counts["needs_review"]]
    except DATA_ERRORS:
        checks.clear()
        warnings.append("只读方法缺少有效的版本或验证回执，暂停沿用原验证")
    return dict(files=entries, checks=checks, warnings=warnings)
