"""Review-only presentation. Scores come exclusively from the recorded judgements."""
import json
import hashlib
import re
from collections import Counter
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote

from rubric_ids import coverage, hard
import tier3_review as t3
import review_visual as visual
import review_publication as publication


def clean(s):
    return " ".join(str(s).split()).replace("|", "／").replace("<", "&lt;").replace(">", "&gt;")


VIDEO = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".3gp"}


def video(path):
    return Path(path).suffix.lower() in VIDEO


def finder(path):
    fence = "`"
    while fence in str(path):
        fence += "`"
    return fence + str(path) + fence


def link(path, label, classic=False):
    label = clean(label).replace("[", "【").replace("]", "】")
    raw = str(path)
    # Keep Unicode in local links. Escape Markdown delimiters and URL syntax.
    url = quote(raw) if classic else "".join(c if ord(c) >= 128 else quote(c) for c in raw)
    ref = "[" + label + "](" + url + ")"
    return "**▶ 录屏 · " + ref + "**" if not classic and video(path) else ref


def extra_clips(root):
    """Optional navigation for archived recordings. Never used for scoring."""
    index = root / "review/recordings.json"
    if not index.is_file() or index.is_symlink():
        return {}
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    clips = {}
    for entry in data if isinstance(data, list) else ():
        if not isinstance(entry, dict):
            continue
        rid, name, label = (entry.get(k) for k in ("id", "file", "label"))
        if not all(isinstance(x, str) and x.strip() for x in (rid, name, label)):
            continue
        if not video(name) or Path(name).is_absolute() or ".." in Path(name).parts or "\x00" in name:
            continue
        path = root / "evidence" / name
        if path.is_file() and path.resolve() == path.absolute():
            clips.setdefault(rid, {})["evidence/" + name] = "补充定位 · " + label
    return clips


def ordered(row, extras=None):
    items = dict(row.get("evidence", {}))
    for k, v in (extras or {}).items():
        items.setdefault(k, v)
    return sorted(items.items(), key=lambda item: not video(item[0]))


def fingerprint(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


def highlights(root, state):
    """Archived display edits apply only to the exact recorded row, never to a regrade."""
    index = root / "review/highlights.json"
    if index.is_symlink() or not index.is_file():
        return {}, {}
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    picks, reasons = {}, {}
    for rid, edit in data.items() if isinstance(data, dict) else ():
        row = state["items"].get(rid)
        if not row or not isinstance(edit, dict) or edit.get("row_sha256") != fingerprint(row):
            continue
        names = edit.get("files")
        if isinstance(names, list) and all(isinstance(n, str) for n in names):
            picks[rid] = names
        reason = edit.get("reason")
        if row.get("tier") is not None and isinstance(reason, str) and reason.strip():
            reasons[rid] = reason
    return picks, reasons


def media_label(name):
    if not video(name):
        return ""
    return "连拍合成（非原生录屏）" if str(name).lower().endswith("-burst.mp4") else "录屏"


def selection(row, extras=None, picks=(), *, pictures=False):
    """Same shortlist in Markdown and the live view. Keep every original."""
    if pictures:
        return visual.shortlist(row,extras,picks)
    refs = ordered(row, extras)
    scored = row.get("evidence", {})
    def priority(pair):
        name, label = pair
        # A replay-only clip cannot displace the clip used for the judgement.
        pinned = picks.index(name) if name in picks else len(picks)
        key = label.startswith(("主证", "关键", "对照"))
        timed = video(name) and re.search(r"\d(?:秒|\s*[-–—~至:]\s*\d)", label)
        return (not video(name), name not in scored, pinned, not key, not timed)

    refs.sort(key=priority)
    if len(refs) <= 2:
        return refs, []
    first = refs[0]
    # Prefer a complementary original over a second recording of the same flow.
    other = next((ref for ref in refs[1:] if not video(ref[0])), None)
    focus = [first]
    if other and (not video(first[0]) or first[0] not in scored or other[0] in picks
                  or other[1].startswith(("主证", "关键", "对照"))):
        focus.append(other)
    return focus, [ref for ref in refs if ref not in focus]


def original(root, state, name):
    if name.startswith("source/") and state.get("source"):
        return Path(state["source"]) / name[len("source/"):]
    return root / name


def basis(row):
    if row.get("tier") is None:
        return "待核"
    if row.get("inferred"):
        return "实测＋推测" if row.get("observed") else "纯推测"
    return "完整实测" if row.get("observed") else "旧记录未分型"


def weights(specs):
    """Only a fully unweighted rubric defaults to equal weights."""
    if not any("weight" in spec for spec in specs.values()):
        return dict.fromkeys(specs, Fraction(1, len(specs)))
    try:
        values = {}
        for rid, spec in specs.items():
            raw = str(spec["weight"]).strip()
            values[rid] = Fraction(raw[:-1]) / 100 if raw.endswith("%") else Fraction(raw)
        total = sum(values.values())
        if total > 0 and min(values.values()) >= 0:
            return {rid: v / total for rid, v in values.items()}
    except (KeyError, ValueError, ZeroDivisionError):
        pass
    return {}


def total(specs, tiers):
    if any(tiers.get(rid) is None for rid in specs):
        return None
    ws = weights(specs)
    if not ws:
        return None
    try:
        result = sum(ws[rid] * tiers[rid] / max(map(int, spec["anchors"]))
                     for rid, spec in specs.items())
        return f"{float(result):.2%}"
    except (KeyError, ValueError, TypeError, ZeroDivisionError):
        return None


def human_scores(state):
    return {r["id"]: r["tier"] for r in state.get("feedback", []) if r.get("tier") is not None}


def short_issue(text, inferred=False):
    """Keep complete sentences. Do not cut off a condition or a negation."""
    body = " ".join(text.split())
    prefix = "推测：" if inferred and not body.startswith("推测") else ""
    body = prefix + body
    if len(body) <= 100:
        return body
    ends = list(re.finditer(r"[。！？!?]|\.(?=\s|$)", body[:100]))
    return body[:ends[-1].end()] if ends else ""


def issues(state, specs):
    """Use only current business judgements. Never fabricate a third problem."""
    if state.get("workflow") != "2.11" or state.get("halt"):
        return []
    latest = {r["id"]: r for r in state.get("feedback", [])}
    humans = human_scores(state)
    candidates = []
    for rid, spec in specs.items():
        row = state["items"].get(rid, {})
        tier = humans.get(rid, row.get("tier"))
        if hard(spec) or spec.get("hard_gate") or tier not in (0, 1):
            continue
        feedback = latest.get(rid)
        if feedback:
            # A disputed finding should not headline a report as an undisputed fact.
            if feedback.get("tier") is None and not feedback.get("issue"):
                continue
            choice = feedback.get("issue") or feedback["note"]
            note = short_issue(choice)
            cause = None
            origin = "人工复核"
        else:
            choice = row.get("issue")
            if choice is False:
                continue
            note = short_issue(choice or row.get("why", ""), bool(row.get("inferred")))
            cause = row.get("cause")
            origin = basis(row)
        if note:
            # Qwen can highlight high-impact findings. Fall back to existing reasons.
            candidates.append(((not choice, tier, bool(row.get("inferred") and not feedback)),
                               rid, note, cause, origin))
    selected, by_cause, by_text = [], {}, {}
    for _, rid, note, cause, origin in sorted(candidates, key=lambda c: c[0]):
        group = by_cause.get(cause) or by_text.get(note)
        if not group:
            if len(selected) >= 3:
                continue
            group = dict(ids=[], text=note, origin=origin)
            selected.append(group)
        group["ids"].append(rid)
        by_text[note] = group
        if cause:
            by_cause[cause] = group
    return selected


def summary(state, specs):
    rows = state["items"]
    tiers = {rid: r["tier"] for rid, r in rows.items() if r["tier"] is not None}
    kinds = Counter(basis(rows[rid]) for rid in tiers)
    human = human_scores(state)
    permitted = not state.get("halt") and not state.get("gate_pending")
    import review_decision as decision
    bounds=decision.score_bounds(state,specs) if decision.enabled(state) and permitted else {}
    return dict(**bounds,kinds=dict(kinds), score=total(specs,tiers) if permitted else None,
                human_count=len(human), revised_score=total(specs,{**tiers,**human}) if human and permitted else None)


def human_text(row, sep):
    parts = []
    if row.get("observed"):
        parts.append("**实测**　" + clean(row["observed"]))
    if row.get("inferred"):
        parts.append(("**推测**　" if parts else "**纯推测**　") + clean(row["inferred"]))
    return sep.join(parts) if parts else clean(row.get("why", "—"))


def stop_notice(root,state,specs):
    """One stop message for the primary, illustrated and lightweight editions."""
    rid = state["halt"]
    row = state["items"].get(rid,{})
    user = state.get("human_halt")
    tier = user["tier"] if user else row["tier"]
    grade = ("人工定档 " if user else "") + f"{tier} 档"
    lines = [f"# 硬门槛停手通知 · {rid} · {grade}", "",
             f"{clean(state['model'])} · {clean(state['pkg'])} · {clean(state['serial'])} · 评分指派 {clean(state.get('judge') or '未登记')}",
             "", "已停评。请将本题返场重新 rollout。","",
             "**原因**　"+clean(user["note"] if user else row.get("cause") or row.get("why")),"",
             "档位要求 · "+clean(specs[rid]["anchors"][str(tier)]),""]
    before = row if user else next((old for k,old,_ in reversed(state.get("changes",[])) if k==rid),None)
    if before:
        original_grade = str(before["tier"]) + " 档" if before.get("tier") is not None else "未判"
        lines += ["**原判 "+original_grade+"**　"+clean(before.get("why") or before.get("gap") or "无记录"),""]
    if row:
        lines += [human_text(row,"\n\n"),""]
        if row.get("visual_gap"):
            lines += ["画面限制　"+clean(row["visual_gap"]),""]
        lines += ["- "+link(original(root,state,k),v) for k,v in row.get("evidence",{}).items()]
    if state.get("feedback"):
        lines += ["","## 人工复核记录",""]
        for e in state["feedback"]:
            note = f"定为 {e['tier']} 档" if e.get("tier") is not None else "反馈"
            ref = ("　"+link(e["file"],"反证原件")+" · SHA-256 "+e["sha"] if e.get("file") else
                   "　反证原件待核" if e.get("unavailable") else "")
            lines += [f"- {e['at']}　{e['id']} 人工{note}　{clean(e['note'])}{ref}"]
    lines += ["",link(root/"review/state.json","逐项记录与修订历史")+" · "+link(root/"review/rubric.json","冻结量表"),""]
    return "\n".join(lines)


def sampling(checks,rule):
    """Use the same target groups as review_rounds.count without inferring missing rounds."""
    targets = rule.get("targets")
    if not checks or any(type(x.get("round")) is not int or x["round"]<1 or
                         (targets and x.get("target") not in targets) for x in checks):
        return f"抽测观察点 {len(checks)} 条"
    rounds = {(x["target"] if targets else "",x["round"]) for x in checks}
    return f"实际抽测 {len(rounds)} 次"


def render(root, state, specs, stamp, classic=False, compact=True):
    if state.get("publication_version") and (state.get("closed") or state.get("halt")):
        state = publication.project(root,state)
    rows = state["items"]
    counts = coverage(specs, (rid for rid, r in rows.items() if r["tier"] is not None))
    extras = {} if classic or state.get("publication_version") else extra_clips(root)
    compact = compact and not classic
    pictures = bool(compact and state.get("visual_review"))
    picks, reasons = highlights(root, state) if compact else ({}, {})

    def ref_link(path, label):
        if compact and video(path) and media_label(path) != "录屏":
            return link(path, label).replace("▶ 录屏", "▶ " + media_label(path), 1)
        return link(path, label, classic)

    def entries(rid, row):
        return list(row.get("evidence", {}).items()) if classic else ordered(row, extras.get(rid))

    judge = clean(state.get("judge") or "未登记")
    if state.get("halt"):
        return stop_notice(root,state,specs)
    end = state.get("closed_at", min(state["updated"], state["deadline"]))
    elapsed = max(0, int(end - state["start"]))
    stage = ("按用户要求停止，交当版" if state.get("user_stop") else
             "已到期，取证暂停，等你决定是否继续" if state.get("expired") else
             "已收尾，供人工复核" if state.get("closed") else "随判随存，到点即交本版并暂停")
    info = summary(state, specs)
    kinds = info["kinds"]
    marks = Counter(r["tier"] for r in rows.values() if r["tier"] is not None)
    scores = " · ".join(f"{k} 档 {v} 项" for k, v in sorted(marks.items()))
    lines = [f"# {clean(state['model'])} · 移动端测评复核稿", "",
             f"**{stage}**　｜　{counts['assessment']}", "",
             f"本段已用 {elapsed//60} 分 {elapsed%60} 秒。开工 {stamp(state['start'])} · 截止 {stamp(state['deadline'])}",
             "", f"机位 {clean(state['serial'])} · {clean(state['pkg'])} · 评分指派 {judge}",
             "", "## 本版进度", "",
             "已判 {judged}/{total} 项 · 业务项已判 {business_judged}/{business_total}（不含硬门槛）".format(**counts),
             "", " · ".join(f"{k} {kinds.get(k, 0)}" for k in ("完整实测", "实测＋推测", "纯推测"))
             + f" · 未判 {len(specs)-counts['judged']} · 人工定档 {info['human_count']}", "", scores]
    if state.get("gate_pending"):
        lines += ["","**硬门槛更正待核**　"+"、".join(state["gate_pending"])+"。核实本轮档位和实测原件前暂停业务判档。"]
    elif info["score"]:
        lines += ["", "**量表加权初评 " + info["score"] + "**。含标明的推测，按原权重计入。"]
    elif counts["judged"] == len(specs):
        lines += ["", "量表权重或档位上限不明确，保留逐项档位。"]
    else:
        lines += ["", "未判项不计零分，暂不计算全量总分。"]
    if info.get("score_range") and (info["unjudged"] or info["provisional"]):
        if info.get("assessed_contribution"):
            lines+=["","已判项按全表权重贡献 "+info["assessed_contribution"]+"，含已标明的推断。"]
        lines+=["","按总权重的可能区间 "+" 至 ".join(info["score_range"])+"。未判 "+
                ("、".join(info["unjudged"]) or "无")+"。暂计已证档，高档未知 "+
                ("、".join(info["provisional"]) or "无")+"。未判不作零分。"]
    if info["revised_score"]:
        lines += ["", "计入人工定档后的加权结果 " + info["revised_score"] + "，其余项沿用初评。"]
    if pictures:
        inventory = visual.summary(state,specs,legacy=not state.get("audit_version") and not state.get("publication_version"))
        lines += ["", visual.overview(inventory)]
        if state.get("_unavailable"):
            lines += ["","原件待核，已撤下失效引用　" + "、".join(state["_unavailable"])]
        if state.get("closed") and not state.get("report_only"):
            lines += ["",ref_link(root/"review/visual.html","打开图文复核版，逐项看截图、视频与原件")]
        if state.get("media_curation"):
            for key,title in (("no_screenshot","量表列出截图，原判尚未附图"),("unchecked","主评打开记录待核" if state.get("workflow_release")=="3.3.1" else "执行方尚未逐件确认画面")):
                if inventory[key]:
                    lines += ["",title+"　"+"、".join(inventory[key])]
        if state.get("workflow_release")=="3.3.1" and inventory["checked"]:
            lines += ["","主评已打开所引截图或区间关键帧　"+"、".join(inventory["checked"])+"。只核实打开范围，完整播放与实际效果另核。"]
        if inventory["no_recording"]:
            lines += ["","涉及录屏或逐帧采集、尚未附连续视频的项目　" + "、".join(inventory["no_recording"])]
        lines += ["","画面统计只核对引用，仍需回看确认动作和对应秒段。"]
    plan = state.get("tier3_plan", {})
    if plan:
        lines += ["", "**" + t3.status_text(state,t3.summary(state)) + "**", "",
                  ref_link(root/"review/tier3-plan.md","逐题复查操作表") + "。受阻仅表示尝试时遇到限制，不能证明满足三档。"]
        if state.get("tier3_policy"):
            policy = state["tier3_policy"]
            lines += ["","三档策略来源　" + clean(policy["source"]) + "　SHA-256 " + policy["sha256"]]
            if policy.get("warning"):
                lines += ["",clean(policy["warning"])]
    problems = issues(state, specs)
    if problems:
        lines += ["", "## 核心问题", ""]
        feedback = {r["id"]: r for r in state.get("feedback", [])}
        for n, issue in enumerate(problems, 1):
            rid = issue["ids"][0]
            refs = []
            if rid in feedback:
                entry = feedback[rid]
                if entry.get("file"):
                    refs.append(ref_link(entry["file"], "反证原件"))
                else:
                    refs.append("[人工复核记录](#改判与人工反证)")
            else:
                focus, _ = selection(rows[rid], picks=picks.get(rid, ()), pictures=pictures)
                if focus:
                    name, label = focus[0]
                    refs.append(ref_link(original(root, state, name), label))
            ids = "、".join(issue["ids"])
            lines += [f"{n}. {clean(issue['text'])}", "",
                      "   " + " · ".join([ids, issue["origin"], *refs]), ""]
    if state.get("identity"):
        ident = state["identity"]
        lines += ["", "安装件 SHA256 " + ident["sha"] + " · " +
                  " · ".join(ref_link(root/k, Path(k).name) for k in ident["files"])]
    else:
        lines += ["", "安装身份尚未绑定。"]
    if not classic:
        videos = {}
        for rid in specs:
            for k, label in entries(rid, rows.get(rid, {})):
                if video(k) and (not pictures or visual.recording(k,label)):
                    videos.setdefault(k, []).append(rid + " " + clean(label))
        lines += ["", "## 录屏速查", ""]
        if extras:
            lines += ["“补充定位”仅供回看同轮操作，未纳入原判依据。", ""]
        if videos:
            if compact:
                lines += [f"<details><summary>展开全部 {len(videos)} 段视频 · 关键视频可在各项直接点开</summary>", ""]
            for k, labels in videos.items():
                path = original(root, state, k)
                lines += ["- " + ref_link(path, path.name) + "　" + " · ".join(labels),
                          "  <br>访达路径 " + finder(path)]
            if compact:
                lines += ["", "</details>"]
        else:
            lines.append("本轮未关联录屏。")
        lines += ["", "访达按 ⇧⌘G，粘贴完整路径。各项原件路径见下方「人工复核」。"]
    heading = "给分理由" if compact else "给分理由（四句）"
    lines += ["", "## 逐项分数与证据", "",
              f"| 编号与项目 | 维度 | 权重 | 初评 | 证据类型 | 人话版给分证据 | {heading} | 原件链接 |",
              "|---|---|---:|---:|---|---|---|---|"]
    ws = weights(specs)
    details, causes = [], {}
    humans = human_scores(state)
    for rid, spec in specs.items():
        r = rows.get(rid, {})
        title = clean(spec.get("rubric") or spec.get("title") or spec.get("requirement") or
                      spec.get("action") or "").split("：", 1)[0]
        dim = "硬门槛" if hard(spec) else clean(spec.get("dimension", "—"))
        tier = r.get("tier")
        mark = "待核" if tier is None else f"{tier} 档"
        if state.get("workflow") == "2.11" and rid in humans:
            mark += f" → 人工 {humans[rid]} 档"
        focus, more = (selection(r, extras.get(rid), picks.get(rid, ()),pictures=pictures) if compact
                       else (entries(rid, r), []))
        refs = [ref_link(original(root, state, k), v) for k, v in focus]
        hint = f"<br>另 {len(more)} 份见下方「{rid}」" if more else ""
        kind = basis(r)
        follow = clean(r.get("review") or r.get("follow") or spec.get("action") or "按本项锚点复核原件。")
        reason = clean(reasons.get(rid) or r.get("why") or r.get("gap") or "本版尚未取得可定位的依据")
        body = human_text(r, "<br><br>") if tier is not None else reason + "<br>" + follow
        lines.append(f"| **{rid}** {title} | {dim} | {ws.get(rid, '—')} | **{mark}** | {kind} | "
                     f"{body} | {reason if tier is not None else '—'} | {'<br>'.join(refs) or '—'}{hint} |")
        details += [f"### {rid}　{title} · {mark} · {kind}", ""]
        if pictures:
            from html import escape
            for name,label in focus:
                if visual.still(name):
                    path = escape(str(original(root, state, name)),quote=True)
                    display = escape(str(publication.staged(root,state,rid,name)),quote=True)
                    details += [f'<a href="{path}"><img src="{display}" width="210" alt="{escape(clean(label),quote=True)}"></a>',"",
                                "截图　" + clean(label),""]
            if rid in inventory["no_visual"] and r:
                details += ["本项未附独立截图或连续视频，以下为文字与原件记录。",""]
            if r.get("visual_gap"):
                details += ["画面限制　"+clean(r["visual_gap"]),""]
        if tier is not None:
            details += ["**人话版给分证据**", "", human_text(r, "\n\n"), "",
                        "档位要求 · " + clean(spec["anchors"][str(tier)]), ""]
        else:
            details += [reason, ""]
        for name,note in r.get("external",{}).items():
            details += ["跨应用动作　" + clean(name) + " · " + clean(note),""]
        if rid in humans:
            details += [f"**人工定档　{humans[rid]} 档**", ""]
        if r.get("facts"):
            details+=["**判档依据　"+clean(r["assessment"])+"**",""]
            for key,fact in r["facts"].items():
                rec=fact["record"]
                details+=["- "+clean(key)+"　"+clean(rec["finding"])]
                for name,label in (("equivalent","等效依据"),("attempts","已试"),("limit","受限"),("resume","恢复")):
                    if rec.get(name):
                        details.append("  - "+label+"　"+clean(rec[name]))
                if key in r.get("stand",{}):
                    voice=r["stand"][key]
                    details+=["  - 待用户终审。助手意见 "+clean(voice["assistant"])+" · "+clean(voice["gap"])+
                              "。主评意见 "+clean(voice["lead"])]
            details+=[""]
        elif rid in plan:
            rule, trial = plan[rid], r.get("tier3", {})
            details += ["**三档复查　" + trial.get("outcome","未完成") + "**　" +
                        "、".join(rule["types"]), "", "三档要求 · " + clean(spec["anchors"]["3"]), ""]
            if trial:
                details += ["尝试 · " + clean(trial["action"]), ""]
                for check in trial["checks"]:
                    order = " → ".join(map(str,check.get("order",[])))
                    number = "第 " + str(check["round"]) + " 轮" if "round" in check else ""
                    where = " ".join(filter(None,(check.get("target"),number,check["at"],order)))
                    position = (ref_link(original(root,state,check["file"]),where)
                                if check["file"] in r.get("evidence",{}) else clean(where)+" · 原件待核")
                    details.append("- " + position + "　" + clean(check["result"]))
                details.append("")
                if trial.get("proof"):
                    proof = trial["proof"]
                    start, stop = proof["lines"]
                    ref = ref_link(original(root,state,proof["file"]),f"源码 {start}–{stop} 行")
                    # Verify pre-v5 sealed editions against their original bytes.
                    label = (sampling(trial["checks"],rule) if state.get("report_version",0)>=5 else
                             f"实际抽测 {len(trial['checks'])} 次")
                    details += [f"**推断**　{label}。{ref}　" + clean(proof["rule"]),
                                "", "未实测部分 · " + clean(r["inferred"]), ""]
                if trial.get("reason"):
                    details += ["阻断 · " + clean(trial["reason"]) + "。复核 · " + clean(trial["next"]), ""]
            elif rule["method"]:
                details += ["待核 · " + clean(rule["method"]), ""]
        if state.get("workflow") == "2.11":
            for entry in state.get("feedback", []):
                if entry["id"] == rid:
                    ref = ref_link(entry["file"], "反证原件") if entry.get("file") else ""
                    details += ["人工复核 · " + clean(entry["note"]) + " " + ref, ""]
        if not classic:
            refs = [ref + "  \n  " + finder(original(root, state, k))
                    for ref, (k, _) in zip(refs, focus)]
        details += ["**复核入口**　" + follow, "", *["- " + ref for ref in refs], ""]
        if more:
            details += [f"<details><summary>{rid} · 其余 {len(more)} 份原件</summary>", ""]
            for k, v in more:
                path = original(root, state, k)
                details += ["- " + ref_link(path, v) + "  \n  " + finder(path)]
            details += ["", "</details>", ""]
        if r.get("cause"):
            causes.setdefault(clean(r["cause"]), []).append(rid)
    lines += ["", "## 人工复核", "", *details]
    if causes:
        lines += ["## 相关现象与原因", "", *[f"- {'、'.join(ids)}　{s}" for s, ids in causes.items()], ""]
    revisions = [x for x in state["changes"] if x[1].get("tier") is not None]
    if revisions or state.get("feedback"):
        lines += ["## 改判与人工反证", ""]
        for rid, old, at in revisions:
            before = f"{old['tier']} 档"
            lines.append(f"- {at}　{rid} 上一版 {before} · {basis(old)}　" + clean(old.get("why") or old.get("gap")))
            if state.get("workflow") == "2.11":
                for name, label in old.get("evidence", {}).items():
                    if name.startswith("evidence/snapshots/"):
                        lines.append("  - " + ref_link(original(root,state,name), label))
        for item in state.get("feedback", []):
            mark = f"定为 {item['tier']} 档" if item.get("tier") is not None else "反馈"
            ref = " · " + ref_link(item["file"], "反证原件") if item.get("file") else ""
            if item.get("unavailable"):
                ref = " · 反证原件待核"
            elif item.get("file") and state.get("publication_version"):
                ref += " · SHA-256 " + item["sha"]
            lines.append(f"- {item['at']}　{item['id']} 人工{mark}　{clean(item['note'])}{ref}")
        lines.append("")
    if state.get("previous"):
        lines += [ref_link(root / state["previous"], "续评前的报告"), ""]
    lines += ["## 交接", "", clean(state.get("note") or stage), "",
              ref_link(root/"review/rubric.json", "冻结量表")+" · "+ref_link(root/"review/state.json", "逐项记录和修订历史")]
    return "\n".join(lines)+"\n"
