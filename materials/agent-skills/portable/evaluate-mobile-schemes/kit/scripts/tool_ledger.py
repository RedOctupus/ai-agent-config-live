"""Assistant-only cross-run tool ledger. The command never starts a test or edits a run."""
import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

import ledger_sources as src
from ledger_sources import audit, digest, require
import ledger_view as view

PROJECT = audit.BASE
ANNEX = Path("docs/memory/annex")
STORE = ANNEX / "_raw/tool-ledger/index.json"
PAGE = ANNEX / "TOOL-LEDGER.md"
KINDS = ("重复实现", "误报", "失效", "环境限制", "证据错位", "适配", "验证")
ACTIONS = ("待核", "候选", "限用", "合并", "停用", "已回归")
FORMAT = 1


def load(project):
    p = project / STORE
    if not p.exists() and not p.is_symlink():
        require(not (project / PAGE).exists(), "台账数据缺失，保留既有页面，须从备份恢复")
        return dict(format=FORMAT, runs={}, cases={}, library={}, problems={})
    data = json.loads(src.read_file(p, 128 * 1024 * 1024))
    require(data.pop("checksum") == digest(data) and data["format"] == FORMAT and
            all(isinstance(data[k], dict) for k in ("runs", "cases", "library", "problems")),
            "工具台账格式或摘要不符，保留原文件")
    return data


def atomic(p, payload):
    require(p.resolve() == p and not p.is_symlink(), "台账输出路径异常")
    if p.is_file() and src.read_file(p, 128 * 1024 * 1024) == payload:
        return
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)


def record_path(project, run, name):
    """A note can refer to one job, an assistant replay or installed implementation. No arbitrary paths."""
    path = src.relative(name)
    if path.parts[0] == "skill" and len(path.parts) == 2 and path.suffix in (".py", ".json"):
        return audit.SKILL / path.name
    if path.parts[0] == "annex" and len(path.parts) > 1:
        require(path.parts[1] == "_raw" or path.name.startswith(("NOTE-", "VERIFY-")),
                "只支持验证记录或复盘")
        require(path.parts[1:2] != ("_raw",) or len(path.parts) >= 4 and path.parts[2] != "tool-ledger",
                "不可引用台账自身")
        return project / ANNEX / Path(*path.parts[1:])
    if path.parts[0] == "support" and len(path.parts)>1:
        member = Path(*path.parts[1:])
        require(str(member) == "routes.json" or
                (member.suffix.lower() in audit.SCRIPT and
                 (len(member.parts)==1 or member.parts[0] in src.SCRIPT_DIRS) and
                 not set(member.parts) & src.EXCLUDE), "只支持本单助手工具或方法清单")
        return src.support_root(project / src.relative(run)) / member
    require(path.parts[0] in ("evidence", "experience", *src.SCRIPT_DIRS) or
            (len(path.parts) == 1 and path.suffix in audit.SCRIPT), "只支持本单原件、脚本或经验")
    return project / src.relative(run) / path


def proof_sha(p):
    # Pin a log/receipt instead of repeatedly hashing large video files on the handoff path.
    src.regular(p, 32 * 1024 * 1024)
    h = hashlib.sha256()
    with p.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def add_case(project, data, item):
    """Keep corrections as revisions. Only the latest revision contributes to a count."""
    needed = {"id", "run", "method", "kind", "status", "finding", "action", "evidence"}
    optional = {"regression", "code", "ref", "rework", "seconds", "replaces"}
    require(isinstance(item, dict) and needed <= item.keys() <= needed | optional, "维护条目字段不完整或多余")
    row = dict(item)
    case_id = row.pop("id")
    previous = row.pop("replaces", None)
    require(re.fullmatch(r"[a-z][a-z0-9-]{2,79}", case_id) and row["method"] in view.NAMES and
            row["status"] in ACTIONS and row["kind"] in KINDS, "维护编号、能力、处置或分类错误")
    for key in ("finding", "action"):
        s = row[key]
        require(isinstance(s, str) and 0 < len(s.strip()) <= 320 and s.isprintable(), "简述处置与依据，限单行")
    require(row.get("rework") is None or type(row["rework"]) is bool, "返工标注须为布尔值")
    if "seconds" in row:
        n = row["seconds"]
        require(row.get("rework") is True and type(n) in (int, float) and 0 < n < math.inf,
                "仅为明确归因的返工记录实耗秒数")
    root = project / src.relative(row["run"])
    _, key = src.state_of(root)
    job = data["runs"].get(key)
    require(job and job["path"] == row["run"] and row["run"] not in data["problems"], "请先同步对应本单")
    row["scope"] = key
    if "ref" in row:
        require(any(r["ref"] == row["ref"] for r in job["reports"]), "回报编号不属于本单")
    for field in ("evidence", "regression", "code"):
        names = row.get(field, [])
        require(isinstance(names, list) and len(set(names)) == len(names), "出处须为不重复的文件路径列表")
        if field == "evidence":
            require(names and any(not s.startswith(("annex/", "skill/")) for s in names), "至少一份本单出处")
            for name in names:
                if name.startswith("support/"):
                    support = job.get("support", {})
                    source = name.split("/",1)[1]
                    require((source=="routes.json" and support.get("versions")) or
                            source in support.get("scripts", {}), "请先同步本轮助手工具")
        if field == "regression":
            require(all(s.startswith(("annex/", "skill/test_")) for s in names), "回归须对应助手验证记录或测试")
        if field == "code":
            require(all(s.startswith("skill/") for s in names), "实现版本只绑定已安装工具")
        row[field] = {s: proof_sha(record_path(project, row["run"], s)) for s in names}
    if row["status"] == "已回归":
        require(row["regression"] and row["code"], "已回归须有相应测试和实现版本")
    versions = data["cases"].setdefault(case_id, [])
    if versions:
        if versions[-1] == row:
            return
        require(versions[-1]["scope"] == key and previous == digest(versions[-1]),
                "同编号已有记录，先看当前版本，再用 replaces 校正")
    for k, old in data["cases"].items():
        if k == case_id or old[-1]["scope"] != key:
            continue
        require(old[-1] != row and ("ref" not in row or old[-1].get("ref") != row["ref"]),
                "同一回报或事件已有维护条目，请修订原编号")
    versions.append(row)


def check_cases(project, data):
    stale = {}
    cached, identities = {}, {}
    for cid, versions in data["cases"].items():
        row = versions[-1]
        job = data["runs"][row["scope"]]
        changed = []
        if row["run"] not in identities:
            try:
                identities[row["run"]] = src.state_of(project / src.relative(row["run"]))[1]
            except src.DATA_ERRORS:
                identities[row["run"]] = None
        if (row["run"] in data["problems"] or job.get("superseded")
                or identities[row["run"]] != row["scope"]):
            changed.append("本轮身份或来源")
        if "ref" in row and not any(r["ref"] == row["ref"] for r in job["reports"]):
            changed.append("工具回报")
        if any(p.startswith("support/") and not (
                (p=="support/routes.json" and job.get("support",{}).get("versions")) or
                p.split("/",1)[1] in job.get("support",{}).get("scripts",{})) for p in row["evidence"]):
            changed.append("助手工具归属")
        for field, name in (("code", "工具版本"), ("regression", "回归依据"), ("evidence", "本单出处")):
            for path, expected in row[field].items():
                try:
                    p = record_path(project, row["run"], path)
                    if p not in cached:
                        cached[p] = proof_sha(p)
                    valid = cached[p] == expected
                except src.DATA_ERRORS:
                    valid = False
                if not valid:
                    changed.append(name)
                    break
        if changed:
            stale[cid] = changed
    return stale


def collect(project, data, root, extra):
    require(root != project and root.is_relative_to(project) and root.resolve() == root, "目录须在本项目内")
    name = str(src.relative(str(root.relative_to(project))))
    try:
        state, key = src.state_of(root)
        if extra:
            require(state.get("closed") or state.get("halt"), "收尾后再补充脚本")
        prior = data["runs"].get(key, {})
        current = src.job(root, state, prior, extra)
        if "screened" in prior:
            current["screened"] = prior["screened"]
        latest, latest_key = src.state_of(root)
        require(latest_key == key and latest == state, "同步期间工作区更换")
        for uid, old in data["runs"].items():
            if uid != key and old["path"] == name:
                old["superseded"] = True
        current.pop("superseded", None)
        data["runs"][key] = dict(current, path=name)
        data["problems"].pop(name, None)
    except src.DATA_ERRORS as exc:
        # Do not replace a last good observation with fabricated zeroes, or expose arbitrary error text.
        data["problems"][name] = "工作区、回报或补充路径不完整，保留上次快照待核"
        if extra:
            raise ValueError("请检查交回范围和补充脚本路径") from exc


def screen(project, data, tokens):
    """Acknowledge reviewed receipts only. Don't acknowledge modified or unknown material."""
    pending = view.pending(data)
    require(set(tokens) <= pending.keys(), "材料已筛选或已变，请重新查待筛清单")
    for token in set(tokens):
        collect(project, data, project / pending[token]["path"], ())
    fresh = view.pending(data)
    require(set(tokens) <= fresh.keys(), "本单内容已变，先同步再筛选")
    verified = {fresh[t]["path"] for t in tokens}
    for job in data["runs"].values():
        if job["path"] in verified and not job.get("superseded"):
            require(not job["warnings"], "先核实本单的同步警告")
            job["screened"] = view.material(job)


def update(project, roots=(), extra=(), cases=(), screened=()):
    project = project.resolve()
    directory = src.directory(project / ANNEX)
    for name in ("_raw", "tool-ledger"):
        directory = directory / name
        directory.mkdir(exist_ok=True)
        src.directory(directory)
    require(not extra or len(roots) == 1, "补充脚本时只同步一单")
    fd = os.open(directory / "write.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load(project)
        for root in sorted(set(roots)):
            collect(project, data, root, extra)
        if screened:
            screen(project, data, screened)
        data["library"] = src.library(project, data["library"])
        for item in cases:
            add_case(project, data, item)
        data["stale"] = check_cases(project, data)
        stats = view.summarize(data)
        page = view.render(data, stats, project, record_path)
        encoded = json.dumps(dict(data, checksum=digest(data)), ensure_ascii=False,
                             sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        payload = encoded.encode()
        prior = directory / "previous.json"
        if (project / STORE).exists():
            original = src.read_file(project / STORE, 128 * 1024 * 1024)
            if original != payload or not prior.exists():
                atomic(prior, original)
        else:
            atomic(prior, payload)
        atomic(project / STORE, payload)
        atomic(project / PAGE, page.encode())
        return stats


def main(argv=None, project=PROJECT):
    ap = argparse.ArgumentParser(description="助手工具台账。仅收件和维护，不执行交回脚本。")
    cmd = ap.add_subparsers(dest="action", required=True)
    sync = cmd.add_parser("sync", help="按实际轮次接收一份或多份本单材料")
    sync.add_argument("runs", nargs="+", type=Path)
    sync.add_argument("--scripts", action="append", default=[], help="额外交回的本单相对路径，可重复")
    cmd.add_parser("refresh", help="复核在用工具版本、案例出处并重建阅读页")
    cmd.add_parser("record", help="助手从标准输入登记核实后的维护条目，可传一组 JSON")
    done = cmd.add_parser("screen", help="仅登记助手已筛过的材料，不消除回报或采纳脚本")
    done.add_argument("tokens", nargs="+", help="show --pending 列出的材料摘要")
    show = cmd.add_parser("show", help="只读查询。按功能看来源、现有实现、待核与处置")
    show.add_argument("--method", choices=list(view.NAMES))
    show.add_argument("--case", help="查一条处置记录和历次修订")
    show.add_argument("--matches", action="store_true", help="展开内容一致与函数形状相近项")
    show.add_argument("--pending", action="store_true", help="只列首次或变化的交回材料和筛选摘要")
    args = ap.parse_args(argv)
    try:
        if args.action == "show":
            data = load(project)
            data["stale"] = check_cases(project, data)
            if data["library"]:
                data["library"] = src.library(project, data["library"])
            stats = view.summarize(data)
            if args.case:
                versions = data["cases"][args.case]
                result = dict(revisions=versions, revision=digest(versions[-1]), stale=data["stale"].get(args.case, []))
            elif args.method:
                result = view.detail(data, stats, args.method)
            elif args.matches:
                result = view.matches(data)
            elif args.pending:
                result = view.pending(data)
            else:
                result = stats
        else:
            cases = json.load(sys.stdin) if args.action == "record" else []
            roots = [project / p for p in getattr(args, "runs", [])]
            result = update(project, roots, getattr(args, "scripts", []),
                            cases if isinstance(cases, list) else [cases], getattr(args, "tokens", ()))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("warnings") else 0
    except src.DATA_ERRORS as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
