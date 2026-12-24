"""Turn a reviewed, same-run sequence into local source. This module never executes it."""
from pathlib import Path
import re
import shlex
import tempfile

import mobile_review as m
import review_bundle as bundle
import review_effects as effects
import review_guidance as guide
import review_segment as segment
import review_steps as steps
import review_targets as targets
import review_workspace as book
from review_objections import digest

need = m.need
RISKS = ("仅发令","重复数据","对象错位","旧状态","异步未稳","覆盖原件","仅见提示")


def eligible(root, state, specs, rid):
    segment.guard(root, state)
    m.clock(state)
    need(state.get("workflow") == "2.11" and state.get("batch_checks") and state.get("identity"),
         "批量操作仅用于已绑定安装件的新版日常单")
    need(rid in specs and not m.hard(specs[rid]) and not state.get("gate_pending") and
         not m.unmet_gates(state, specs, root=root), "批量操作需要通过硬门槛的本单业务题")


def binding(state, rid):
    return digest([segment.bound(state), state["start"], rid])


def proposal(state, specs, rid, quote, checks, risk):
    need(state.get("batch_checks") and state.get("identity") and rid in specs and not m.hard(specs[rid]),
         "仅限本单已绑定安装件的业务题")
    need(guide.excerpt(specs[rid], quote) and risk in RISKS, "请给本题原文和待排除的误判风险")
    effects.parse(checks)
    return dict(binding=binding(state, rid), quote=quote, checks=checks, risk=risk)


def suggest(root, state, specs, args):
    rid = args.id
    if args.remove:
        need(rid in specs and not (args.quote or args.check or args.risk), "撤回只给题号")
    else:
        item = proposal(state, specs, rid, args.quote, args.check, args.risk)
    with book.edit(root, state, "expectations", live=True) as entries:
        need(binding(m.snapshot(root)[0], rid) == binding(state, rid), "本单安装状态已变")
        if args.remove:
            entries.pop(rid, None)
        else:
            entries[rid] = item
    return dict(id=rid, removed=args.remove, advisory=True)


def hints(root, state, specs, ids):
    """Read-only, optional per-case proposals. Never infer a result from an assistant observation."""
    if (not state.get("batch_checks") or not state.get("identity") or state.get("closed") or state.get("halt")
            or m.user_controls(root) or m.manual_stop_pending(root)):
        return {}
    try:
        data = book.read(root, state, "expectations")
        out = {}
        for rid in ids:
            if rid not in data:
                continue
            row = data[rid]
            checked = proposal(state, specs, rid, row["quote"], row["checks"], row["risk"])
            need(checked == row, "建议绑定对象已变")
            out[rid] = dict(quote=row["quote"], risk=row["risk"], checks=row["checks"],
                            command="repeat --id "+rid, confirm=True)
        return {"suggested_checks":out} if out else {}
    except guide.INVALID:
        return {"check_warning":"检查建议已变或不可用，按本题原文和本包首例核实。"}


def arguments(parser):
    parser.add_argument("--id", required=True)
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--part", action="append", help="首例分段号，按执行顺序重复给出")
    src.add_argument("--last", type=int, help="同题最近 N 段，默认最新一段")
    src.add_argument("--blank", choices=("adb","hdc"), help="兼容存量流程，v3 请用 act 或 segment 做首例")
    parser.add_argument("--check", action="append", help=effects.HELP)
    parser.add_argument("--cap", type=int, help="计数上限，边界单次核对，须同时核 latest")
    parser.add_argument("--times", type=int, help="重复次数。需更换输入时改用 --values")
    parser.add_argument("--values", nargs="+", help="每次输入。长列表可填到生成的脚本中")


def recent(root, rid, size):
    need(type(size) is int and 1 <= size <= 32, "--last 为 1 到 32")
    folder = root/"review"/"segments"
    need(folder.resolve()==folder, "分段索引路径异常")
    keys = []
    # Do not silently step past a failed or incomplete action on this item.
    for p in sorted(folder.glob("part-*.json"), key=lambda x:x.lstat().st_mtime_ns, reverse=True):
        need(not p.is_symlink() and p.is_file() and p.stat().st_size <= 8388608, "分段索引异常")
        if rid in m.read(p)["ids"]:
            keys.append(p.stem)
            if len(keys) == size:
                return keys[::-1]
    raise ValueError("本题完整首例不足。先核已有分段，指定 --part 或用 act、segment 校准缺少的动作")


def example(root, state, specs, rid, parts):
    need(isinstance(parts,list) and 1<=len(parts)<=32 and len(set(parts))==len(parts), "给 1 到 32 个不同分段")
    device, first, last, end = None, None, None, 0
    config = dict(steps=[])
    actions, clip, sent = [], False, 0
    versions = {}
    for key in parts:
        found = bundle.load_part(root, state, key, [rid])
        need(found, "分段不属于本题")
        row, events = found
        if state.get("flow"):
            from review_flow_io import load
            need(row.get("epoch")==load(root,state).epoch,"该首例现场已失效，重新校准")
        sample = row.get("example")
        need(sample and events and not row.get("remaining") and not row.get("issues") and
             not row.get("interrupted") and row["started"]>=end and row["started"]>=state["start"] and
             row["ended"]<=m.now() and device in (None,row["device"]),
             "首例需为本轮同平台、按顺序、完整无异常的单轮分段。先核缺口，不要重演")
        device, end = row["device"], row["ended"]
        sent += sum(bool(e.get("sent")) for e in events)
        versions[key] = digest(row)
        refs, plan = steps.validate(root, state, specs, device, row["ids"], sample)
        need(len(plan)==row["steps"] and {e["step"] for e in events}==set(range(1,len(plan)+1)),
             "首例缺本题动作，不能跨题拼接")
        first = first or events[0]["before"]
        last = events[-1]["after"]
        if sample.get("max_gap_ms"):
            need(len(parts)==1, "限时连续动作单独使用本段，条件不清时保留录像并求助")
            config["max_gap_ms"] = sample["max_gap_ms"]
        if sample.get("before_shot"):
            need(key==parts[0], "段中要求起始图，请分段保留")
            config["before_shot"] = True
        clip = clip or bool(row.get("clip"))
        for step in plan:
            need(rid in step["ids"] and not step.get("independent"), "不能自动重用其他题或忽略差异的步骤")
            if "event" in step:
                need(guide.excerpt(specs[rid], step["event"]), "动作标签不在本题原文")
            op = step["op"]
            target = step[op]
            keys = target if isinstance(target,list) else [target]
            actions.append(dict(op=op, targets=[list(refs[r].key) for r in keys]))
            config["steps"].append({k:v for k,v in step.items() if k not in ("ids","op","cycle")})
    need(sent>0, "首例只有读取或本来就满足的准备条件，请包含实际发令")
    steps.validate(root, state, specs, device, [rid], config)
    before = targets.sample(root,state,first)[0]
    after = targets.sample(root,state,last)[0]
    for layout in (before,after):
        layout.foreground(state["pkg"])
    return device, config, actions, versions, clip, before, after


def parameterize(config):
    inputs = [s for s in config["steps"] if "input" in s]
    if inputs:
        need(len(inputs)==1, "多处输入无法推断变量。缩小首例范围，优先复用已核实的分段")
        target = inputs[0]
        # Only follow an explicit test of this same input. Other labels may equal the old value by chance.
        seen = False
        for step in config["steps"]:
            for kind in ("require", "expect"):
                if kind=="expect" and step is target:
                    seen = True
                if seen:
                    for expr in step.get(kind,[]):
                        if expr == [target["input"],"text",target["value"]]:
                            expr[2] = "$input"
        target["value"] = "$input"
    return bool(inputs)


def verify_cycle(config, rules, baseline, refs):
    """A complete, checked segment proves the intermediate states. Endpoints alone cannot."""
    for op, ident, field, _ in rules:
        if op!="cycle":
            continue
        need(refs and len(config["steps"])>=2,"往返需同一对象上至少两次有前提和预期的实测动作")
        start=current=baseline[ident+"@"+field]
        for step in config["steps"]:
            def values(kind):
                return [v for ref,f,v in step.get(kind,[])
                        if f==field and refs.get(ref).key==("id",ident)]
            end=values("expect")
            need(("tap" in step or "swipe" in step or "drag" in step) and
                 values("require")==[current] and len(end)==1 and end[0]!=current,
                 "往返的每步须用同一唯一标识逐一核实前提和不同的结果")
            current=end[0]
        need(current==start,"最后一步须回到本轮起点")


def trial(before, after, checks, cap, config, *, refs=None):
    """Explain what the selected checks would have seen on the existing first example."""
    if not checks:
        return {}
    inputs = [row["value"] for row in config["steps"] if "input" in row]
    try:
        rules = effects.parse(checks,cap)
        one = effects.observe(before,rules)
        two = effects.observe(after,rules)
        batch = inputs or [None]
        effects.ready(rules,one,batch,cap)
        verify_cycle(config,rules,one,refs)
        gaps = effects.compare(rules,one,two,batch,cap,verified_steps=True)
        return dict(matched=not gaps,before=one,after=two,gaps=gaps)
    except guide.INVALID as exc:
        return dict(matched=False,reason=str(exc)[:240])


def source(device, rid, scope, versions, config, checks, values, cap, clip, actions):
    # Only trusted static text and Python literals. Never insert UI text in a comment.
    lines = [
        '"""本轮候选。核动作、对象和实际结果后用回执中的 run 命令启动。"""',
        "import os, sys",
        "if 'MOBILE_REVIEW_SCRIPTS' not in os.environ:",
        "    raise SystemExit('请使用 repeat 回执中的 review_mobile run 命令启动')",
        "sys.path.insert(0, os.environ['MOBILE_REVIEW_SCRIPTS'])",
        "from review_repeat import repeat",
        "",
        "# 每项一轮，首例已经执行过，以下只给后续输入。也可用 --values 或 --times。",
        "inputs = "+repr(values),
        "# 确认每批实际增量和保护字段。例如 ['count total +1', 'same book', 'latest row_0']",
        "checks = "+repr(checks),
        ""
    ]
    if config:
        lines += ["# objects 仅供核对首例。执行时按 action 中的本单引用重新定位，$input 取当前输入。",
                  "objects = "+repr(actions), "action = {"]
        for k,v in config.items():
            if k != "steps":
                lines.append("    "+repr(k)+": "+repr(v)+",")
        lines += ["    'steps': ["]+["        "+repr(s)+"," for s in config["steps"]]+["    ]", "}"]
    else:
        lines += ["# 仅填一次操作，或在这里调用已有函数。False 会立即暂停，True 仍须核界面。",
                  "def action(value):",
                  "    raise NotImplementedError('先填写已校准的单次动作')"]
    lines += ["", "if __name__ == '__main__':",
              f"    repeat(action, inputs, check=checks, device={device!r}, cap={cap!r},",
              f"           rid={rid!r}, binding={scope!r}, sources={versions!r}, needs_clip={clip!r})"]
    return "\n".join(lines)+"\n"


def template_receipt(root,path):
    folder = root/"review"/"repeat_templates"
    need(folder.resolve()==folder and path.resolve()==path and path.parent==root/"scripts"
         and path.name.startswith("repeat_") and path.suffix==".py", "模板记录位置异常")
    return folder/(path.stem+".json")


def usage(root, state, rid, script):
    """Identify a local template. A receipt alone is never authority to execute it."""
    try:
        path = Path(script).absolute()
        p = template_receipt(root,path)
        need(p.resolve()==p and p.is_file() and p.stat().st_size<4096 and path.is_file() and
             path.stat().st_size<=2*1024*1024, "无法核对模板")
        row = m.read(p)
        need(row.pop("checksum",None)==digest(row) and row["scope"]==binding(state,rid) and
             row["file"]==path.name and state["start"]<=row["created"]<=m.now(), "模板记录有变化")
        return dict(kind=row["kind"],created=row["created"],edited=m.sha(path)!=row["sha"],
                    **({"epoch":row.get("epoch")} if state.get("flow") else {}))
    except guide.INVALID:
        return {}


def command(rid,path):
    return ("review_mobile run --id "+shlex.quote(rid)+" --node "+shlex.quote(path.stem)+" -- python3 -B "+
            shlex.quote(str(path))+" --go")


def generate(root, state, specs, args, *, automatic=False, proposals=None):
    rid = args.id
    eligible(root,state,specs,rid)
    need(re.fullmatch(r"R[0-9]+[A-Za-z]?",rid), "题号不适合生成本地脚本")
    values = args.values or []
    if args.times is not None:
        need(not values and 1<=args.times<=1000, "--times 取 1–1000，不能同时给 --values")
        values = list(range(1,args.times+1))
    need(len(values)<=1000 and all(type(x) is int or (isinstance(x,str) and x.isprintable()
                                    and 0<len(x)<=160) for x in values), "最多 1000 项非敏感短输入")
    hints_out = hints(root,state,specs,[rid]) if proposals is None else {"suggested_checks":proposals}
    suggestion = hints_out.get("suggested_checks",{}).get(rid,{})
    checks = args.check or suggestion.get("checks",[])
    candidates, actions, versions, config, clip, first_check = [], [], {}, None, False, {}
    if args.blank:
        need(state.get("flow")!="enforce","受管批量须有本机首例，用 act 或 segment 留下完整变化")
        device = args.blank
    else:
        keys = args.part or recent(root,rid,args.last if args.last is not None else 1)
        device, config, actions, versions, clip, before, after = example(root,state,specs,rid,keys)
        first_check = trial(before,after,checks,args.cap,config,refs=targets.References(root,state,device))
        if parameterize(config):
            need(args.times is None, "首例含输入，改用 --values 给新输入")
        candidates = effects.candidates(before,after)
        if not candidates and not checks and len(actions)==1 and actions[0]["op"]=="tap":
            from review_verification import enabled
            if enabled(state) and (changes:=effects.dynamic_text(before,after)):
                kind,target=actions[0]["targets"][0]
                selector=target if kind=="text" else kind+":"+target
                return dict(sources=keys,executed=False,script_candidate=dict(target=selector,
                            changes=changes,next="核业务效果和保护项，再用 script 内的 batch 按剩余各轮完整文字比较。"
                            "若无可预判变化或分支不同，逐步核对，不重发首例。"))
        if automatic:
            if first_check.get("matched") is False:
                return dict(first_check=first_check, sources=keys, candidates=candidates, executed=False)
            if not checks and not candidates:
                return None
    if checks or args.cap is not None:
        effects.parse(checks,args.cap)
    body = source(device,rid,binding(state,rid),versions,config,checks,values,args.cap,clip,actions)
    compile(body,"<repeat>","exec")
    folder = root/"scripts"
    need(folder.resolve()==folder and not folder.is_symlink(), "本单 scripts 目录异常")
    folder.mkdir(mode=0o700,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",prefix=f"repeat_{rid}_",suffix=".py",
                                     dir=folder,delete=False) as handle:
        handle.write(body)
        path = Path(handle.name)
    log = template_receipt(root,path)
    log.parent.mkdir(mode=0o700,exist_ok=True)
    need(log.resolve()==log and not log.exists(), "模板记录已存在")
    meta = dict(scope=binding(state,rid),file=path.name,sha=m.sha(path),created=m.now(),
                kind="blank" if args.blank else "example")
    if state.get("flow"):
        from review_flow_io import load, register_example
        meta["epoch"]=load(root,state).epoch
        register_example(root,state,rid,path,actions,checks,first_check.get("matched"))
    if state.get("batch_first"):
        meta.update(id=rid, automatic=automatic, device=device)
    m.write(log,dict(meta,checksum=digest(meta)))
    return dict(template=str(path.relative_to(root)),path=str(path),sources=list(versions),actions=actions,
                device=device,checks=checks,candidates=candidates,needs_clip=clip,inputs=len(values),
                first_check=first_check,
                command=command(rid,path),**hints_out,executed=False,
                hint=("首例与条件不符，先核 first_check，按此条件启动会被拦住。" if first_check.get("matched") is False else "")+
                     "只生成，不执行。核对对象和实际结果。空检查可加 --check 'count total +1'，"
                     "空输入加 --times 3 或 --values 新值。候选变化未自动采用。只给未执行项。"
                     +("另给 --clip 本轮新录屏回执。" if clip else ""))
