"""Project assistant's local index. No device, network or grading writes. Verify terminal publications locally."""
# mobile-sop:v3.3.1:desk
import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

PROJECT = Path(__file__).resolve().parents[1]
# Always pair the desk with its own code tree, including a tagged archive.
SKILL = PROJECT/"skills/evaluate-mobile-schemes/scripts"
QWEN=("opencode","evamux/qwen4-max","variant","xhigh")
LEGACY_ASSISTANT=("codex","gpt-6.3-astra","reasoningEffort","high")
DISPATCH={"lead":QWEN,"assistant":QWEN}


def dispatch_for(root,job):
    """A new job cannot choose its own downgrade. A started run keeps its recorded release."""
    folder=root/"review"
    data=folder/"state.json"
    signature=folder/"state.sha256"
    prior=job.get("team",{}).get("assistant")
    if not any(f.exists() or f.is_symlink() for f in (data,signature)):
        # Registration can precede init. Rollback restores the older dispatch contract too.
        entry=SKILL.parent/"SKILL.md"
        if prior:
            legacy=prior.get("providerInstanceId")=="codex"
        else:
            legacy=entry.is_file() and any(line.startswith("# 移动端测评") and "v2.31.0" in line
                                           for line in entry.read_text().splitlines()[:12])
    else:
        if not all(f.resolve()==f and f.is_file() for f in (data,signature)):
            raise ValueError("开工记录不全，先核原委托")
        raw=data.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=signature.read_text().strip():
            raise ValueError("开工记录摘要不符，先核原委托")
        run=json.loads(raw)
        if not isinstance(run,dict) or run.get("root")!=str(root) or run.get("workflow")!="2.11":
            raise ValueError("开工记录与本单不匹配")
        version=run.get("workflow_release")
        legacy=version in ("3.0.0","3.0.1") and run.get("flow") in ("enforce","observe")
        if version=="2.31.0" and "flow" not in run:
            legacy=True
        elif not legacy and (version not in ("3.1.0","3.1.1","3.1.2","3.2.0","3.3.0","3.3.1") or run.get("flow") not in ("enforce","observe")):
            raise ValueError("开工版本与模式不符，先核原委托")
    expected=LEGACY_ASSISTANT if legacy else QWEN
    if prior and prior["providerInstanceId"]!=expected[0]:
        raise ValueError("在途角色与开工版本冲突，先核原委托")
    return dict(DISPATCH,assistant=expected)


def team_assignment(payload,dispatch=DISPATCH):
    """Allow-list receipt fields. Never store a prompt, output, cred or other product's data."""
    if not isinstance(payload,dict) or not isinstance(payload.get("batch"),str) or not payload["batch"].strip():
        raise ValueError("需要本批标识 batch 和两路回执 lead、assistant")
    result={"batch":payload["batch"]}
    if "assistantSerial" in payload:
        machine=payload["assistantSerial"]
        if (not isinstance(machine,str) or not machine or machine.startswith("-") or
                not machine.isprintable() or any(c.isspace() for c in machine)):
            raise ValueError("助手机位须为专属设备的完整序列号")
        result["assistantSerial"]=machine
    for role,(provider,model,key,effort) in dispatch.items():
        r=payload.get(role)
        if not isinstance(r,dict) or any(not isinstance(r.get(k),str) or not r[k].strip()
                                         for k in ("taskId","childThreadId")):
            raise ValueError(role+" 缺少任务或会话定位，先单独登记已派的一路")
        options=r.get("options")
        if isinstance(options,list):
            levels=[v.get("value") for v in options if isinstance(v,dict) and v.get("id")==key]
        else:
            levels=[options.get(key)] if isinstance(options,dict) else []
        if (r.get("providerInstanceId")!=provider or r.get("model")!=model or
                levels!=[effort] or
                r.get("executedModel") not in (None,model) or r.get("driverKind",provider)!=provider):
            raise ValueError(role+" 路由、模型或思考强度不符，保留已有记录并告知用户")
        out={k:r[k] for k in ("taskId","childThreadId","providerInstanceId","model","executedModel","link")
             if r.get(k)}
        out["options"]={key:effort}
        result[role]=out
    if any(result["lead"][k]==result["assistant"][k] for k in ("taskId","childThreadId")):
        raise ValueError("主评和后台助手须为两个独立委托")
    if "managerThreadId" in payload:
        parent=payload["managerThreadId"]
        if (not isinstance(parent,str) or not parent or len(parent)>512 or not parent.isprintable()
            or any(c.isspace() for c in parent) or any(parent==result[k]["childThreadId"] or
               payload[k].get("parentThreadId",parent)!=parent for k in dispatch)):
            raise ValueError("须登记两路实际共同的原主会话")
        result["managerThreadId"]=parent
    return result


def register(index,key,job,team):
    prev=job.get("team")
    lead=team["lead"]
    if job.get("thread") not in (None,"",lead["childThreadId"],lead.get("link")):
        raise ValueError("本单已有其他主评，先核实原委托")
    if prev and (prev["batch"]!=team["batch"] or any(prev[r]["childThreadId"]!=team[r]["childThreadId"]
                                                    for r in DISPATCH)):
        raise ValueError("已有其他双路登记，先核原委托")
    for name,other in index.items():
        if name==key or "team" not in other:
            continue
        t=other["team"]
        if t["lead"]["childThreadId"]==lead["childThreadId"]:
            raise ValueError("同一主评会话已关联另一产物")
        if t["assistant"]["childThreadId"]==lead["childThreadId"] or t["lead"]["childThreadId"]==team["assistant"]["childThreadId"]:
            raise ValueError("不可将另一委托的主评和探索助手混用")
        same=t["assistant"]["childThreadId"]==team["assistant"]["childThreadId"]
        if same!=(t["batch"]==team["batch"]):
            raise ValueError("同批共用一名助手，不跨批串用")
    if prev and "managerThreadId" in prev:
        if team.setdefault("managerThreadId",prev["managerThreadId"])!=prev["managerThreadId"]:
            raise ValueError("禁止重定向原主会话")
    if prev and "assistantSerial" in prev:
        team.setdefault("assistantSerial",prev["assistantSerial"])
    if prev and prev!=team:
        job.setdefault("previous_teams",[]).append(prev)
    job.update(team=team,thread=lead["childThreadId"])


def publish_contact(root, team):
    """Give the lead just its registered recipient, even before review init."""
    folder = root.parent/".mobile-contacts"
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError("本单联络目录异常")
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder/(root.name+".json")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("联络文件须为普通文件")
    data = dict(root=str(root), threadId=team["assistant"]["childThreadId"],
                leadThreadId=team["lead"]["childThreadId"],leadTaskId=team["lead"]["taskId"])
    if "managerThreadId" in team:
        data["managerThreadId"]=team["managerThreadId"]
    if "assistantSerial" in team:
        data["assistantSerial"]=team["assistantSerial"]
    content = json.dumps(data, ensure_ascii=False) + "\n"
    if path.exists() and path.read_bytes() == content.encode():
        return
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as tmp:
        tmp.write(content)
    os.replace(tmp.name, path)


def sync_ledger(project, roots):
    """Secondary index only. Never change the outcome of a handoff or disposition."""
    if not roots:
        return
    try:
        import tool_ledger
        summary = tool_ledger.update(project, roots)
        if summary["warnings"]:
            print("工具台账有待核记录，请查 TOOL-LEDGER.md。交接照常。", file=sys.stderr)
        if summary["unscreened"]:
            print("助手有新材料待筛选，可查 python3 scripts/tool_ledger.py show --pending。", file=sys.stderr)
    except Exception as error:
        print(f"工具台账同步未完成（{type(error).__name__}），请助手补核。交接照常。", file=sys.stderr)


def handle(root,args):
    """Single outward reply path. Internal findings never publish or close the item."""
    sys.path.insert(0,str(SKILL))
    try:
        import mobile_review as mobile
        import review_objections as notes
        import review_signals as signals
        state,_ = mobile.snapshot(root)
        if args.reply:
            notes.change(root,rid=args.id,ref=args.reply,message=args.note,seen=args.seen)
            return dict(answered=args.reply)
        if args.resolve:
            return dict(resolved=signals.update(root,state,ref=args.resolve,resolution=args.note))
        result = dict(owner="助手",closed=state.get("closed"),user_control=mobile.user_controls(root))
        if args.batch:
            result["entries"]=notes.inbox(root,state,local=True,desk=True,refs=args.ref,rid=args.id)
            return result
        result.update(signals.summary(root,state))
        if "tool_warning" not in result:
            result["reports"]=signals.read(root,state)
        return result
    finally:
        sys.path.pop(0)


def stamp(t):
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def elapsed(windows, start, end, closed=()):
    def duration(intervals):
        return sum(max(0, min(end, hi) - max(start, lo)) for lo, hi in intervals)
    return round(duration(windows) - duration(closed))


def metrics(state, now):
    """Wall-clock intervals, excluding gaps between authorised windows."""
    start, deadline = state["start"], state["deadline"]
    windows = state.get("windows", []) + [[start, deadline]]
    closed = state.get("closed_intervals", [])
    begin = windows[0][0]
    end = min(deadline, state.get("closed_at") or
              (state["updated"] if state.get("closed") or state.get("halt") else now))
    first, last = state.get("first_pass"), state.get("last_revisit")
    runs = [r for r in state.get("runs", []) if not r.get("handoff") and not r.get("human_stop")]
    attempts = Counter(r["node"] for r in runs)
    failures = [r for r in runs if r.get("exit")]
    items = state["items"]
    human = {f["id"]: f for f in state.get("feedback", []) if f.get("tier") is not None}
    overturned = {}
    for rid, f in human.items():
        before = f.get("initial_tier", items.get(rid, {}).get("tier"))
        if before is not None and before != f["tier"]:
            overturned[rid] = [before, f["tier"]]
    return dict(total_s=elapsed(windows, begin, end, closed),
                first_pass_s=elapsed(windows, begin, first, closed) if first else None,
                revisit_span_s=elapsed(windows, first, last, closed) if first and last else None,
                repeat_nodes={key:n for key,n in attempts.items() if n > 1},
                failed_commands=len(failures),
                failed_s=round(sum(r["seconds"] for r in failures), 2),
                feedback=len(state.get("feedback", [])), overturned=overturned)


def handoff(root,state):
    """One presentation check for the progress page, CLI and local desk."""
    review = root/"review"
    if state.get("publication_version"):
        scripts = str(Path.home()/".agents/skills/evaluate-mobile-schemes/scripts")
        sys.path.insert(0,scripts)
        try:
            import review_publication as publication
            return publication.entry_points(root,publication.published_view(root,state))
        except (ImportError,AttributeError,KeyError,ValueError,TypeError,OSError,RuntimeError):
            warning = {"gallery_warning":"交付文件校验不可用，请核实本机测评技能与原件"}
            if state.get("halt"):
                warning["read_first"] = str(review/"review.md")
            return warning
        finally:
            sys.path.remove(scripts)
    result = {"read_first":str(review/"review.md")}
    if state.get("report_only"):
        return result
    primary = review/"visual.html"
    for name in ("gallery-warning.json","gallery-error.txt"):
        if (review/name).is_file():
            result["gallery_warning"] = str(review/name)
    if not state.get("halt") and not result.get("gallery_warning") and primary.is_file() and not primary.is_symlink():
        result["read_first"] = str(primary)
    return result


def status(root, now):
    review = root/"review"
    flag = (review/".user-control").exists()
    result = {"user_control":flag}
    if not (review/"state.json").is_file():
        return dict(result, phase="待核对执行会话")
    try:
        raw = (review/"state.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != (review/"state.sha256").read_text().strip():
            return dict(result, phase="状态待核实")
        s = json.loads(raw)
        if Path(s["root"]) != root:
            return dict(result, phase="工作区待核实")
        if (review/"tool-reports.json").exists() or (review/"tool-reports.json").is_symlink():
            sys.path.insert(0,str(SKILL))
            try:
                import review_signals
                result.update(review_signals.summary(root,s))
            except (ImportError,AttributeError):
                result["tool_warning"] = "工具回报待核，请检查本机移动端测评技能。"
            finally:
                sys.path.pop(0)
        phase = ("硬门槛停手" if s.get("halt") else "到期已交" if s.get("expired") else
                 "用户叫停" if s.get("user_stop") else
                 "已收尾" if s.get("closed") else "到点待核实" if now >= s["deadline"] else "在评")
        result.update(phase=phase, serial=s["serial"], pkg=s["pkg"], deadline=stamp(s["deadline"]),
                      updated=stamp(s["updated"]), judged=sum(r.get("tier") is not None for r in s["items"].values()),
                      report=str(review/"review.md"), metrics=metrics(s, now))
        if s.get("task_clock"):
            sys.path.insert(0,str(SKILL))
            try:
                import mobile_review as mobile
                import review_task_time
                specs=mobile.validate_global(root,s,deep=False)
                if s.get("workflow_release")=="3.3.1":
                    import review_opens
                    missing=review_opens.gaps(review_opens.project(root,s))
                    if missing or review_opens.pending(s):
                        result["lead_reads"]=dict(pending=list(missing),finish=review_opens.pending(s),
                            action="主会话交接时运行 scripts/lead_reads.js 核对打开记录，不催主评")
                result["task_time"]=review_task_time.brief(root,s,specs,at=now)
                if s.get("flow"):
                    try:
                        from review_attention import attach
                        attach(root,s,specs,result,"status")
                    except (ImportError,OSError,ValueError,KeyError,TypeError,AttributeError):
                        result["flow_warning"]="本单需要 v3 技能，沿用原委托核查。"
                if s.get("batch_first"):
                    try:
                        import review_batch
                        result["batch_review"]=review_batch.summary(root,s,specs,result["task_time"])
                    except (ImportError,OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):
                        result["batch_warning"]="批量使用情况待核。"
            except (ImportError,OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):
                result["task_time"]={"warning":"逐题时间待核。"}
            finally:
                sys.path.pop(0)
        if s.get("tier3_policy"):
            result["tier3_policy"] = s["tier3_policy"]
        if s.get("halt") or s.get("closed"):
            result.update(handoff(root,s))
        if s.get("tier3_gate") and not s.get("halt"):
            gate = result["tier3_gate"] = s["tier3_gate"]
            result["tier3_guide"] = str(review/"tier3-plan.md")
            result["hint"] = ("用户接管中，停止设备操作。" if flag else
                              "核对三档尝试、具体阻断与未完项，不自动重开。" if phase != "在评" else
                              "未完成项禁止提前交稿。" if gate["pending"] else
                              "三档记录齐备，核对原件及反例。")
        elif s.get("tier3_scope") and not s.get("halt"):
            result["tier3_scope"] = s["tier3_scope"]
            result["hint"] = ("用户接管中，停止设备操作。" if flag else
                              "交接时核对三档实证、反例、阻断和未完项，不自动重开。" if phase != "在评" else
                              "提醒执行方逐项核三档条件。首轮已判数不足以验收，空跑不计轮次。")
        if s.get("gate_pending") and not s.get("halt"):
            result["gate_pending"] = s["gate_pending"]
            result["hint"] = "先核实硬门槛更正和实测原件，业务判档暂停。"
        if s.get("halt"):
            result["hint"] = "硬门槛停手。交停手通知并返场，不再续评。"
        if flag:
            result["hint"] = "用户接管中，停止设备操作。"
        for field, name in (("view","view.url"), ("restore","restore.txt")):
            p = review/name
            if p.is_file() and not p.is_symlink():
                result[field] = p.read_text().strip()
        return result
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        return dict(result, phase="记录待核实")


def usage(receipt):
    """Accept a billed run total only. Never sum cumulative deltas or guess quota."""
    if not isinstance(receipt, dict):
        return None
    data = receipt.get("usage") or receipt.get("token_usage") or receipt
    if isinstance(data, dict):
        for key in ("totalTokens", "total_tokens", "totalTokenUsage"):
            n = data.get(key)
            if type(n) is int and n >= 0:
                return n
    return None


def main(argv=None, project=PROJECT):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", nargs="?", type=Path, help="本次独立评测目录，可在 init 前登记")
    ap.add_argument("--all", action="store_true", help="含已结束轮次")
    ap.add_argument("--sync", action="store_true", help="把可得统计写入助手索引")
    action=ap.add_mutually_exclusive_group()
    action.add_argument("--inbox",action="store_true",help="只查工具回报")
    action.add_argument("--batch",action="store_true",help="仅用户明确提醒后，查收本单当前待核反证")
    ap.add_argument("--ref",action="append",help="只重读本批指定编号，可重复指定")
    action.add_argument("--reply",metavar="REF",help="助手按编号公开回复，另填 --id --seen --note")
    action.add_argument("--resolve",metavar="REF",help="助手记录工具回报的处置意见，另填 --note")
    ap.add_argument("--id")
    ap.add_argument("--seen",help="本次 --batch 中该反证的 seen，防止遗漏新意见")
    ap.add_argument("--note")
    ap.add_argument("--thread", help="已有执行会话定位信息")
    ap.add_argument("--team",type=Path,help="登记同批双路回执，文件或 -。无回执不猜实际模型")
    ap.add_argument("--watch", help="现有看护任务、负责人或交接信息，传空串清除")
    ap.add_argument("--intervention", help="介入回执 ID 和简短原因，重复回执去重")
    ap.add_argument("--usage", choices=("qwen","assistant"), help="从标准输入读取本单独占 runId 的实际用量回执")
    args = ap.parse_args(argv)
    update = any(v is not None for v in (args.thread,args.watch,args.intervention,args.usage,args.team))
    if update and not args.run:
        ap.error("单份更新需要本轮目录")
    if args.team and (args.thread is not None or args.usage):
        ap.error("双路登记与旧会话或用量登记分开")
    write = update or args.sync
    folder = project/"docs/memory/annex"
    path = folder/"REVIEW-DESK.json"
    target = (project/args.run).resolve() if args.run else None
    if target and not target.is_relative_to(project):
        ap.error("请指向本项目中的评测目录")
    if args.team and (target == project or (project/args.run).is_symlink()):
        ap.error("双路登记需指向项目内本轮真实子目录")
    if args.ref and not args.batch:
        ap.error("--ref 仅用于 --batch")
    if args.batch and (args.note is not None or args.seen is not None or args.id==""):
        ap.error("查收反证只需 --batch，可选 --id 题号或 --ref 编号")
    if args.inbox or args.batch or args.reply is not None or args.resolve is not None:
        if not target or (project/args.run).is_symlink() or write or args.all:
            ap.error("仅支持本项目中一个真实的评测目录，不与索引同步混用")
        if args.reply is not None and not (args.reply and args.id and args.seen and args.note):
            ap.error("请提供 --reply 编号 --id 题号 --seen 版本 --note 回复")
        if args.resolve is not None and not (args.resolve and args.note):
            ap.error("请提供 --resolve 编号 --note 处理结果")
        try:
            print(json.dumps(handle(target,args),ensure_ascii=False))
            if args.resolve:
                sync_ledger(project, [target])
        except (ImportError,ValueError,OSError,TypeError,KeyError,RuntimeError) as e:
            ap.error(str(e))
        return
    if args.id or args.seen or args.note:
        ap.error("回复或处置需指定编号")
    received = []
    with ((folder/".review-desk.lock").open("a") if write else nullcontext()) as lock:
        if lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
        index = json.loads(path.read_text()) if path.is_file() else {}
        roots = {target} if target else {project/k for k in index}
        if not target:
            roots.update(p.parents[1] for p in project.glob("20*/*/eval-runs*/review/state.json"))
        for root in sorted(roots):
            if root.resolve() != root or not root.is_relative_to(project):
                continue
            key = str(root.relative_to(project))
            job = index.setdefault(key, {})
            if args.team:
                try:
                    raw=json.load(sys.stdin) if args.team==Path("-") else json.loads(args.team.read_bytes())
                    register(index,key,job,team_assignment(raw,dispatch_for(root,job)))
                except (ValueError,TypeError,OSError,KeyError) as exc:
                    ap.error(str(exc))
            if args.thread is not None and job.get("team") and args.thread!=job["team"]["lead"]["childThreadId"]:
                ap.error("已双路登记，禁止覆盖主评定位")
            for attr in ("thread","watch"):
                if getattr(args,attr) is not None:
                    job[attr] = getattr(args,attr)
            if args.intervention:
                event, _, reason = args.intervention.partition(" ")
                job.setdefault("interventions", {})[event] = reason
            if args.usage:
                data = json.load(sys.stdin)
                if isinstance(data, dict) and isinstance(data.get("recentRuns"), list):
                    data = data["recentRuns"]
                for r in data if isinstance(data,list) else [data]:
                    n = usage(r)
                    if n is not None and r.get("runId"):
                        job.setdefault("usage",{}).setdefault(args.usage,{})[r["runId"]] = n
            current = status(root, time.time())
            job["last"] = current
            if args.sync and current["phase"] in ("已收尾","到期已交","用户叫停","硬门槛停手"):
                received.append(root)
            if (not target and not args.all and current["phase"] in ("已收尾","到期已交","用户叫停","硬门槛停手")
                    and not current["user_control"] and not job.get("watch")
                    and not current.get("tool_pending") and not current.get("tool_warning")):
                continue
            tokens = {k:sum(v.values()) for k,v in job.get("usage",{}).items()}
            print(json.dumps(dict(run=key, thread=job.get("thread"), watch=job.get("watch"),
                                  **({"team":job["team"]} if "team" in job else {}),
                                  interventions=job.get("interventions",{}),
                                  intervention_count=len(job.get("interventions",{})) if "thread" in job or "interventions" in job else None,
                                  qwen_tokens=tokens.get("qwen"),assistant_tokens=tokens.get("assistant"),
                                  **current),ensure_ascii=False))
        if write:
            with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as tmp:
                json.dump(index,tmp,ensure_ascii=False,indent=2)
                tmp.write("\n")
            os.replace(tmp.name,path)
            if args.team:
                try:
                    publish_contact(target, index[str(target.relative_to(project))]["team"])
                except (OSError, ValueError, RuntimeError) as exc:
                    print(f"双路已登记，主评联络文件未更新，请核实后重登记。{exc}", file=sys.stderr)
    sync_ledger(project, received)


if __name__ == "__main__":
    main()
