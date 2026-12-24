"""Per-review discussion. No access to device operations or grading writes."""
import base64
import fcntl
import hashlib
import json
import os
import re
import tempfile
import time

MAX_IMAGE = 8 * 1024 * 1024
MAX_BODY = (MAX_IMAGE * 4 // 3) + 32768
FILE = "objections.json"
IMAGE = re.compile(r"([a-f0-9]{64})\.(png|jpg)")
REF = re.compile(r"[a-f0-9]{24}")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def scope(state):
    # A continuation shares the original inbox, a fresh review does not.
    first = state["windows"][0][0] if state.get("windows") else state["start"]
    return digest([state["root"], state["model"], state["serial"], state["pkg"], state["rubric_sha"], first])


def revision(state, rid):
    return digest([state.get("items", {}).get(rid),
                   [v for v in state.get("feedback", []) if v["id"] == rid]])


def note(value):
    check(isinstance(value, str) and 1 <= len(value.strip()) <= 2000
          and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value),
          "请填写 1 到 2000 字的实际情况。")
    return value.strip()


def read(root, state):
    path = root/"review"/FILE
    check(path.resolve() == path and not path.is_symlink(), "反证记录路径异常")
    if not path.exists():
        return []
    check(path.is_file(), "反证记录文件异常")
    data = json.loads(path.read_bytes())
    check(isinstance(data, dict) and data.get("scope") == scope(state), "反证记录与本轮不符")
    entries = data["entries"]
    check(isinstance(entries, list), "反证记录格式异常")
    for e in entries:
        check(isinstance(e, dict) and REF.fullmatch(e["ref"]) and isinstance(e["id"], str)
              and note(e["note"]) and e["at"] and (not e.get("image") or IMAGE.fullmatch(e["image"]))
              and (not e.get("reply") or (note(e["reply"]) and e["answered_at"])), "反证记录须核对")
        check(isinstance(e.get("findings", []), list) and all(
            isinstance(f, dict) and note(f["note"]) and f["at"] for f in e.get("findings", [])),
            "核查意见须核对")
    check(len({e["ref"] for e in entries}) == len(entries), "反证编号冲突")
    return entries


def image_path(root, name):
    check(IMAGE.fullmatch(name), "无效截图")
    path = root/"review"/"objections"/name
    check(path.resolve() == path and not path.is_symlink(), "截图路径异常")
    return path


def verified_image(root, name):
    path = image_path(root, name)
    check(path.is_file() and path.stat().st_size <= MAX_IMAGE, "反证截图缺失或异常")
    raw = path.read_bytes()
    check(hashlib.sha256(raw).hexdigest() == name.split(".")[0], "反证截图已变化")
    return raw


def image(value):
    if value is None:
        return None, None
    check(isinstance(value, str) and len(value) <= MAX_BODY, "请选用不超过 8 MB 的 PNG 或 JPEG 截图。")
    header, _, data = value.partition(",")
    check(header in ("data:image/png;base64", "data:image/jpeg;base64"), "只支持 PNG 或 JPEG 截图。")
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise ValueError("无法读取截图，请重新选择。")
    ext = "png" if header == "data:image/png;base64" else "jpg"
    ok = (raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and raw.endswith(b"IEND\xaeB\x60\x82")
          if ext == "png" else raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"))
    check(ok and 32 <= len(raw) <= MAX_IMAGE, "请选用有效的 PNG 或 JPEG 截图，最大 8 MB。")
    return hashlib.sha256(raw).hexdigest() + "." + ext, raw


def save_image(root, name, raw):
    path = image_path(root, name)
    path.parent.mkdir(exist_ok=True, mode=0o700)
    if path.exists():
        verified_image(root, name)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(raw)
        tmp.flush()
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            verified_image(root, name)


def public(entry):
    return {k:v for k,v in entry.items() if k in {
        "id","ref","at","initial_tier","revision","note","image","reply","answered_at","answered_by"}}


def version(state, entry):
    return digest([scope(state),revision(state,entry["id"]),entry])


def change(root, *, rid, ref, message, submission=None, session=None, finding=False, seen=None):
    """Single writer for discussion only. Long run commands use a different lock."""
    from mobile_review import snapshot, write, stamp, FORMAT
    check(isinstance(rid, str) and isinstance(ref, str) and REF.fullmatch(ref), "请核对题号和反证编号。")
    message = note(message)
    adding = submission is not None
    if adding:
        filename, raw = image(submission.get("image"))
    folder = root/"review"
    check(folder.resolve() == folder and folder.is_dir(), "本轮工作区无效。")
    fd = os.open(folder/".objections.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state, specs = snapshot(root)
        check(state["format"] == FORMAT and state.get("workflow") == "2.11" and rid in specs,
              "请核对本轮和量表题号。")
        key = scope(state)
        entries = read(root, state)
        found = next((e for e in entries if e["ref"] == ref), None)
        now = stamp(time.time())
        if adding:
            check(session == key, "工作区已更换，请重新打开本轮视件。")
            if found:
                check(found["id"] == rid and found["note"] == message and found.get("image") == filename,
                      "相同编号已有不同内容，请刷新后核对。")
                return public(found)
            check(not state.get("halt"), "硬门槛已停手，请查看停手通知。")
            check(submission.get("revision") == revision(state, rid),
                  "本题记录已变化。请刷新并对照最新判档，草稿已保留。")
            entry = dict(id=rid, ref=ref, note=message, at=now,
                         initial_tier=state["items"].get(rid, {}).get("tier"),
                         revision=submission["revision"])
            if filename:
                save_image(root, filename, raw)
                entry["image"] = filename
            entries.append(entry)
        else:
            check(found and found["id"] == rid, "未找到本题的反证编号。")
            entry = found
            if finding:
                check(not entry.get("reply"), "助手已回复，请直接报告新增差异，不覆盖原记录。")
                findings = entry.setdefault("findings", [])
                if any(f["note"] == message for f in findings):
                    return entry
                findings.append(dict(note=message, at=now))
            else:
                if entry.get("reply"):
                    check(entry["reply"] == message, "已有回复，请先核对原记录。")
                    return entry
                check(seen == version(state,entry), "本题记录或核查意见有变化，助手请重新查收后再回复。")
                entry.update(reply=message, answered_at=now, answered_by="助手")
        write(folder/FILE, dict(scope=key, entries=entries))
    return public(entry) if adding else entry


def submit(root, session, payload):
    check(isinstance(payload, dict) and set(payload) in ({"id","ref","revision","note"},
                                                        {"id","ref","revision","note","image"}),
          "仅支持逐题反馈和可选截图。")
    return change(root, rid=payload["id"], ref=payload["ref"], message=payload["note"],
                  submission=payload, session=session)


def inbox(root, state, *, local=False, desk=False, refs=None, rid=None):
    entries = read(root, state)
    if not local:
        return [public(e) for e in entries]
    # Capture the requested set once. Re-reading specific refs must not pull new submissions.
    if refs is not None:
        selected = set(refs)
        check(selected and all(REF.fullmatch(r) for r in selected), "请使用本批的反证编号。")
        entries = [e for e in entries if e["ref"] in selected and (not rid or e["id"]==rid)]
        check(len(entries)==len(selected), "本单或本题中未找到指定编号。")
    else:
        check(desk, "执行方仅核对助手交办的反证编号。")
        entries = [e for e in entries if not e.get("reply") and (not rid or e["id"]==rid)]
    for entry in entries:
        if desk:
            entry["seen"] = version(state,entry)
        if "image" in entry and local:
            try:
                verified_image(root, entry["image"])
                entry["screenshot"] = str(image_path(root, entry["image"]))
            except (OSError, ValueError):
                entry["warning"] = "反证截图缺失或变化，请核实原件。"
    return entries
