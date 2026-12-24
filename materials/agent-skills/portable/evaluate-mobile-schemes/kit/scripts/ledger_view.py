"""Aggregate observed activity separately from source hints and assistant-reviewed incidents."""
from collections import Counter, defaultdict
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
from urllib.parse import quote

NAMES = dict(locate="控件定位", transition="前后状态核对", ime="键盘边界", snapshot="持久化快照",
             capture="截图与录屏", input="输入与回读", selection="初始勾选与选项准备", gesture="手势",
             race="时序与竞态", segment="分段执行", run="受管命令")
REVIEW = ("误报", "失效", "环境限制", "证据错位")


def jobs(data):
    return [job for job in sorted(data["runs"].values(), key=lambda v: v["path"])
            if not job.get("superseded") and job["path"] not in data["problems"]]


def scripts(data):
    for job in jobs(data):
        if job["final"]:
            for p, info in sorted(job["scripts"].items()):
                yield job["path"], p, info
            for p, info in sorted(job.get("support", {}).get("scripts", {}).items()):
                yield job["path"], ".mobile-support/" + p, info


def source_name(run, path):
    if path.startswith(".mobile-support/"):
        root = Path(run)
        return str(root.parent / ".mobile-support" / root.name / path.split("/", 1)[1])
    return run + "/" + path


def material(job):
    """Only case discovery changes reopen screening. Counts do not approve methods."""
    support = job.get("support", {})
    extra = {}
    if support:
        extra["support"] = {p: d["sha256"] for p, d in support["scripts"].items()}
        extra["versions"] = support["versions"]
    return dict(path=job["path"], scripts={p: d["sha256"] for p, d in job["scripts"].items()},
                experience=job["experience"], reports={r["ref"]: r["handled"] for r in job["reports"]},
                segments={k: v["checksum"] for k, v in job["segments"].items()},
                capture_failures=job["media"].get("failed", 0), failures=job["managed"]["failed"], **extra)


def pending(data):
    records = {}
    for uid, j in sorted(data["runs"].items()):
        if not j["final"] or j.get("superseded") or j["path"] in data["problems"]:
            continue
        new, old = material(j), j.get("screened", {})
        if new == old:
            continue
        def changed(field):
            previous = old.get(field, {})
            current = new.get(field, {})
            return sorted(k for k in set(current) | set(previous) if current.get(k) != previous.get(k))
        token = sha256(json.dumps([uid, new], sort_keys=True).encode()).hexdigest()
        records[token] = dict(path=j["path"], scripts=changed("scripts"), reports=changed("reports"),
                              support=changed("support"),versions=sorted(set(new.get("versions", [])) ^
                                                                        set(old.get("versions", []))),
                              segments=changed("segments"), experience=new["experience"] != old.get("experience"),
                              failures=new["failures"], capture_failures=new["capture_failures"],
                              warnings=j["warnings"])
    return records


def matches(data):
    exact, shapes = defaultdict(list), defaultdict(list)
    def add(side, path, obj):
        exact[obj["sha256"]].append([side, path])
        for sig, where in obj["functions"]:
            shapes[sig].append([side, path + "#" + where])
    for path, obj in sorted(data["library"].get("files", {}).items()):
        add("library", path, obj)
    for job, path, obj in scripts(data):
        add("returned", source_name(job, path), obj)
    def overlap(index):
        return [v for _, v in sorted(index.items()) if len(v) >= 2 and any(k == "returned" for k, p in v)]
    return dict(exact=overlap(exact), similar=overlap(shapes))


def detail(data, stats, name):
    group = stats["methods"][name]
    candidates = [source_name(run, p) for run, p, item in scripts(data) if name in item["hints"]]
    library = [p for p, item in data["library"].get("files", {}).items() if name in item["hints"]]
    cases = {k: v[-1] for k, v in data["cases"].items() if v[-1]["method"] == name}
    return dict(method=name, summary=group, sources=candidates, library=library, cases=cases,
                stale={k: v for k, v in data["stale"].items() if k in cases})


def summarize(data):
    current = jobs(data)
    finals = [x for x in current if x["final"]]
    cases = {cid: v[-1] for cid, v in data["cases"].items() if cid not in data.get("stale", {})}
    collected = list(scripts(data))
    index = matches(data)
    warnings = [path + " · " + msg for path, msg in sorted(data["problems"].items())]
    warnings += data["library"].get("warnings", [])
    warnings += [case + " · " + "、".join(fields) + "待核" for case, fields in sorted(data.get("stale", {}).items())]
    warnings += [j["path"] + " · " + w for j in finals for w in j["warnings"]]
    reports = [r for job in current for r in job["reports"]]
    media, commands, actions, outcomes = Counter(), Counter(), Counter(), Counter()
    parts = [p for job in finals for p in job["segments"].values()]
    support = Counter()
    for j in finals:
        media.update(j["media"])
        support["scripts"] += len(j.get("support", {}).get("scripts", {}))
        support["available"] += len(j.get("support", {}).get("versions", []))
    for part in parts:
        for calls in part.get("methods", {}).values():
            support.update(calls)
        commands.update(part["commands"])
        actions.update(part["ops"])
        outcomes.update(part["outcomes"])
    methods = {}
    for name, title in NAMES.items():
        src = [(run, info["sha256"]) for run, path, info in collected if name in info["hints"]]
        group = [r for r in cases.values() if r["method"] == name]
        rework = [r for r in group if r.get("rework")]
        measured = [r["seconds"] for r in rework if "seconds" in r]
        methods[name] = dict(title=title, products=len({str(Path(p).parent) for p, _ in src}),
                             scripts=len(src), distinct=len({h for _, h in src}),
                             reports=sum(r.get("tool") == name for r in reports),
                             mistakes=sum(r["kind"] == "误报" for r in group),
                             incidents=sum(r["kind"] in REVIEW for r in group),
                             rework_cases=len(rework), timed_cases=len(measured),
                             rework_s=round(sum(measured), 3) if measured else None,
                             replay=data["library"].get("checks", {}).get(name))
    return dict(runs=len(finals), products=len({str(Path(j["path"]).parent) for j in finals}),
                scripts=len(collected), distinct=len({info["sha256"] for _, _, info in collected}),
                duplicates=len(index["exact"]), similar_functions=len(index["similar"]),
                support=dict(support),
                unclassified=[source_name(r, p) for r, p, info in collected if not info["hints"]],
                media=dict(media), managed=sum(j["managed"]["count"] for j in finals),
                failed=sum(j["managed"]["failed"] for j in finals),
                failed_s=round(sum(j["managed"]["failed_s"] for j in finals), 3),
                segments=None if not parts else dict(count=len(parts), commands=dict(commands),
                    seconds=round(sum(p["seconds"] for p in parts), 3), ops=dict(actions),
                    outcomes=dict(outcomes), uncertain=sum(p["uncertain"] for p in parts)),
                reports=len(reports), open_reports=sum(not r["handled"] for r in reports), unscreened=len(pending(data)),
                cases=len(cases), methods=methods, warnings=warnings)


def clean(value):
    s = escape(str(value), quote=False)
    for char in "\\|\x60[]()*_":
        s = s.replace(char, "\\" + char)
    return " ".join(s.splitlines())


def link(label, path):
    return "[" + clean(label) + "](" + quote(str(path), safe="/-._~") + ")"


def render(data, stats, project, locate):
    annex = project / "docs/memory/annex"
    current = jobs(data)
    stale = data["stale"]
    methods = stats["methods"]
    valid = {cid: rows[-1] for cid, rows in data["cases"].items() if cid not in stale}
    rework = [c for c in valid.values() if c.get("rework")]
    open_cases = [c for c in valid.values() if c["status"] in ("待核", "候选", "限用")]
    # Use durable project-relative links. Installed skill files are outside the repository.
    def ptr(c, path, label):
        p = locate(project, c["run"], path)
        return link(label, os.path.relpath(p, annex) if p.is_relative_to(project) else p)
    lines = ["# 移动端测评工具台账", "",
             "助手在交稿同步和处理回报时维护。主评无需填表。这里的旧单记录只用于改进工具，不能作为下一份产物的判档依据。", "",
             f"已收 {stats['runs']} 轮，涉及 {stats['products']} 个产物目录。核实 {len(valid)} 条维护记录，"
             f"其中 {len(rework)} 条有返工证据，{len(open_cases)} 条为待核、候选或限用。"
             f"各单工具回报共 {stats['reports']} 条，未处置 {stats['open_reports']} 条。", ""]
    if stats["warnings"]:
        lines += ["## 同步与复验提醒", ""]
        lines += ["- " + clean(w) for w in stats["warnings"][:20]]
        if len(stats["warnings"]) > 20:
            lines += ["- 另有 " + str(len(stats["warnings"]) - 20) + " 条，完整清单见只读查询。"]
        lines += [""]
    lines += ["## 需要助手跟进", ""]
    follow = []
    for item in sorted(pending(data).values(), key=lambda r: r["path"]):
        follow.append(f"- **新材料待筛选** · {clean(item['path'])} · 脚本变化 {len(item['scripts'])} 份，"
                      f"助手脚本变化 {len(item['support'])} 份，本包方法变化 {len(item['versions'])} 版，"
                      f"回报变化 {len(item['reports'])} 条，分段变化 {len(item['segments'])} 段。")
    for cid, versions in sorted(data["cases"].items()):
        c = versions[-1]
        if cid in stale:
            follow.append(f"- **重新核实** · {NAMES[c['method']]} · {clean(cid)} · {'、'.join(stale[cid])}有变化。")
        elif c["status"] in ("待核", "候选", "限用"):
            follow.append(f"- **{c['status']}** · {NAMES[c['method']]} · {clean(c['action'])}")
    for job in current:
        for rep in job["reports"]:
            if not rep["handled"]:
                follow.append(f"- **待处置** · {clean(job['path'])} · {rep['kind']} · {rep['ref']}，从本单工具收件箱核对。")
    lines += follow or ["当前没有待筛材料、待核、候选、限用或未处置回报。"]
    lines += ["", "## 能力与返工", "",
              "按明确返工案例数、涉及产物数排列。脚本列来自源码特征，一份可涉及多种能力。"
              "涉及产物按本轮目录的上级目录去重。脚本命中只用于找相似实现。"
              "异常回报和复盘案例可能指向同一事件，不能相加。", "",
              "| 能力 | 产物 | 脚本 / 不同内容 | 工具回报 | 核实偏差 / 其中误报 | 已证返工 | 有计时的返工 |",
              "| --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for m in sorted(methods.values(), key=lambda x: (-x["rework_cases"], -x["products"], x["title"])):
        timing = f"{m['timed_cases']} 条共 {m['rework_s']} 秒" if m["timed_cases"] else "未知"
        lines.append(f"| {m['title']} | {m['products']} | {m['scripts']} / {m['distinct']} | {m['reports']} | "
                     f"{m['incidents']} / {m['mistakes']} | {m['rework_cases']} | {timing} |")
    lines += ["", f"共 {stats['scripts']} 份源码，按内容去重后 {stats['distinct']} 份。"
              f"与交回脚本或已有库内容相同 {stats['duplicates']} 组，Python 函数结构相似 {stats['similar_functions']} 组。"
              f"{len(stats['unclassified'])} 份没有命中特征。相似关系供助手核对，不自动合并或执行。", ""]

    support = stats["support"]
    if any(support.values()):
        lines += [f"其中后台助手脚本 {support.get('scripts',0)} 份。收尾时本包保留方法 {support.get('available',0)} 版。"
                  f"实际选择 {support.get('selected',0)} 次，发令 {support.get('sent',0)} 次，"
                  f"回读条件命中 {support.get('matched',0)} 次，未命中 {support.get('missed',0)} 次。"
                  "按分段日志逐动作计数，撤回的方法仍保留先前调用。条件命中仍需核实业务效果。", ""]
    lines += ["## 已有方法与版本", "",
              "下表只列安装版本与验证摘要匹配的只读方法。两列数字分别为隔离回放中条件吻合、按预期提示复核的次数。新包仍需首例校准。", ""]
    lines += ["| 方法 | 条件吻合 | 提示复核 |", "| --- | ---: | ---: |"]
    for k, counts in sorted(data["library"].get("checks", {}).items()):
        lines.append(f"| {NAMES[k]} | {counts[0]} | {counts[1]} |")
    if not data["library"].get("checks"):
        lines.append("| 无可核版本，等待验证 | — | — |")
    lines += ["", "## 维护记录与反例", "",
              "同一事件的修订只计最后一版。限用和停用针对记录中的具体做法。标为已回归只说明所列样例通过。"
              "出处、工具代码或测试内容变化时暂停沿用该结论。", ""]
    rows = sorted(data["cases"].items(), key=lambda x: (x[0] not in stale, not x[1][-1].get("rework"), x[0]))
    for cid, versions in rows:
        c = versions[-1]
        state = "待复验" if cid in stale else c["status"]
        details = [c["kind"], state]
        if c.get("rework"):
            details.append("返工" + (f" {c['seconds']} 秒" if "seconds" in c else "，耗时未知"))
        if len(versions) > 1:
            details.append(f"已修订 {len(versions) - 1} 次")
        lines += [f"### {NAMES[c['method']]} · {' · '.join(details)}", "",
                  f"{clean(c['finding'])}{clean(c['action'])}", ""]
        pointers = []
        for key, mark in (("evidence", "出处"), ("regression", "回归"), ("code", "实现")):
            for name in sorted(c[key]):
                p = Path(name)
                label = p.name if p.name not in ("layout.xml", "capture.json") else p.parent.name
                pointers.append(ptr(c, name, mark + " " + label))
        lines += [" · ".join([clean(Path(c["run"]).parent), clean(cid)] + pointers), ""]
    if not rows:
        lines += ["尚无助手核实的案例。", ""]
    lines += ["## 实际执行记录", "",
              "采集列只核本轮机位、包名、授权时间段、终态与非空文件。三列依次为设备截图、连续视频和连拍合成。"
              "这里只统计回执，不代表原件已目验或每题证据齐全。未留回执用「—」。", "",
              "| 本轮与复盘 | 脚本 | 截图 / 连续 / 连拍 | 采集失败 / 中断 | 受管命令 / 非零退出 | 分段 |",
              "| --- | ---: | --- | --- | --- | ---: |"]
    for j in current:
        path = j["path"]
        label = link(path, "../../../" + path + "/")
        if not j["final"]:
            lines.append(f"| {label} | 在评 | — | — | — | — |")
            continue
        if j["experience"]:
            label += " · " + link("经验", "../../../" + path + "/experience/EVAL-IMPROVEMENTS.md")
        m = j["media"]
        images = " / ".join(str(m.get(k, 0)) for k in ("shot", "clip", "burst")) if m else "—"
        failures = f"{m.get('failed', 0)} / {m.get('interrupted', 0)}" if m else "—"
        managed = f"{j['managed']['count']} / {j['managed']['failed']}" if j["managed"]["count"] else "—"
        scripts_column = str(len(j["scripts"]))
        supplied = len(j.get("support", {}).get("scripts", {}))
        if supplied:
            scripts_column += f" + 助手 {supplied}"
        lines.append(f"| {label} | {scripts_column} | {images} | {failures} | {managed} | {len(j['segments']) or '—'} |")
    lines += ["", f"受管命令 {stats['managed']} 次，非零退出 {stats['failed']} 次，非零退出的命令合计运行 {stats['failed_s']} 秒。"
              "接管或人工停手中断已排除。失败运行、等待和实际返工分别核算。", ""]
    seg = stats["segments"]
    if seg:
        counts = lambda d: "、".join(f"{k} {n}" for k, n in sorted(d.items())) or "无"
        lines += [f"可核分段 {seg['count']} 段，累计 {seg['seconds']} 秒。发令回执共 {sum(seg['commands'].values())} 条，"
                  f"另有 {seg['uncertain']} 条发出请求但无返回。", "",
                  "- 动作类型与发令数　" + counts(seg["commands"]),
                  "- 步骤记录行　" + counts(seg["ops"]),
                  "- 行结果　" + counts(seg["outcomes"]), ""]
    else:
        lines += ["未见可核的分段回执。旧单的分段次数、手操比例与节省时长未知。", ""]
    lines += ["只读检查成功时没有统一的逐次回执。不能用脚本、回放或报错数推算总调用量、正确率或节省时间。",
              "", "[维护流程](../FLOW.md#工具台账与维护) · [只读查询与回归说明](VERIFY-20261218-tool-ledger.md)"]
    return "\n".join(lines) + "\n"
