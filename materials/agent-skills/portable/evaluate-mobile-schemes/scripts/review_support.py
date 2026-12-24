#!/usr/bin/env python3
"""后台助手命令。只读本单 R，按单写 A，量表提示另由 review_guidance 发布。"""
import argparse
import json
from pathlib import Path

import mobile_review as m
import review_guidance as guidance
import review_insights as insights
import review_notices as alerts
import review_offers as offers
import review_routes as routes
import review_sampling as sampling
import review_signals as signals
import review_timeline as timeline
import review_workspace as book
from review_objections import revision

need=m.need


def case(path):
    need(not path.is_symlink(),"请使用本单真实路径")
    root=path.resolve(strict=True)
    need(root.is_dir() and not (root/"evidence").is_symlink(),"工作区路径异常")
    state,specs=m.snapshot(root)
    need(state.get("workflow_release") and state.get("workflow")=="2.11","仅支持 2.29 起新开的日常初评")
    return root,state,specs


def brief(root,state,specs,ids=None,raw=False):
    ids=list(dict.fromkeys(ids or []))
    need(all(k in specs for k in ids),"题号不属于本单")
    need(not raw or ids,"--raw 请给 --id 以限定原件范围")
    methods,warnings=routes.available(root,state,specs,ids)
    files,issues=offers.available(root,state,specs,ids,all_ids=not ids)
    info=dict(root=str(root),support_dir=str(book.home(root)),pkg=state["pkg"],lead_serial=state["serial"],
              artifact=(state.get("identity") or {}).get("sha"),rubric=state["rubric_sha"],
              deadline=m.stamp(state["deadline"]),user_control=m.user_controls(root),
              halted=bool(state.get("halt") or m.manual_stop_pending(root)),closed=bool(state.get("closed")),
              work=insights.production(state,specs),pending=[k for k in specs
                   if state.get("items",{}).get(k,{}).get("tier") is None],
              adapters=[routes.describe(x) for x in methods],manual_tools=files,warnings=warnings+issues,
              alerts=alerts.current(root,state,verify=True),sample=sampling.summary(root,state),
              reports=[x for x in signals.read(root,state) if not x.get("resolution")])
    if state.get("task_clock"):
        from review_task_time import brief as timing
        info["task_time"]=timing(root,state,specs,ids)
    if state.get("flow"):
        from review_flow_support import Queue
        info["support"]=Queue(root,state,specs).summary()
    info["can_explore"]=not (info["user_control"] or info["halted"] or info["closed"] or state.get("gate_pending") or
                        m.now()>=m.capture_end(state))
    info["gate_pending"]=list(state.get("gate_pending",{}))
    from review_verification import enabled
    if not enabled(state) and state.get("batch_first"):
        from review_batch import summary as usage
        info["batch_review"]=usage(root,state,specs,info.get("task_time"))
    if not enabled(state) and state.get("batch_checks") and ids:
        import review_template
        info.update(review_template.hints(root,state,specs,ids))
    if not enabled(state) and state.get("batch_checks"):
        from review_checkpoints import recent
        info.update(recent(root,state,ids))
    info["limit"]="can_explore 只核时限、停手与门槛待核信号。设备权限必须来自本次委托。只用另配的独立机位，不接触主评机。"
    if enabled(state):
        for label in ("work","reports","sample","manual_tools"):
            info.pop(label,None)
        info["selected"]={rid:dict(spec=specs[rid]) for rid in ids}
        info["independent"]="先 inspect 看原件，observe 留所见和边界后才显示主张"
        if state.get("workflow_release")=="3.3.0":
            from review_progress import compact
            from review_flow_io import load
            info["verification"]=dict(progress=compact(load(root,state).data.get("verification")))
        return info
    if ids:
        info["selected"]={rid:dict(spec=specs[rid],row=state["items"].get(rid),
                              revision=revision(state,rid)) for rid in ids}
        if raw:
            from types import SimpleNamespace
            info["timeline"]=timeline.collect(root,state,specs,ids,SimpleNamespace(from_id=[],marker=[],file=[]))
            info["captures"]=[dict(receipt=n,started=d["started"],ids=d.get("ids",[]),
                  status=d.get("status"),files=[d[k] for k in ("video","image","tree") if d.get(k)])
                  for n,d in timeline.receipts(root,state)]
    return info


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",required=True,type=Path,action="append",help="每个产物给一次，仅 sample 可多给")
    sub=p.add_subparsers(dest="cmd",required=True)
    q=sub.add_parser("brief",help="当前时限、求助和已保存材料，不查看用户反证")
    q.add_argument("--id",action="append")
    q.add_argument("--raw",action="store_true",help="时间线与未筛选的本单全部采集回执")
    q=sub.add_parser("probe",help="在已明确授权的助手独立机位取一棵本包界面树，不安装、不点击")
    q.add_argument("device",choices=("hdc","adb"))
    q.add_argument("--serial",required=True)
    q.add_argument("--artifact",type=Path,required=True)
    q=sub.add_parser("publish",help="核验本单操作方法并原子发布")
    q.add_argument("--input",type=Path,default=Path("-"))
    q=sub.add_parser("suggest",help="只向本单提出业务变化和保护条件，主评确认后方可用")
    q.add_argument("--id",required=True)
    q.add_argument("--quote",help="本题锚点或动作原文")
    q.add_argument("--check",action="append",help="如 count total +1、same book、latest row_0")
    from review_template import RISKS
    q.add_argument("--risk",choices=RISKS)
    q.add_argument("--remove",action="store_true")
    q=sub.add_parser("retire",help="按版本撤回本单方法")
    q.add_argument("name")
    q.add_argument("version")
    q=sub.add_parser("offer",help="交接本包已核脚本的简要说明，主评自行审查，不会执行")
    q.add_argument("--input",type=Path,required=True)
    q=sub.add_parser("withdraw",help="按助手脚本相对路径与版本撤回说明")
    q.add_argument("file")
    q.add_argument("version")
    q=sub.add_parser("alert",help="一条疑点，不能给分。普通 yellow 随下次正常操作交接")
    q.add_argument("--id",required=True)
    q.add_argument("--level",choices=alerts.LEVELS,required=True)
    q.add_argument("--gap",required=True)
    q.add_argument("--next",required=True)
    z=sub.add_parser("checked",help="核实 sample 的抽查，或登记一次已有的独立核实")
    z.add_argument("--ref")
    z.add_argument("--id")
    z.add_argument("--independent",help="另有独立实操原件 samples/… 可抵风险额度")
    z.add_argument("--seen",required=True)
    z.add_argument("--finding",help="实质性问题对应的 alert 编号")
    for c in (q,z):
        c.add_argument("--file",required=True)
        c.add_argument("--at",required=True,help="具体秒段、行、控件或快照位置")
        c.add_argument("--revision",help="brief 的本题版本，登记独立核实时必填")
    q=sub.add_parser("resolve",help="核结支持疑点，不关闭主评工具回报或用户反证")
    q.add_argument("ref")
    q.add_argument("--reason",required=True)
    sub.add_parser("sample",help="同批共享预算抽题，未核和已核分开保留")
    q=sub.add_parser("expand",help="实质遗漏后单次追加 1–2 项同类抽查")
    q.add_argument("--parent",required=True)
    q.add_argument("--id",action="append",required=True)
    q.add_argument("--why",required=True)
    sub.add_parser("source",help="独立复核只给原文")
    q=sub.add_parser("reading",help="独立提炼同版条件，提交到本单 A")
    q.add_argument("--input",type=Path,default=Path("-"))
    for name in ("wait","accept","answer","queue"):
        q=sub.add_parser(name)
        q.add_argument("--thread",required=True,help="必须与本单登记的原助手相同")
        if name=="wait":
            q.add_argument("--seconds",type=int)
        if name in ("accept","answer"):
            q.add_argument("--ref",required=True)
        if name=="answer":
            q.add_argument("--input",type=Path,default=Path("-"))
    from review_launch import arguments as launch_args
    q=sub.add_parser("launch",help="仅限本单探索专机和已核交付包")
    launch_args(q)
    q.add_argument("--thread",required=True)
    q=sub.add_parser("explore",help="在授权专机受限执行本单 Python")
    q.add_argument("--unshared",nargs=2,metavar=("OP","REASON"),help="切题时给上一段操作号和未交方法的具体理由")
    q.add_argument("device",choices=("adb","hdc"))
    q.add_argument("--thread",required=True)
    q.add_argument("--id",required=True)
    q.add_argument("--input",type=Path,default=Path("-"))
    q=sub.add_parser("frames",help="解码当前待核原片或本人专机的实测原片")
    q.add_argument("--thread",required=True)
    target=q.add_mutually_exclusive_group(required=True)
    target.add_argument("--ref")
    target.add_argument("--op",help="仅本人专机的已读回操作号")
    q.add_argument("--at",nargs="+",type=float)
    for name in ("inspect","observe","audit","sweep","method","supplement","readback"):
        q=sub.add_parser(name,help="按本轮条件独立核对原件")
        q.add_argument("--thread",required=True)
        if name=="inspect":
            q.add_argument("--id",action="append",help="仅取该题或该条件的原件，可重复")
        else:
            q.add_argument("--input",type=Path,default=Path("-"))
    return p


def invoke(a):
    need(a.cmd in ("sample","wait") or len(a.root)==1,"除 sample 和 wait 外一次只处理一个产物")
    cases=[case(path) for path in a.root]
    if a.cmd in ("sample","checked","expand"):
        from review_verification import enabled
        need(not any(enabled(state) for _,state,_ in cases),
             "本单用 inspect → observe → audit 独立核证，不能启用旧版抽查")
    if a.cmd in ("wait","accept","answer","queue"):
        from review_flow_support import Queue,wait
        queues=[Queue(*c) for c in cases]
        if a.cmd=="wait":
            return wait(queues,a.thread,a.seconds)
        q=queues[0]
        q.thread(a.thread)
        if a.cmd=="queue":
            return dict(events=q.inbox(),summary=q.summary())
        if a.cmd=="accept":
            return q.accept(a.thread,a.ref)
        return q.reply(a.thread,a.ref,**m.read(a.input))
    if a.cmd=="sample":
        return sampling.draw(cases)
    root,state,specs=cases[0]
    if a.cmd=="launch":
        from review_launch import invoke as launch
        return launch(root,state,specs,a,thread=a.thread)
    if a.cmd=="explore":
        from review_script import Controller,program
        body=program(book.home(root),a.input)
        result=Controller(root,state,specs,a.id,a.device,assistant=a.thread,unshared=a.unshared).run(body)
        from review_explore import share_prompt
        try:
            share_prompt(root,m.snapshot(root)[0],specs,a.id,result)
        except guidance.INVALID as exc:
            result["share_warning"]="交接条件待核，保留原件，不重复操作。"+str(exc)[:140]
        return result
    if a.cmd=="readback":
        from review_explore import readback
        return readback(root,state,specs,a.thread,m.read(a.input))
    if a.cmd=="supplement":
        from review_explore import supplement
        return supplement(root,state,specs,a.thread,m.read(a.input))
    if a.cmd=="frames":
        if a.op is not None:
            from review_explore import Explorer
            return Explorer(root,state,specs,a.thread).frames(a.op,a.at)
        from review_audit import frames
        return frames(root,state,specs,a.thread,a.ref,a.at)
    if a.cmd=="method":
        from review_explore import method
        return method(root,state,specs,a.thread,m.read(a.input))
    if a.cmd in ("inspect","observe","audit","sweep"):
        from review_audit import command
        return command(root,state,specs,a.cmd,a.thread,{"ids":a.id} if a.cmd=="inspect" else m.read(a.input))
    if a.cmd in ("source","reading"):
        import review_requirements as requirements
        need(state.get("flow"),"旧单不补独立提炼")
        source=requirements.freeze(specs,state["rubric_sha"])
        from review_verification import enabled
        skip={}
        if enabled(state):
            from review_flow_io import load
            board=load(root,state)
            v=board.data["verification"]
            skip=v.get("carry",{}) if not v.get("asset") else source["items"]
        if a.cmd=="source":
            return dict(source=source,carried=list(skip)) if skip else dict(source=source)
        independent=requirements.checked(source,m.read(a.input))
        need(not skip.keys()&independent["items"].keys(),"已审条目无需重交，独立提炼差异")
        with book.edit(root,state,"readings",live=True) as rows:
            prior=rows.get("independent")
            if prior and enabled(state):
                need(prior["reader"]==independent["reader"] and
                     all(prior["items"][k]==independent["items"][k]
                         for k in prior["items"].keys() & independent["items"].keys()),
                     "已提交独立提炼，差异请按原句裁决")
                independent["items"]={**prior["items"],**independent["items"]}
                rows["independent"]=independent
            need(rows.setdefault("independent",independent)==independent,"已提交独立提炼，差异请按原句裁决")
        return dict(covered=list(independent["items"]),missing=[k for k in specs if k not in independent["items"] and k not in skip])
    if a.cmd=="brief":
        return brief(root,state,specs,a.id,a.raw)
    if a.cmd=="alert":
        return alerts.post(root,state,specs,a.id,a.level,a.file,a.at,a.gap,a.next,expected=a.revision)
    if a.cmd=="resolve":
        return alerts.resolve(root,state,a.ref,a.reason)
    if a.cmd=="probe":
        from review_probe import capture
        return capture(root,state,a.device,a.serial,a.artifact)
    if a.cmd=="publish":
        m.validate_global(root,state)
        return routes.publish(root,state,specs,m.read(a.input))
    if a.cmd=="suggest":
        import review_template
        m.validate_global(root,state)
        return review_template.suggest(root,state,specs,a)
    if a.cmd=="retire":
        return routes.retire(root,state,a.name,a.version)
    if a.cmd=="offer":
        m.validate_global(root,state)
        return offers.publish(root,state,specs,m.read(a.input))
    if a.cmd=="withdraw":
        return offers.withdraw(root,state,a.file,a.version)
    if a.cmd=="checked":
        return sampling.verify(root,state,specs,ref=a.ref,rid=a.id,name=a.file,at=a.at,seen=a.seen,
                               finding=a.finding,independent=a.independent,expected=a.revision)
    if a.cmd=="expand":
        return sampling.expand(root,state,specs,a.parent,a.id,a.why)
    raise ValueError("未知命令")


def main(argv=None):
    a=parser().parse_args(argv)
    try:
        if a.cmd in ("explore","launch","readback"):
            from review_ownership import reserve
            home=book.home(a.root[0].absolute())
            home.mkdir(mode=0o700,parents=True,exist_ok=True)
            with reserve(home,a.cmd):
                result=invoke(a)
                from review_incidents import attach
                root,state,_=case(a.root[0])
                attach(root,state,result,role="assistant")
        else:
            result=invoke(a)
        print(json.dumps(result,ensure_ascii=False))
        return int(a.cmd in ("explore","launch") and bool(result.get("reason")))
    except guidance.INVALID as error:
        print(json.dumps({"blocked":str(error)},ensure_ascii=False))
        return 1


if __name__=="__main__":
    raise SystemExit(main())
