"""Single-product review, with 2.9 compatibility for existing workspaces."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import review_origin as origin
import review_objections as objections
import review_signals as signals
import review_publication as publication
import review_report as report
import review_visual as visual
import tier3_review as t3
from eval_experience import safe_record
from rubric_ids import canonical_id, coverage, hard as is_gate, index_rubrics
from classify_deductive import top_three

LIMIT = 10800
AUDIT_VERSION = 3
LEGACY = "mobile-review/2.9"
FORMAT = "mobile-review/2.10"


def hard(spec):
    return is_gate(spec) or spec.get("hard_gate") is True


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def text(s):
    return isinstance(s, str) and bool(s.strip())


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path, expected=None):
    def unique(pairs):
        d = {}
        for k, v in pairs:
            need(k not in d, "重复键 "+k)
            d[k] = v
        return d
    data = sys.stdin.read().encode("utf-8") if path == Path("-") else path.read_bytes()
    if expected is not None:
        need(hashlib.sha256(data).hexdigest() == expected, "记录已修改")
    return json.loads(data, object_pairs_hook=unique)


def write(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        out.write(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1))
    os.replace(out.name, path)


def now():
    return time.time()


def stamp(t):
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def capture_end(state):
    if state["format"] == LEGACY:
        return state["deadline"] - min(1200, (state["deadline"]-state["start"])/5)
    return state["deadline"]


def clock(state):
    start, end = state["start"], state["deadline"]
    t = now()
    need(0 < end-start <= LIMIT and t >= state["updated"] >= start, "时钟或期限异常")
    cutoff = capture_end(state)
    return max(0, cutoff-t), max(0, end-t)


@lru_cache(maxsize=1024)
def proof_hash(path, size, mtime_ns, ctime_ns):
    # Repeated references to the same video need only one read per invocation.
    return sha(path)


def evidence_path(root, name, state):
    if state.get("audit_version"):
        need(origin.canonical(name), "原件须用规范相对路径，去掉重复分隔符和点目录")
    source = text(name) and name.startswith("source/") and state.get("source")
    need(source or (text(name) and name.startswith("evidence/")), "须指向 evidence/ 原件或已指定的 source/ 源码")
    p = report.original(root, state, name)
    need(p.is_relative_to(Path(source) if source else root/"evidence"), "原件路径越界")
    need(p.resolve() == p and p.is_file() and p.stat().st_size, "原件缺失或路径异常")
    info = p.stat()
    when = info.st_mtime
    if not source:
        windows = state.get("windows", []) + [[state["start"], capture_end(state)]]
        paused = any(lo < when < hi for lo, hi in state.get("closed_intervals", []))
        need(not paused and when <= now()+1 and any(lo <= when <= hi for lo, hi in windows), "原件不在本轮时间内")
    return p, info


def evidence(root, name, state):
    p, info = evidence_path(root, name, state)
    digest = proof_hash(p, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    if state.get("audit_version") and name.startswith("evidence/snapshots/"):
        need(p.parent.parent==root/"evidence/snapshots" and p.parent.name==digest,"快照内容与固化摘要不符")
    return digest


def keep_proof(root, name, label, state):
    from review_snapshot import mutable, pin
    if mutable(name, label) and name not in (state.get("identity") or {}).get("files", {}):
        path, info = evidence_path(root, name, state)
        try:
            saved, expected = pin(root, path, info)
            if evidence(root, saved, state) != expected:
                raise ValueError("同内容快照校验异常")
            return saved, label + " · 快照 " + path.name, expected
        except (OSError, ValueError) as exc:
            # Do not reject a valid original because a copy was impossible.
            label += f" · 快照未保存，沿用原件（{exc}）"
    return name, label, evidence(root, name, state)


def rubric(path):
    data, ids, error = index_rubrics(read(path))
    need(not error, error)
    return data


def bind(root, state, args):
    need(not state.get("identity"), "已绑定，禁止换包")
    artifact = args.artifact.resolve(strict=True)
    digest = sha(artifact)
    need(all(s.startswith("evidence/") for s in (args.identity, args.raw)), "安装证明须来自本轮 evidence/")
    proof = evidence(root, args.identity, state)
    raw = evidence(root, args.raw, state)
    doc = read(root/args.identity, proof)
    ident = doc["identity"]
    need(doc["serial"] == state["serial"], "设备 serial 不一致，核对本轮机位")
    need(doc["pkg"] == state["pkg"], "包名 pkg 不一致，核对本轮目标包")
    from review_hap import verify_bind
    need(ident["match"] is True and (verify_bind(root,state,args,ident,digest) if ident.get("method")=="hdc-fresh"
                                     else ident["installed_sha"] == ident["eval_sha"]),
         "安装记录未确认匹配，核对回读与送装记录")
    need(ident["eval_sha"] == digest,
         f"--artifact 摘要 {digest[:12]} 与 eval_sha {str(ident['eval_sha'])[:12]} 不一致，"
         "先核本地路径，传本轮实际安装件，勿直接重装")
    need(raw != proof and artifact.stat().st_size > 0, "须有独立安装原始记录和产物")
    state["identity"] = dict(artifact=str(artifact),sha=digest,record=args.identity,
                             files={args.identity:proof,args.raw:raw})


def validate_global(root, state, *, deep=True):
    need(state["format"] in (LEGACY, FORMAT) and state["root"] == str(root), "工作区不匹配")
    path = root/"review/rubric.json"
    need(sha(path) == state["rubric_sha"], "冻结量表变化")
    if state.get("tier3_policy") and state.get("tier3_plan"):
        need(state["tier3_policy"]["plan_sha256"]==t3.fingerprint(state["tier3_plan"]),"冻结三档计划摘要不符")
    ident = state.get("identity")
    if ident and deep:
        need(sha(Path(ident["artifact"])) == ident["sha"], "绑定产物有变化")
        for name, expected in ident["files"].items():
            need(evidence(root, name, state) == expected, "安装证据有变化")
    return rubric(path)


def gap(reason, follow):
    return dict(tier=None, gap=reason, follow=follow)


def attempt(root, state, spec, row, record, aliases=None):
    rid = canonical_id(spec.get("rubric-id", spec.get("id")))
    plan = state.get("tier3_plan", {}).get(rid)
    need(plan, "本项无三档复查规则")
    return t3.validate(root, plan, row, record, aliases, (state.get("identity") or {}).get("files", {}),
                       state.get("source"), strict=bool(state.get("audit_version")))


def item(root, state, spec, row, *, capture=False, aliases=None, preview=False):
    need(isinstance(row, dict), "须为单项记录")
    tier = row.get("tier")
    if tier is None:
        need(text(row.get("gap")) and text(row.get("follow")), "缺原因或补法")
        result = gap(row["gap"], row["follow"])
        if not row.get("evidence"):
            return result
    else:
        anchors = spec.get("anchors")
        need(type(tier) is int and isinstance(anchors, dict) and text(anchors.get(str(tier))),
             "量表无对应档位")
        need(text(row.get("why")), "缺具体判断依据")
        result = dict(tier=tier, why=row["why"])
        if state["format"] == FORMAT:
            for key in ("observed", "inferred"):
                if key in row:
                    need(text(row[key]), f"{key} 须有具体内容，未用到的段落直接省略")
                    result[key] = row[key]
            if hard(spec) and "inferred" in result:
                need("observed" in result, "硬门槛只能按实测判定，未测请保留原件")
                # Extra caveats must never become gate evidence or invalidate a measured gate.
                row = dict(row, review=" ".join(filter(None, (
                    "仅供复核，未参与硬门槛判档。" + result.pop("inferred"), row.get("review")))))
            if "observed" not in result and "inferred" not in result:
                # Keep the old one-sentence input usable without calling a guess a measurement.
                result["observed" if hard(spec) else "inferred"] = row["why"]
    gate = state["format"] == FORMAT and hard(spec)
    need(gate or state.get("identity"), "尚未核验安装身份")
    files = row.get("evidence")
    need(isinstance(files, dict) and files and all(text(note) for note in files.values()),
         "缺原件或查看说明")
    saved, hashes = {}, {}
    strict = state.get("audit_version")
    declared = row.get("external",{}) if strict else {}
    need(isinstance(declared,dict) and all(k in files and t3.detail(v) for k,v in declared.items()),
         "external 按本项原件路径写明跨应用动作和目标")
    for name, label in files.items():
        original = name
        need(gate or name not in state["identity"]["files"], "身份材料不可充当业务证据")
        if strict:
            binding = origin.check(root,state,name,gate,declared.get(name),
                                   None if capture else row.get("receipts",{}).get(name))
        if capture and not preview and state.get("workflow") == "2.11":
            name, label, digest = keep_proof(root, name, label, state)
        else:
            digest = evidence(root, name, state)
        if strict:
            if binding:
                result.setdefault("receipts",{})[name] = binding
                if capture:
                    origin.remember(state,name,binding)
            if original in declared:
                result.setdefault("external",{})[name] = declared[original]
            if not gate:
                need(digest not in state["identity"]["files"].values(), "身份材料不可充当业务证据")
        if aliases is not None:
            aliases[original] = name
        saved[name] = saved[name] + " / " + label if name in saved else label
        hashes[name] = digest
    result.update(evidence=saved, hashes=hashes)
    materials = [k for k in saved if k.startswith("evidence/")]
    if strict and not gate and tier==3 and materials:
        need(any(not origin.capture_receipt(root,result,k) for k in materials),
             "采集回执不能单独证明业务三档，请引用有效的运行原件")
    if strict and gate and tier is not None:
        need(t3.attempted(result.get("observed")), "硬门槛需要本轮实测结果，未测、未触发或仅有计划不能判档")
        identity = state.get("identity") or {}
        need(any(origin.gate_material(root,identity,k,hashes[k]) and not origin.capture_receipt(root,result,k)
                 for k in materials),"硬门槛须有本轮实测原件，单凭身份记录不能判档")
    if state["format"] == FORMAT and result.get("observed"):
        # A source file alone cannot demonstrate runtime behaviour.
        if not any(k.startswith("evidence/") for k in files):
            need(not gate, "硬门槛需本轮检查结果，不能只靠源码推测")
            result["inferred"] = " ".join(filter(None, (result.pop("observed"), result.get("inferred"))))
    if tier is not None:
        for key in ("cause", "review", "visual_gap"):
            if text(row.get(key)):
                result[key] = row[key]
        if state.get("workflow") == "2.11" and (text(row.get("issue")) or row.get("issue") is False):
            result["issue"] = row["issue"]
    if not capture and row.get("facts"):
        for key in ("facts","assessment","stand"):
            if key in row:
                result[key]=row[key]
    if not capture and "media_order" in row:
        result["media_order"]=visual.check_order(result,row["media_order"])
    if not capture and "checked_media" in row:
        result["checked_media"] = visual.check_order(result,row["checked_media"])
    if not capture and "tier3" in row:
        result["tier3"] = attempt(root, state, spec, result, row["tier3"])
    return result


def intact(root, state, spec, row):
    try:
        return item(root, state, spec, row) == row
    except (ValueError, OSError, TypeError):
        return False


def unmet_gates(state,specs,*,root=None):
    if state.get("format")!=FORMAT or not state.get("audit_version"):
        return []
    waiting = []
    for rid,spec in specs.items():
        if not hard(spec):
            continue
        row = state["items"].get(rid,{})
        if rid in state.get("gate_pending",{}) or (row.get("tier") or 0)<2:
            waiting.append(rid)
        elif root is not None and state["audit_version"]>=2:
            base = {k:v for k,v in row.items() if k!="tier3"}
            if not intact(root,state,spec,base):
                waiting.append(rid)
    return waiting


def record_items(root, state, specs, batch, *, preview=False, prepared=None):
    """Validate an entire batch. A preview may not pin files or mutate live records."""
    if preview:
        from copy import deepcopy
        state=deepcopy(state)
    need(isinstance(batch, dict) and batch, "需按量表 ID 提交")
    errors = {}
    entries = batch.items()
    waiting = None
    if state["format"] == FORMAT:
        entries = sorted(entries, key=lambda pair: not hard(specs.get(pair[0], {})))
    for rid, row in entries:
        if rid not in specs:
            errors[rid] = "未知量表项"
            continue
        gate = state["format"] == FORMAT and hard(specs[rid])
        if not gate:
            if waiting is None:
                # All gate entries were processed first. Recheck their base once for this batch.
                waiting = unmet_gates(state,specs,root=root)
            if waiting:
                errors[rid] = "先实测通过硬门槛 " + "、".join(waiting) + "，业务项未入账"
                continue
            if isinstance(row,dict) and "_bundle" in row:
                from review_bundle import stamp as draft_stamp
                row=dict(row)
                expected=row.pop("_bundle")
                try:
                    need(expected==draft_stamp(root,state,rid,row),"原件、回执或本题判档已变化，请重新核对 bundle")
                except (ValueError, TypeError, KeyError, OSError, AttributeError) as exc:
                    errors[rid]=str(exc)
                    continue
        # Never infer a grade by parsing prose. A malformed replacement grade suspends
        # the prior pass until the operator submits a valid correction.
        explicit = gate and isinstance(row,dict) and "tier" in row
        invalid_grade = explicit and (type(row["tier"]) is not int or
                                      str(row["tier"]) not in specs[rid].get("anchors",{}))
        reported_failure = explicit and not invalid_grade and row["tier"] in (0,1)
        measured_failure = False
        previous = state["items"].get(rid)
        annotate = isinstance(row,dict) and bool(row) and set(row) <= {"review","visual_gap","checked_media"}
        illustrate = isinstance(row,dict) and "add_media" in row and set(row) <= {"add_media","visual_gap","checked_media"}
        attach = isinstance(row, dict) and "tier3" in row and set(row) <= {"tier3","review","checked_media"}
        aliases = {}
        upgrade = False
        decision = None
        try:
            if isinstance(row,dict) and "recheck" in row and not reported_failure and not invalid_grade:
                from counter_review import check
                need(set(row)=={"recheck"},"复判须与首次反例分开提交，改判请按原规则重交本题")
                trial,decision=check(state,specs[rid],rid,row["recheck"])
                row,attach={"tier3":trial},True
            from review_decision import prepare as decide, enabled as fact_mode
            if isinstance(row,dict) and ("facts" in row or "amend" in row or "stand" in row):
                need(fact_mode(state),"按事实判档须 v3.3 受管新单")
                result=decide(root,state,specs[rid],rid,row,preview)
                measured_failure=reported_failure
            elif illustrate:
                need(previous and previous.get("tier") is not None and intact(root,state,specs[rid],previous),
                     "补画面前须有原件有效的判档")
                media = row["add_media"]
                need(isinstance(media,dict) and media and all(n.startswith("evidence/") and visual.image_or_movie(n) for n in media),
                     "add_media 只接收截图或视频及说明")
                draft = dict(previous, evidence={**previous["evidence"], **media})
                draft.pop("checked_media",None)
                if "visual_gap" in row:
                    draft["visual_gap"] = row["visual_gap"]
                result = item(root,state,specs[rid],draft)
            elif attach:
                base = {k:v for k,v in (previous or {}).items() if k != "tier3"}
                need(base.get("evidence") and intact(root,state,specs[rid],base),
                     "只补三档记录须有完整原件，新增原件请重交本项")
                result = dict(previous)
                if "review" in row:
                    need(text(row["review"]) and previous.get("tier") is not None, "复核建议要有已判记录和内容")
                    result["review"] = row["review"]
            elif annotate:
                need(previous and previous["tier"] is not None and
                     all(text(v) for k,v in row.items() if k!="checked_media"),
                     "补充说明须有已判记录和具体内容")
                if "checked_media" in row:
                    need(intact(root,state,specs[rid],previous),"原件发生变化，请重新核对本项")
                result = dict(previous, **row)
            else:
                result = item(root, state, specs[rid], row, capture=True, aliases=aliases, preview=preview)
                # Evidence and the observation have passed. Curation can no longer veto a stop.
                measured_failure = reported_failure
                if previous and state.get("visual_review"):
                    # A routine rewrite must not silently detach stills or recordings.
                    # A reviewer can explicitly retire a wrong match without deleting the original.
                    omit = row.get("retire_media", [])
                    need(isinstance(omit,list) and all(isinstance(k,str) and k in previous.get("hashes",{})
                         and visual.image_or_movie(k) for k in omit), "retire_media 需列出原项中的画面路径")
                    for k, label in previous.get("evidence",{}).items():
                        if (not visual.image_or_movie(k) or k in omit or k in result.get("hashes",{})
                                or result.get("tier") is None):
                            continue
                        try:
                            if evidence(root,k,state) == previous["hashes"][k]:
                                result["evidence"][k] = label
                                result["hashes"][k] = previous["hashes"][k]
                                for key in ("receipts","external"):
                                    if k in previous.get(key,{}):
                                        result.setdefault(key,{})[k] = previous[key][k]
                        except (ValueError,OSError):
                            pass
                if (previous and previous["tier"] == 2 and result["tier"] == 3
                        and top_three(specs[rid]) and intact(root, state, specs[rid], previous)):
                    upgrade = True
                    for field in ("evidence", "hashes", "receipts", "external"):
                        if field not in previous:
                            continue
                        old = {k:v for k,v in previous[field].items()
                               if not (state.get("visual_review") and k in row.get("retire_media",[]))}
                        if old:
                            result[field] = {**old, **result.get(field,{})}
            if "checked_media" in row:
                need(result.get("tier") is not None,"核图须有已判记录")
                result["checked_media"] = visual.check_order(result,row["checked_media"],aliases)
            if "tier3" in row and not (hard(specs[rid]) and result["tier"] in (0,1)):
                result["tier3"] = attempt(root, state, specs[rid], result, row["tier3"], aliases)
        except (ValueError, OSError, TypeError) as exc:
            errors[rid] = str(exc)
            if measured_failure:
                result.pop("checked_media",None)
                result["visual_gap"] = "核图待修。" + str(exc)
            elif reported_failure or invalid_grade:
                result = gap("硬门槛更正待核。" + str(exc), "核实本轮实测与原件后重交门槛判档")
                state.setdefault("gate_pending",{})[rid] = dict(tier=row["tier"], reason=str(exc), at=stamp(now()))
            elif rid in state["items"]:
                errors[rid] += "，本次更正未采纳，保留原记录"
                continue
            elif isinstance(row,dict) and ("facts" in row or "amend" in row or "stand" in row):
                # A rejected draft is neither a judgement nor a substantiated unknown.
                continue
            else:
                result = gap(str(exc), "复核本项原始记录与锚点")
        import review_opens
        if review_opens.enabled(state):
            # Preserve presentation order only. This is shared by put, confirm and amendments.
            if result.get("checked_media"):
                result["media_order"]=result.pop("checked_media")
            if not preview:
                review_opens.stamp(state,rid,result,now())
        if gate and result["tier"] is not None:
            state.get("gate_pending",{}).pop(rid,None)
        if previous and previous != result:
            if upgrade:
                state.setdefault("bases", {})[rid] = len(state["changes"])
            elif not annotate and not attach and not illustrate:
                state.get("bases", {}).pop(rid, None)
            state["changes"].append([rid, previous, stamp(now())])
        state["items"][rid] = result
        if decision is not None and rid not in errors:
            from review_objections import digest
            state["counter_reviews"][rid].update(decision=decision,revision=digest(result),at=stamp(now()))
        if preview and prepared is not None and rid not in errors:
            prepared[rid] = result
        if state["format"] == FORMAT and previous != result:
            state["latest"] = dict(id=rid, at=stamp(now()), tier=result["tier"],
                                   previous=previous.get("tier") if previous else None,
                                   kind=report.basis(result))
            if state.get("workflow") == "2.11" and not annotate:
                if "first_pass" in state and previous:
                    state["last_revisit"] = now()
                elif len(state["items"]) == len(specs):
                    state.setdefault("first_pass", now())
        if hard(specs[rid]) and result["tier"] in (0, 1):
            state["halt"] = rid
            break
    from counter_review import stage
    stage(state)
    if "depth_pilot" in state and len(state["items"]) == len(specs):
        # Reuse revision history. No per-item completion flags or extra command.
        state["depth_pilot"].setdefault("after_initial", len(state["changes"]))
    return errors


def verify_files(root, state, specs):
    changed = {}
    for rid, row in state["items"].items():
        if row["tier"] is None and not row.get("evidence"):
            continue
        try:
            need(item(root, state, specs[rid], row) == row, "证据摘要已变化")
        except (ValueError, OSError, TypeError) as exc:
            changed[rid] = str(exc)
    return changed


def clean(s):
    return " ".join(str(s).split()).replace("|", "／").replace("<","&lt;").replace(">","&gt;")


def render(root, state, specs, classic=False, compact=True):
    if state["format"] == FORMAT:
        body=report.render(root, state, specs, stamp, classic=classic, compact=compact)
        if state.get("verification") and not state.get("halt"):
            from review_verification import appendix
            body+=appendix(state["verification"])
        return body
    extras = {} if classic else report.extra_clips(root)

    def link(path, label):
        return report.link(path, label, classic)

    def references(rid, row):
        items = row.get("evidence", {}).items() if classic else report.ordered(row, extras.get(rid))
        return "<br>".join(link(root/k,v) + ("" if classic else "<br>" + report.finder(root/k).replace("|", "&#124;")) for k,v in items)
    rows = state["items"]
    marks = Counter(x["tier"] for x in rows.values() if x["tier"] is not None)
    scored = sum(marks.values())
    elapsed = max(0, int(state["updated"]-state["start"]))
    lines = [f"# {clean(state['model'])} · 移动端测评复核稿", "",
             f"本轮已用 {elapsed//60} 分 {elapsed%60} 秒。",
             f"已判 {scored}/{len(specs)} 项，待核 {len(specs)-scored} 项。待核不计零分，不外推总分。",
             "建议档分布  "+"  ".join(f"{k} 档 {v} 项" for k,v in sorted(marks.items())),
             "", f"开工 {stamp(state['start'])} · 截止 {stamp(state['deadline'])}",
             f"最近保存 {stamp(state['updated'])} · "+("已收尾" if state.get("closed") else "滚动稿，到期以最后记录为准"),
             "", "供人工逐项复核。正式验收另行标注。"]
    if state.get("halt"):
        rid = state["halt"]
        row = rows[rid]
        return f"# 硬门槛停手通知 · {rid}\n\n{clean(row['why'])}\n\n"+"\n".join(
            link(root/p,n) for p,n in row["evidence"].items())+"\n"
    if state.get("report_version") == 2:
        counts = coverage(specs, (rid for rid,row in rows.items() if row["tier"] is not None))
        summary = counts["assessment"]
        if counts["business_total"]:
            summary += " · 业务项已判 {business_judged}/{business_total}（不含硬门槛）".format(**counts)
        lines.insert(2, "**" + summary + "**")
    if state.get("identity"):
        identity = state["identity"]  # Legacy report data.
        lines += ["", f"机位 {clean(state['serial'])} · {clean(state['pkg'])} · SHA256 `{identity['sha']}`",
                  "  ".join(link(root/k,Path(k).name) for k in identity["files"])]
    else:
        lines.append("尚未完成身份核验，所有项待核。")
    lines += ["", "| 项目 | 建议档 | 观察和判据 | 原件及查看位置 | 待核与补法 |",
              "|---|---|---|---|---|"]
    causes, review = [], []
    for rid, spec in specs.items():
        row = rows.get(rid, gap("本轮无可核记录", "按量表操作补取直接证据"))
        title = clean(spec.get("rubric") or spec.get("dimension") or spec.get("action") or "")
        name = ("硬门槛 " if hard(spec) else "")+rid+" "+title
        tier = row["tier"]
        if tier is None:
            reason = clean(row["gap"])+"。"+clean(row["follow"])
            refs = references(rid, row)
            lines.append(f"| {name} | 待核 | — | {refs or '—'} | {reason} |")
            review.append(rid+" "+reason)
            continue
        refs = references(rid, row)
        anchor = clean(spec["anchors"][str(tier)])
        why = clean(row["why"])+"<br>档位要求 · "+anchor
        note = clean(row.get("review",""))
        lines.append(f"| {name} | {tier} | {why} | {refs} | {note} |")
        if row.get("cause"):
            causes.append(rid+" "+clean(row["cause"]))
        if note:
            review.append(rid+" "+note)
    for name, entries in (("缺陷与根因", causes), ("优先复核", review)):
        lines += ["", "## "+name, ""]+["- "+x for x in (entries or ["无已登记项"])]
    lines += ["", "## 质量与交付", "", clean(state.get("note","尚未收尾")),
              "", link(root/"review/rubric.json","冻结量表")+" · "+link(root/"review/state.json","逐项记录与摘要")]
    return "\n".join(lines)+"\n"


def save(root, state, specs):
    from counter_review import stage
    stage(state)
    from review_verification import enabled, project
    if enabled(state):
        project(root,state)
    state["report_version"] = (5 if state.get("workflow") == "2.11" else 3) if state["format"] == FORMAT else 2
    # Share only the IDs with the assistant's read-only index. No scoring input.
    if state.get("workflow") == "2.11" and "first_pass" in state:
        state["tier3_scope"] = tier3_scope(state, specs)
    if state.get("tier3_plan"):
        state["tier3_gate"] = t3.summary(state)
    state["updated"] = now()
    if state["format"] == FORMAT and state.get("closed"):
        state.setdefault("closed_at", min(state["updated"], state["deadline"]))
    folder = root/"review"
    terminal = state.get("closed") or state.get("halt")
    if terminal and state.get("visual_review"):
        state["publication_version"] = 3 if state.get("report_only") else 2
    publish = state.get("visual_review") and terminal
    view = publication.project(root,state,stage=True) if publish else state
    body = render(root,view,specs)
    write(folder/"state.json", state)
    write(folder/"state.sha256", sha(folder/"state.json"))
    write(folder/"review.md",body)
    if state.get("flow"):
        from review_attention import sync
        try:
            sync(root,state,specs)
        except (ValueError,KeyError,OSError,TypeError,AttributeError) as exc:
            # Sidecar failure cannot prevent the rolling draft or deadline publication.
            write(folder/"flow-error.txt",str(exc))
    if terminal and state.get("task_clock"):
        from review_task_time import change
        change(root,state,specs,seal=True)
    if publish and state.get("report_only"):
        publication.published(root,view)
    elif publish:
        publish_gallery(root,state,specs,view=view)
    elif not state.get("report_only") and (folder/"visual.html").is_file():
        # A reopened or amended draft cannot leave a previously finalised score on screen.
        import review_gallery
        review_gallery.notice(root,"# 本版已更新\n\n请查看最新逐项原稿。图文版将在交稿时刷新。\n")


def publish_gallery(root,state,specs,labels=None,*,view=None):
    """Share publication and failure handling between manual, stop, deadline and feedback."""
    import review_gallery
    warning = root/"review/gallery-error.txt"
    try:
        result = review_gallery.generate(root,state,specs,labels,view=view)
        warning.unlink(missing_ok=True)
        return result
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,RecursionError,RuntimeError) as exc:
        # Reject invalid new input without dropping the last valid supplements.
        if labels is not None:
            publish_gallery(root,state,specs,view=view)
            raise
        try:
            write(warning,str(exc)[:300])
            body = (root/"review/review.md").read_text() if state.get("halt") else (
                    "# 图文版待核\n\n未能完成图文校验，请查看最新原稿。不要沿用此前的图文版。\n")
            review_gallery.notice(root,body)
        except OSError:
            pass
        return dict(blocked="图文版待核，请查看 review/gallery-error.txt",read_first=str(root/"review/review.md"))


def user_controls(root):
    return (root/"review/.user-control").exists()


def manual_stop_pending(root):
    """A live feedback writer holds this lock. A stale file cannot stop future work."""
    path = root/"review/.manual-stop.lock"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        return True
    try:
        with path.open("rb") as signal_file:
            fcntl.flock(signal_file,fcntl.LOCK_SH|fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


@contextmanager
def review_writer(root,args):
    """Signal an explicit hard stop before waiting for a running command to relinquish the writer."""
    if getattr(args,"device_only",False):
        need(not manual_stop_pending(root),"正在停手，禁止设备操作")
        yield
        return
    stop = args.command=="stop" and text(args.note)
    if args.command=="feedback" and args.tier in (0,1):
        state,specs = snapshot(root)
        stop = feedback_intent(state,specs,args)
    with (root/".review.lock").open("a") as writer:
        if not stop:
            fcntl.flock(writer,fcntl.LOCK_EX|fcntl.LOCK_NB)
            need(not manual_stop_pending(root),"正在登记人工硬门槛停手，暂停写入")
            yield
            return
        path = root/"review/.manual-stop.lock"
        need(not path.is_symlink() and (not path.exists() or path.is_file()),"人工停手信号路径异常")
        with path.open("a") as request:
            fcntl.flock(request,fcntl.LOCK_EX)
            fcntl.flock(writer,fcntl.LOCK_EX)
            # dispatch re-reads the state under the normal writer lock before applying feedback.
            yield


def handoff(root, state, args):
    """Local only. Never run the note, probe devices, or change a grade or clock."""
    flag, note = root/"review/.user-control", root/"review/restore.txt"
    if text(args.restore):
        write(note, args.restore.strip())
    if args.release:
        need(text(state["serial"]) and text(state["pkg"]) and stamp(state["deadline"]),"请先核实机位与交接记录")
        flag.unlink(missing_ok=True)
    return dict(user=user_controls(root), serial=state["serial"], pkg=state["pkg"],
                artifact=(state.get("identity") or {}).get("artifact"),
                source=state.get("source"), deadline=stamp(state["deadline"]),
                report=str(root/"review/review.md"),
                restore=note.read_text() if note.is_file() and not note.is_symlink() else "")


def execute(root, state, args, specs):
    need(not user_controls(root), "用户正在手测，停止设备操作")
    need(not manual_stop_pending(root),"人工硬门槛停手，停止设备操作")
    need(text(args.node) and args.cmd and args.seconds > 0, "缺节点名、命令或时限")
    runs = state["runs"]
    need(state.get("flow") or sum(x["node"] == args.node and x["exit"] != 0 and not x.get("handoff") for x in runs) < 2,
         "本节点已失败两次，记缺口并继续其他项")
    seconds = min(args.seconds, clock(state)[0])
    need(seconds > 0, "已到收尾时间")
    if getattr(args,"id",None):
        from review_task_time import change
        change(root,state,specs,args.id)
    start = now()
    code, handed, stopped = 1, False, False
    channel, paused = (), False
    try:
        env = os.environ.copy()
        env.pop("MOBILE_REVIEW_RUN",None)
        if state.get("batch_checks") and getattr(args,"id",None):
            channel = os.pipe()
            os.set_blocking(channel[0],False)
            env["MOBILE_REVIEW_RUN"] = json.dumps(dict(root=str(root),id=args.id[0],node=args.node,pid=os.getpid(),
                                                       pause_fd=channel[1],
                                                       until=min(start+seconds,capture_end(state))))
            env["MOBILE_REVIEW_SCRIPTS"] = str(Path(__file__).resolve().parent)
        permit=None
        if state.get("flow"):
            from review_flow_io import run_permit
            permit=run_permit(root,state,specs,args)
        try:
            p = subprocess.Popen(args.cmd, start_new_session=True,env=env,pass_fds=channel[1:])
        except OSError:
            if permit:
                from review_flow_io import not_launched
                not_launched(root,state,permit)
            raise
        try:
            until = time.monotonic() + seconds
            while True:
                try:
                    code = p.wait(timeout=min(.25, max(0, until-time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    handed = user_controls(root)
                    stopped = manual_stop_pending(root)
                    if handed or stopped or time.monotonic() >= until:
                        raise
        except BaseException as exc:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            if not isinstance(exc, subprocess.TimeoutExpired):
                raise
            code = 130 if handed or stopped else 124
        if channel and code==3:
            try:
                paused = os.read(channel[0],2)==b"P"
            except BlockingIOError:
                pass  # An ordinary program exiting 3 is still a failed command.
    except OSError as exc:
        print(exc, file=sys.stderr)
    finally:
        for fd in channel:
            os.close(fd)
    runs.append(dict(node=args.node, at=start, seconds=round(now()-start,3), exit=0 if paused else code,
                     **({"paused":True} if paused else {}),
                     **({"manual_reason":args.manual_reason.strip()} if getattr(args,"manual_reason",None) else {}),
                     **({"ids":args.id} if getattr(args,"id",None) else {}),
                     **({"handoff":True} if handed else {}), **({"human_stop":True} if stopped else {})))
    checkpoint = None
    if state.get("batch_checks") and getattr(args,"id",None):
        from review_checkpoints import recent
        latest = recent(root,state,[args.id[0]],args.node).get("repeat_progress",{}).get(args.id[0])
        if latest and latest["updated"]>=start:
            checkpoint = latest["status"]
            if state.get("flow"):
                from review_flow_io import checkpoint as flow_checkpoint
                flow_checkpoint(root,state,args.id[0],latest)
            runs[-1]["checkpoint"] = {k:latest[k] for k in
                ("status","total","attempted","confirmed","unconfirmed","checkpoints","first_verified_s",
                 "template","mode","template_to_first_s")
                if k in latest}
    outcome = checkpoint or ("暂停" if paused else "完成")
    if code and not paused:
        outcome = f"退出 {code}"
    safe_record(root,args.node,outcome,now()-start)
    return code


def start(root, args):
    t = now()
    begin = datetime.fromisoformat(args.started_at).timestamp() if args.started_at else t
    need(0 < args.minutes <= 180 and begin <= t < begin+args.minutes*60, "开始时间或总预算无效")
    need(all(text(x) for x in (args.model,args.serial,args.pkg)), "模型、机位与包名必填")
    need(not (root/"preflight-manifest.json").exists() and not (root/"preflight/attempts.jsonl").exists(),
         "已有正式链或台账，不能覆盖")
    source = args.source.resolve(strict=True) if args.source else None
    if source:
        need(source.is_dir() and source.parent != source, "--source 指向本产物的源码目录")
    original = args.rubric.read_bytes()
    specs = rubric(args.rubric)
    need(sha(args.rubric) == hashlib.sha256(original).hexdigest(), "量表正在变化")
    plan,policy = t3.load_plan(specs,args.rubric,hashlib.sha256(original).hexdigest())
    board=None
    if getattr(args,"flow",None) or getattr(args,"requirements",None):
        import review_requirements as req
        from review_flow import Board
        need(args.flow,"同版已审件只可用于状态机单")
        src=req.freeze(specs,hashlib.sha256(original).hexdigest())
        board=Board.new(specs,plan or {})
        if getattr(args,"requirements",None):
            board.apply(req.unpack(src,read(args.requirements)))
    folder = root/"review"
    folder.mkdir()
    (root/"evidence").mkdir(exist_ok=True)
    frozen = folder/"rubric.json"
    frozen.write_bytes(original)
    state = dict(format=FORMAT, workflow="2.11", audit_version=AUDIT_VERSION, root=str(root), model=args.model, serial=args.serial, pkg=args.pkg,
                 rubric_sha=sha(frozen), start=begin, deadline=begin+args.minutes*60, updated=t,
                 items={}, runs=[], changes=[], judge=args.judge, visual_review=True, media_curation=True,
                 source=str(source) if source else None)
    from review_guidance import location
    state["guide_file"] = str(location(args.rubric,state["rubric_sha"]))
    if plan:
        state.update(tier3_plan=plan,tier3_policy=policy)
        write(folder/"tier3-plan.md",t3.plan_text(specs,plan,state["rubric_sha"],policy))
    if getattr(args, "depth_pilot", False):
        import depth_pilot
        state["depth_pilot"] = depth_pilot.start(specs)
    state["workflow_release"]="2.31.0"
    state["batch_first"]=1
    state["batch_checks"]=1
    # Preserve this choice through resume and feedback. Prior jobs keep their original editions.
    state["report_only"]=True
    state["task_clock"]=1
    if getattr(args,"flow",None):
        from review_flow_io import start as flow_start
        flow_start(root,state,specs,args.flow,board=board)
    safe_record(root,"开工","完成")
    save(root,state,specs)
    return state, specs


def snapshot(root, *, deep=False):
    folder = root/"review"
    for path in (folder, folder/"state.json", folder/"state.sha256", folder/"rubric.json"):
        need(not path.is_symlink(), "复核记录路径异常")
    try:
        state = read(folder/"state.json", (folder/"state.sha256").read_text())
    except ValueError:
        # A reader can catch the two atomic renames mid-save. Never accept a bad digest.
        time.sleep(.02)
        state = read(folder/"state.json", (folder/"state.sha256").read_text())
    return state, validate_global(root, state, deep=deep)


def tier3_scope(state, specs):
    """Audit scope, not a count of failed or untested items. Edits do not prove a test."""
    if state.get("workflow") != "2.11" or "first_pass" not in state or state.get("halt"):
        return []
    fixed = report.human_scores(state)
    out = []
    for rid, spec in specs.items():
        if rid in fixed or hard(spec) or not top_three(spec):
            continue
        row = state["items"].get(rid, {})
        tier = row.get("tier")
        if tier == 2 or (tier == 3 and row.get("inferred")):
            out.append(rid)
    return out


def progress(state, specs):
    collect, left = clock(state)
    rows = state["items"]
    phase = ("硬门槛停手" if state.get("halt") else "已收尾" if state.get("closed")
             else "已到期" if not left else "整理交付" if not collect
             else "取证与判档" if state.get("identity") else "核验身份")
    if state.get("closed") or state.get("halt"):
        collect = left = 0
    pending = [rid for rid in specs if rows.get(rid, {}).get("tier") is None]
    missing = [rid for rid in specs if rid not in rows]
    counts = coverage(specs, set(specs).difference(pending))
    if state.get("expired") and not state.get("halt"):
        phase = "到点已交稿 · 等待用户决定是否续评"
    elif state.get("closed") and not state.get("halt"):
        phase += " · " + counts["assessment"]
    if state["format"] == FORMAT:
        counts.update(report.summary(state, specs), judge=state.get("judge"), latest=state.get("latest"))
        if state.get("halt"):
            counts.update(score=None, revised_score=None)
    last_failed = state["runs"] and state["runs"][-1]["exit"] != 0
    if (collect > 0 and state.get("identity") and counts["business_judged"] < counts["business_total"]
            and (last_failed or pending != missing or not counts["business_judged"])):
        counts["hint"] = ("手操可达路径，已有材料支持的项先给初评，标清实测和推测。"
                          if state["format"] == FORMAT else "先手操或核已有原件。")
    scope = tier3_scope(state, specs)
    if scope:
        counts["tier3_scope"] = scope
    if scope and not state.get("tier3_plan"):
        label = "三档复查范围 " + "、".join(scope) + "。"
        if collect > 0:
            counts["hint"] = (("先补能判的缺口。" if pending else "") + label +
                              "逐项核实三档条件，沿用有效实测、反例或具体阻断。有可测项就继续，仅写补法不能算完成。")
        else:
            if state.get("closed") and not state.get("expired"):
                phase = "已交稿 · 需核对三档依据"
            counts["hint"] = label + "验收时核对实测、反例、阻断和未完项。已判数不代表复查完成。"
    if state.get("tier3_plan") and not state.get("halt"):
        audit = counts["tier3_gate"] = t3.summary(state)
        counts["tier3_guide"] = str(Path(state["root"])/"review/tier3-plan.md")
        if state.get("user_stop"):
            phase = "用户叫停 · 已交当版"
        elif state.get("closed") and not state.get("expired"):
            phase = "已收尾 · 三档复查记录齐备"
        if audit["pending"] and collect > 0 and "first_pass" in state:
            phase = "三档复查" if not pending else "补缺与三档复查"
        counts["hint"] = t3.status_text(state, audit)
        if collect > 0 and audit["pending"] and "first_pass" in state:
            counts["hint"] += "。有可测项就继续，按 tier3_guide 补 put。"
    if state.get("gate_pending") and not state.get("halt"):
        if collect > 0:
            phase = "硬门槛更正待核"
        counts.update(gate_pending=state["gate_pending"],score=None,revised_score=None)
        counts["hint"] = "硬门槛更正待核，先核原件和实测记录，暂不接收业务项。"
    if "depth_pilot" in state and collect > 0 and not state.get("gate_pending"):
        import depth_pilot
        plan = counts["depth_pilot"] = depth_pilot.suggest(state, specs)
        if plan["revisiting"] and state.get("identity") and plan["candidates"]:
            phase = "补缺与三档复测" if pending else "三档复测"
            rid = plan["candidates"][0]
            method = "用局部脚本抓时机" if rid in plan["script_first"] else "按三档锚点补证"
            counts["hint"] = (counts.get("hint", "先补能判的缺口。" if pending else "") +
                              f"建议 {rid} {method}。有新证据可取就继续到截止，无需预留写报告时间。")
    return dict(phase=phase, deadline=stamp(state["deadline"]), capture_end=stamp(capture_end(state)),
                remaining=int(left), collect=int(collect), pending=pending, **counts,
                gaps=len(pending)-len(missing), unrecorded=len(missing))


def expire(root, state, specs):
    """Publish the existing draft. A missing device or media file must not block handoff."""
    if (state["format"] != FORMAT or state.get("halt") or state.get("closed")
            or clock(state)[1] > 0):
        return False
    state.update(closed=True, expired=True, note="已按截止时的现有记录交稿，未追加取证或重跑。等待用户决定是否继续。")
    save(root, state, specs)
    safe_record(root, "到点交稿", progress(state, specs)["assessment"], state["deadline"]-state["start"])
    return True


def resume(root, state, args):
    need(state.get("closed") and not state.get("halt") and text(args.note), "仅用户明确决定后可续评已交稿且未停手的本版")
    t = now()
    if args.keep_deadline:
        need(state.get("workflow") == "2.11" and not state.get("expired") and args.minutes is None
             and "closed_at" in state and state["closed_at"] <= t < state["deadline"],
             "原时限续评仅限提前收尾的 2.11 轮，不能加时")
        minutes = 0
    else:
        need(state.get("expired"), "提前交稿仅可在原时限内用 --keep-deadline 继续")
        minutes = args.minutes if args.minutes is not None else round((state["deadline"]-state["start"])/60)
        need(0 < minutes <= 180, "续评时长不超过 180 分钟")
    history = state.setdefault("continuations", [])
    old = f"review/before-resume-{len(history)+1}.md"
    need(not (root/old).exists(), "续评前的报告已存在，保留原件")
    write(root/old, (root/"review/review.md").read_text())
    if args.keep_deadline:
        state.setdefault("closed_intervals", []).append([state["closed_at"], t])
    else:
        state.setdefault("windows", []).append([state["start"], state["deadline"]])
        state.update(start=t, deadline=t+minutes*60)
    history.append(dict(at=stamp(t), minutes=minutes, note=args.note))
    state.pop("closed_at", None)
    state.pop("user_stop", None)
    state.pop("publication_version",None)
    state.update(updated=t, expired=False, closed=False,
                 previous=old, note="用户同意续评。"+args.note)


def feedback_intent(state,specs,args):
    need(state["format"] == FORMAT and not state.get("halt"), "当前版本不可追加复核")
    need(args.id in specs and text(args.note), "需要量表 ID 和用户原话")
    need(args.tier is None or str(args.tier) in specs[args.id]["anchors"], "量表无对应档位")
    return hard(specs[args.id]) and args.tier in (0,1)


def feedback(root, state, specs, args):
    stop = feedback_intent(state,specs,args)
    entry = dict(id=args.id, at=stamp(now()), tier=args.tier, note=args.note)
    if state.get("workflow") == "2.11":
        entry["initial_tier"] = state["items"].get(args.id, {}).get("tier")
    if text(getattr(args, "issue", None)):
        entry["issue"] = args.issue
    if args.file:
        try:
            path = args.file.resolve(strict=True)
            need(path.is_file() and path.stat().st_size, "反证文件不存在或为空")
            entry.update(file=str(path), sha=sha(path))
        except (OSError,RuntimeError,ValueError) as exc:
            if not stop:
                raise
            entry.update(unavailable=str(args.file),attachment_error=str(exc)[:300])
    state.setdefault("feedback", []).append(entry)
    if stop:
        state["halt"] = args.id
        state["human_halt"] = entry
    state["latest"] = dict(id=args.id, at=entry["at"], kind="人工复核", tier=args.tier)
    before = state["items"].get(args.id, {})
    label = f"{before['tier']} 档" if before.get("tier") is not None else "未判"
    new = f" · 用户定为 {args.tier} 档" if args.tier is not None else ""
    return f"原判 {label}（{report.basis(before)}）{new} · {args.note}"


def finish(root, state, specs, note, *, user_stop=False):
    if user_stop:
        need(text(note), "需要用户明确叫停的原话")
        state.update(closed=True, note=note, user_stop=dict(at=stamp(now()),note=note))
        return {}
    from counter_review import stage
    stage(state)
    from review_verification import enabled, project
    if enabled(state):
        project(root,state,strict=True)
    errors = verify_files(root, state, specs)
    for rid, reason in errors.items():
        state["changes"].append([rid,state["items"][rid],stamp(now())])
        if reason.startswith("三档复查 · ") and "tier3" in state["items"][rid]:
            # The attempt may be invalid while the original observation is intact.
            base = {k:v for k,v in state["items"][rid].items() if k != "tier3"}
            if intact(root,state,specs[rid],base):
                state["items"][rid] = base
                continue
        index = state.get("bases", {}).pop(rid, None)
        base = state["changes"][index][1] if index is not None else None
        if base and intact(root, state, specs[rid], base):
            add = f"三档原件失效（{reason}），复核新增证据。"
            state["items"][rid] = dict(base, review=base.get("review", "") + add)
        elif state["items"][rid]["tier"] is None:
            row = state["items"][rid]
            state["items"][rid] = gap("原件失效，需重核。" + row["gap"], row["follow"])
        else:
            state["items"][rid] = gap(reason,"复核对应原件")
    if any(row.get("facts") for row in state["items"].values()) and (
            not text(note) or note=="按逐项原件和复核入口核对本版。"):
        errors["value"]="提前交稿请用 --note 写明再测无法改变判断的理由"
    waiting = unmet_gates(state,specs)
    for rid in waiting:
        errors.setdefault(rid,"硬门槛尚未实测通过，请核实实测原件")
    if state.get("tier3_plan"):
        pending = t3.summary(state)["pending"]
        if pending:
            for rid in pending:
                errors.setdefault(rid,"尚无有效三档结论，按操作表补本项 tier3")
            return errors
    if waiting:
        return errors
    if state.get("flow"):
        from review_attention import check_finish
        errors.update(check_finish(root,state))
        import review_opens
        required=review_opens.gaps(state.get("verification",{}).get("lead_views",{}))
        if (review_opens.enabled(state) and required and errors==required and text(note)
                and not user_controls(root) and not manual_stop_pending(root)):
            state["pending_open_finish"]=dict(note=note,revision=review_opens.intent(state,note))
            return {}
        if errors:
            return errors
    state.update(closed=True, note=note)
    return errors


def upgrade_open_review(root, state, specs):
    """Keep frozen work, time and scores. Archive only attempts needing new evidence."""
    if (state.get("workflow")!="2.11" or state.get("closed") or state.get("halt")
            or state["format"]!=FORMAT or (state.get("audit_version",0)>=AUDIT_VERSION and state.get("tier3_plan"))):
        return
    old = state.get("tier3_plan",{})
    if old and state["rubric_sha"] not in t3.PROFILES:
        plan = old
        digest = t3.fingerprint(plan)
        policy = dict(source="沿用原冻结计划",sha256=digest,plan_sha256=digest)
    else:
        plan,policy = t3.load_plan(specs,digest=state["rubric_sha"])
    state["audit_version"] = AUDIT_VERSION
    if plan:
        state.update(tier3_plan=plan,tier3_policy=policy,tier3_compat=True)
        write(root/"review/tier3-plan.md",t3.plan_text(specs,plan,state["rubric_sha"],policy))
    for row in [*state["items"].values(),*(entry[1] for entry in state["changes"])]:
        for name,binding in row.get("receipts",{}).items():
            origin.remember(state,name,binding)
    for rid,row in list(state["items"].items()):
        # Migrate the base independently, including rows with no third-tier record.
        try:
            base = {k:v for k,v in row.items() if k!="tier3"}
            candidate = item(root,state,specs[rid],base)
            need(candidate.get("hashes")==row.get("hashes"),"原件摘要变化")
        except (ValueError,OSError,TypeError,KeyError) as exc:
            state.setdefault("upgrade_notes",{})[rid]=str(exc)
            continue  # Never bless new bytes with the previous grade.
        if "tier3" in row:
            try:
                candidate["tier3"] = attempt(root,state,specs[rid],candidate,row["tier3"])
            except (ValueError,OSError,TypeError,KeyError) as exc:
                state.setdefault("upgrade_notes",{})[rid]=str(exc)
                state["changes"].append([rid,row,stamp(now())])
        state["items"][rid]=candidate


def dispatch(root, a):
    cmd = a.command
    deferred = []
    rejected = {}
    rc, errors = 0, {}
    projected = None
    folder = root/"review"
    proof_hash.cache_clear()
    if cmd == "init":
        state, specs = start(root, a)
    else:
        state, specs = snapshot(root)
        collect, left = clock(state)
        expire(root, state, specs)
        if cmd=="confirm":
            from review_drafts import confirm
            a.payload,rejected=confirm(root,state,specs,a)
            cmd="put"
        if cmd in ("put","finish","bind","run"):
            upgrade_open_review(root,state,specs)
        if cmd == "verify":
            need(state.get("closed") and not state.get("halt"), "未完成复核收尾")
            validate_global(root, state)
            need(not verify_files(root,state,specs), "交付后原件变化")
            if not state.get("expired") and not state.get("user_stop"):
                if state.get("audit_version",0)>=2:
                    need(not unmet_gates(state,specs),"提前交稿前硬门槛未通过")
                if state.get("tier3_plan"):
                    need(not t3.summary(state)["pending"], "提前交稿缺少有效三档复查记录")
            for entry in state.get("feedback", []):
                if entry.get("file"):
                    need(sha(Path(entry["file"])) == entry["sha"], "人工反证原件有变化")
            if state.get("publication_version"):
                projected = publication.published_view(root,state)
                need(not (projected.get("_primary_issues") or projected.get("_new_issues")
                          or projected.get("_edition_changed")
                          or (not state.get("report_only") and (folder/"gallery-error.txt").exists())),
                     "展示材料缺失或变化，请核对 status 并用 " + ("repair" if state.get("report_only") else "gallery") + " 重建")
            saved = (folder/"review.md").read_text()
            need(saved == render(root,state,specs) or saved == render(root,state,specs,compact=False)
                 or saved == render(root,state,specs,classic=True)
                 or (state.get("tier3_compat") and state.get("expired")
                     and saved == render(root,dict(state,tier3_plan={}),specs)),
                 "报告与记录不一致")
        elif cmd == "resume":
            validate_global(root, state)
            resume(root, state, a)
            upgrade_open_review(root,state,specs)
            save(root, state, specs)
            safe_record(root, "用户决定续评", a.note)
        elif cmd == "feedback":
            correction = feedback(root, state, specs, a)
            save(root, state, specs)
            safe_record(root, "人工复核 "+a.id, correction)
        elif cmd != "status" and not (cmd in ("finish","stop") and state.get("expired")):
            need(not state.get("closed") and not state.get("halt"), "已收尾或停手，查看 review/review.md")
            need(left > 0, "已达总时限，停止操作，使用滚动稿")
            if cmd in ("bind","run"):
                need(collect > 0, "收尾期只允许整理已有证据")
            if cmd == "bind":
                bind(root,state,a)
            elif cmd == "run":
                if getattr(a,"id",None):
                    from review_timeline import context
                    a.id=context(specs,a.id)
                if state.get("batch_first"):
                    from review_batch import before_run
                    before_run(root,state,specs,a)
                rc = execute(root,state,a,specs)
            elif cmd == "put":
                from review_drafts import defer
                if state.get("workflow_release"):
                    a.payload,deferred=defer(root,state,specs,a.payload)
                if a.payload or not (deferred or rejected):
                    validation_start=now()
                    errors = record_items(root,state,specs,a.payload)
                    if state.get("workflow_release")=="3.3.1":
                        state.setdefault("validation_spans",[]).append(dict(start=validation_start,end=now(),
                                                                          ids=list(a.payload),retry=bool(errors)))
                errors.update(rejected)
                if state.get("workflow_release"):
                    from review_insights import record
                    record(state,specs,a.payload,errors,deferred,via=a.command)
                rc = 1 if errors else 0
            elif cmd in ("finish","stop"):
                if cmd=="finish":
                    validate_global(root, state)
                errors = finish(root, state, specs, a.note, user_stop=(cmd=="stop"))
                from review_opens import pending
                rc = 0 if state.get("closed") or (not errors and pending(state)) else 1
            if not clock(state)[1] and state["format"] == FORMAT:
                # Do not commit late changes or lose the last valid report to a slow hash.
                if cmd != "run":
                    state, specs = snapshot(root)
                    errors = {}
                    rc = 0
                expire(root, state, specs)
            else:
                if cmd != "run":
                    need(clock(state)[1] > 0, "到期，仅使用上次滚动稿")
                from review_verification import enabled,commit_early
                if cmd=="finish" and enabled(state) and state.get("closed"):
                    changed=commit_early(root,state,specs)
                    if changed:
                        errors.update(changed)
                        rc=1
                        state.pop("closed",None)
                        state.pop("note",None)
                        save(root,state,specs)
                else:
                    save(root,state,specs)
                if cmd=="put" and not state.get("halt") and state.get("task_clock"):
                    from review_task_time import change
                    accepted={k for k in a.payload if k not in errors and k not in deferred
                              and state["items"].get(k,{}).get("tier") is not None}
                    change(root,state,specs,accepted=accepted)
                if cmd in ("finish","stop") and state.get("closed"):
                    safe_record(root,"用户叫停" if cmd=="stop" else "收尾",
                                a.note if cmd=="stop" else progress(state,specs)["assessment"],
                                state["updated"]-state["start"])
    result = dict(kind="review", formal=False, root=str(root), report=str(folder/"review.md"),
                  model=state["model"], **progress(state,specs), errors=errors,
                  halt=state.get("halt"), closed=bool(state.get("closed")),
                  expired=bool(state.get("expired")))
    if cmd=="run" and rc and state.get("workflow")=="2.11" and state["runs"]:
        last=state["runs"][-1]
        if last["exit"] and not (last.get("handoff") or last.get("human_stop")):
            try:
                signals.update(root,state,rid="run",kind="命令异常",details=last)
            except (OSError,ValueError,KeyError,TypeError,RuntimeError):
                result["tool_warning"]="命令异常回报未保存，交回时说明。"
    result.update(signals.summary(root,state))
    if state.get("workflow")=="2.11" and cmd in ("put","status","finish","resume","run"):
        from review_drafts import after_put, queue
        if cmd=="put" and (state.get("workflow_release") or a.command=="confirm") and not (state.get("halt") or state.get("closed")):
            after_put(root,state,specs,a.payload,errors,result,confirmed=a.command=="confirm")
            if deferred:
                result["deferred"]=deferred
        result.update(queue(root,state,specs))
    if cmd in ("init","resume") and state.get("workflow")=="2.11":
        import review_methods
        result.update(review_methods.guide(state,specs))
    if state.get("guide_file") and not (state.get("closed") or state.get("halt")) and (
            cmd in ("init","status","resume") or
            (cmd=="put" and any(hard(specs.get(k,{})) for k in a.payload) and not unmet_gates(state,specs))):
        from review_guidance import view
        result["guidance"]=view(state,specs)
    if state.get("visual_review"):
        terminal = state.get("closed") or state.get("halt")
        if projected is None:
            projected = publication.published_view(root,state) if terminal else state
        result["visual"] = visual.summary(projected,specs)
        if terminal:
            result.update(publication.entry_points(root,projected))
        if cmd=="init" and state.get("media_curation"):
            result["screenshot_requirements"] = {rid:visual.picture_requirements(specs[rid])
                                                for rid in result["visual"]["screenshot_required"]}
        if result["visual"]["review_needed"]:
            result["visual_hint"] = ("仅核对本地材料，列明缺图与缺录。不要再采集。" if
                state.get("closed") or state.get("halt") or user_controls(root) or not result["collect"] else
                "按题核实关键画面，主会话交接时核打开记录。无需声明、等待或重交。" if state.get("workflow_release")=="3.3.1" else
                "核对 no_screenshot、no_recording 和 unchecked。按量表留图，逐件目验后用 checked_media 排序。缺口写 visual_gap。")
    if cmd == "finish" and rc:
        result["blocked"] = ("硬门槛尚未实测通过，请核实本轮原件。" if unmet_gates(state,specs) else
                             "三档复查未完成，仍可在原截止前继续 put。" + t3.instructions())
    if user_controls(root):
        result["hint"] = "用户接管中。停止一切设备操作，计时与本地记录照常。"
        result["user_control"] = True
    elif cmd in ("init", "status", "resume") and result["collect"] > 0:
        from review_capture import hints
        plan = hints(specs, list(dict.fromkeys(result["pending"] + result.get("visual",{}).get("review_needed",[]))))
        if plan:
            from review_verification import enabled
            if enabled(state):
                plan["hint"]="本机授权后由受管动作自动起录和留图。逐项核对原片，缺授权报主会话。"
            result["capture"] = plan
    if state.get("tier3_plan"):
        result["tier3_policy"] = state.get("tier3_policy") or dict(source="历史冻结计划",
                sha256=t3.fingerprint(state["tier3_plan"]),warning="早期记录未保存策略文件摘要")
        if state.get("upgrade_notes"):
            result["upgrade_notes"] = {k:v for k,v in state["upgrade_notes"].items()
                                       if k in result.get("tier3_gate",{}).get("pending",[])}
    if cmd in ("init","status","resume"):
        timed = state.get("depth_pilot", {}).get("script_first", [])
        result["tier3_hints"] = t3.hints(state.get("tier3_plan",{}),timed)
        if timed and cmd=="init":
            result["hint"] = "script_first 各项先认路，手操赶不上时直接用局部脚本，核实动作确在窗口内生效。"
    if getattr(a, "view", False):
        try:
            from review_session import launch
            result["view"] = launch(root)
        except (OSError, RuntimeError, ValueError) as exc:
            result["view_warning"] = f"视件启动失败，逐项保存照常。{exc}"
    if state.get("flow") and cmd in ("init","resume") and not state.get("closed"):
        try:
            from review_session import launch_timer
            result["timer"]="视件" if result.get("view") else launch_timer(root)
        except (OSError,RuntimeError,ValueError) as exc:
            result["timer_warning"]=f"独立计时未核实，原交稿线不变，请主会话核查。{exc}"
    if cmd == "status" and (folder/"view.url").is_file():
        result["view"] = (folder/"view.url").read_text().strip()
    if state.get("workflow_release") and cmd in ("status","put","init","run","resume","finish","verify"):
        if state.get("batch_first") and cmd=="status":
            from review_batch import summary
            result["batch_review"]=summary(root,state,specs)
        if state.get("batch_checks") and cmd in ("run","status"):
            from review_checkpoints import recent
            result.update(recent(root,state,a.id[:1] if cmd=="run" and a.id else (),a.node if cmd=="run" else None))
        from review_insights import receipt
        receipt(root,state,specs,result,getattr(a,"id",None),node=cmd in ("status","put","resume"),
                submitted=(list(a.payload)+list(deferred)+list(rejected) if cmd=="put" and isinstance(getattr(a,"payload",None),dict) else None),
                close=cmd in ("verify","finish"))
    if state.get("flow"):
        from review_attention import attach
        if cmd=="run":
            last=state["runs"][-1]
            current=last.get("checkpoint")
            if current:
                result["status"]=f'{current["status"]}，已核 {current["confirmed"]}，待核 {current["unconfirmed"]}'
            elif rc:
                result["status"]=f"外部命令退出 {rc}，核实发令状态"
        attach(root,state,specs,result,{"init":"first","status":"status","put":"grade",
                                      "finish":"close","stop":"close","resume":"recover",
                                      "run":"exception" if rc else "continue"}.get(cmd,"continue"))
        if cmd=="finish" and rc and result.get("attention",{}).get("open"):
            current=result["attention"].get("verification")
            if current and set(current["open"])=={"sweep"}:
                result["blocked"]="仅余原助手按本版查漏，保留当前现场。到点交当版。"
            elif current and current["open"] and set(current["open"])<=set(current["audit_due"]):
                result["blocked"]="原助手正在核查或待收件。先查复核回执，不重复业务操作。到点交当版。"
            else:
                result["blocked"]="仍有可执行项，核对 errors 与 attention。到点交当版。"
        from review_attention import present
        result=present(root,state,specs,result,cmd)
        from review_opens import enabled as receipt_mode, pending as waiting_for_reads
        if receipt_mode(state) and result.get("visual_hint"):
            result["visual_hint"]="已引用的画面由主会话核主评打开记录。不要自报、反复提交或因回执未到补采。"
        if receipt_mode(state) and waiting_for_reads(state):
            result.update(awaiting_open_check=True,
                          handoff="已暂存提前交稿请求，尚未封稿。正常交还主会话核打开记录，无需另发消息、等候或重交。")
    print(json.dumps(result,ensure_ascii=False),file=sys.stderr if cmd=="run" else sys.stdout)
    return 2 if state.get("halt") else rc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True,type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init")
    for opt in ("model","serial","pkg"):
        p.add_argument("--"+opt,required=True)
    p.add_argument("--rubric",type=Path,required=True)
    p.add_argument("--minutes",type=int,default=180)
    p.add_argument("--started-at",help="actual task start, ISO 8601")
    p.add_argument("--source",type=Path,help="本产物源码根，原件可用 source/相对路径")
    p.add_argument("--judge",help="T3 指派的评分模型，与被测产物 --model 分开")
    p.add_argument("--view",action="store_true",help="启动本机视件和到点交稿计时，允许逐题反证，评分只读")
    p.add_argument("--depth-pilot", action="store_true", help="仅本次试用短时操作脚本提示及三档复测建议")
    p.add_argument("--flow",choices=("observe","enforce"),help="新单状态机，旁路观察或受管放行")
    p.add_argument("--requirements",type=Path,help="可选，同版已复核的 flow export 文件")
    import review_attention
    review_attention.args(sub.add_parser("flow",help="当前目标、例外、恢复与原件适用性"))
    from review_launch import arguments as launch_args
    launch_args(sub.add_parser("launch",help="启动已绑定 Android 包或核对未决冷启"))
    sub.add_parser("ready",help="只核授权机位冷启动和用户状态").add_argument("device",choices=("hdc","adb"))
    p=sub.add_parser("dismiss",help="仅在未决操作被外部弹窗遮挡时，核实并关闭明确的取消按钮")
    p.add_argument("device",choices=("hdc",))
    for option in ("op","tree","package","control"):
        p.add_argument("--"+option,required=True)
    p = sub.add_parser("task",help="查看逐题时间。手操前 --id 标当前题，离开时 --pause")
    p.add_argument("--brief",action="store_true",help="仅显示本题行动、时间、模板与提示")
    p.add_argument("--device",choices=("hdc","adb"),help="独立手操时为批量候选题准备单次函数入口")
    clock_group=p.add_mutually_exclusive_group()
    clock_group.add_argument("--id")
    clock_group.add_argument("--pause",action="store_true")
    p=sub.add_parser("script",help="受限 Python 脚本，本机位逐步采集和核对")
    p.add_argument("device",choices=("adb","hdc"))
    p.add_argument("--id",required=True)
    p.add_argument("--input",type=Path,default=Path("-"))
    p=sub.add_parser("package",help="只读回核对本机单一 APK 或 HAP，显式允许时仅安装尚不存在的包")
    p.add_argument("device",choices=("adb","hdc"))
    p.add_argument("--artifact",type=Path,required=True)
    p.add_argument("--install",action="store_true")
    p = sub.add_parser("bind")
    p.add_argument("--artifact",type=Path,required=True)
    p.add_argument("--identity",required=True)
    p.add_argument("--raw",required=True)
    p = sub.add_parser("run")
    p.add_argument("--node",required=True)
    p.add_argument("--external",action="store_true",help="一次受看护的外部命令，内部子步不可管，运行后须读回")
    p.add_argument("--manual-reason",help="本题单次命令或另用脚本的具体原因，不含凭证")
    p.add_argument("--id",action="append",help="本次受管操作的主要题号")
    p.add_argument("--seconds",type=int,default=300)
    p.add_argument("cmd",nargs=argparse.REMAINDER)
    import review_template
    review_template.arguments(sub.add_parser("repeat",help="本单首例转为可编辑批量脚本，只生成，不执行"))
    sub.add_parser("put").add_argument("--input", type=Path, default=Path("-"), help="默认从标准输入读一项")
    p = sub.add_parser("draft",help="查看本题候选，或用 put 格式保存未确认草稿。可只补变化字段")
    p.add_argument("--id",action="append")
    p.add_argument("--input",type=Path,help="按题号给稿，- 从标准输入读")
    p.add_argument("--reset",action="store_true",help="用输入重写对应草稿")
    p.add_argument("--extend",action="store_true",help="增量补本题已判业务项，保留原判和原件供核对")
    p.add_argument("--discard",action="store_true",help="放弃所选未交草稿，不动原件")
    p.add_argument("--from-id",action="append",help="本轮其他题的候选原件")
    p.add_argument("--file",action="append",help="补充本轮手操原件或采集回执")
    p.add_argument("--marker",action="append",help="指定本单标记的编号")
    p = sub.add_parser("mark",help="标记关键时刻，可稍后关联本轮题号与原件")
    p.add_argument("note")
    p.add_argument("--id",action="append")
    p.add_argument("--file",action="append")
    p = sub.add_parser("frames",help="按实际视频秒数抽取候选帧，原片仍须回看")
    p.add_argument("video")
    p.add_argument("--at",type=float,nargs="+")
    p = sub.add_parser("confirm",help="用 draft 回执核对原件后正式提交")
    p.add_argument("tokens",nargs="+",metavar="题号=token")
    p.add_argument("--viewed",action="store_true",help="已逐件目验所选的完整画面，含保留的旧附件")
    sub.add_parser("status").add_argument("--id",action="append",help="查看当前题的三档、证据和顺路动作")
    p = sub.add_parser("inbox", help="默认仅查工具回报。收到专项委托后可按编号核查反证")
    p.add_argument("--ref", action="append", help="助手交办的反证编号，可重复指定")
    sub.add_parser("methods",help="本轮方法和本题适配字段").add_argument("--id")
    sub.add_parser("guide",help="逐题核对冻结要求与可选共用提示").add_argument("--id",action="append")
    p=sub.add_parser("targets",help="从手操首例的本单界面树提取候选对象，供后续按状态定位")
    p.add_argument("--tree",required=True)
    p.add_argument("--match",default="")
    p.add_argument("--point",nargs=2,type=int,metavar=("X","Y"))
    from review_actions import arguments
    arguments(sub.add_parser("act",help="本单读树或一个明确动作。已绑定的硬门槛也可用"))
    p=sub.add_parser("segment",help="主评确认首例后按本单对象连续操作，逐步留证，不写分")
    p.add_argument("device",choices=("adb","hdc"))
    p.add_argument("--id",required=True,action="append")
    p.add_argument("--input",type=Path,default=Path("-"))
    p=sub.add_parser("bundle",help="按题核对本单原件与动作，预检主评选定的草稿，不提交")
    p.add_argument("--id",required=True,action="append")
    p.add_argument("--part",action="append",help="指定 part-…，默认同题分段")
    p.add_argument("--file",action="append",help="手操原件或受管采集回执的相对路径")
    p.add_argument("--from-id",action="append",help="取本单另一题已登记的有效原件供选")
    p.add_argument("--input",type=Path,help="只用本批候选短号填入 put 记录，- 读标准输入")
    p.add_argument("--emit",action="store_true",help="全部预检通过后只输出待提交 JSON")
    p = sub.add_parser("check",help="仅核本包已有原件。缺口通知助手，不判档")
    p.add_argument("--id",required=True)
    p.add_argument("--method",required=True)
    p.add_argument("--input",type=Path,default=Path("-"))
    p = sub.add_parser("report", help="向助手回报脚本故障或隐性偏差，不改判")
    p.add_argument("--id", required=True)
    p.add_argument("--input",type=Path,default=Path("-"))
    for name, help_text in (("finding","提交内部核查意见，保留待核"),("reply","旧入口停用，由项目助手统一答复")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--id", required=True)
        p.add_argument("--ref", required=True)
        p.add_argument("--note", required=True)
    p = sub.add_parser("handoff", help="只读查看交接。显式交机或交还不改变时限和评分")
    ownership = p.add_mutually_exclusive_group()
    ownership.add_argument("--user", action="store_true", help="用户接管，本轮停止设备操作")
    ownership.add_argument("--release", action="store_true", help="用户明确交还后解除接管标记")
    p.add_argument("--restore", help="仅记自定义环境的恢复入口和依赖，无凭证，不自动执行")
    p = sub.add_parser("record", help="在本轮机位短录，和手操并行，不影响判档")
    p.add_argument("device", choices=("adb", "hdc", "window"))
    p.add_argument("--seconds", type=int, default=25)
    p.add_argument("--id",action="append")
    p.add_argument("--mark")
    p.add_argument("--window-id", type=int, help="只能选本单 DevEco 进程的可见窗口")
    p = sub.add_parser("shot", help="取单张设备截图，可相邻读取 UI 树")
    p.add_argument("device", choices=("adb", "hdc"))
    p.add_argument("--tree", action="store_true")
    p.add_argument("--label", default="")
    p.add_argument("--id",action="append")
    p.add_argument("--mark")
    sub.add_parser("repair", help="按本单已登记原件重建终稿或停手通知，不改判档")
    p = sub.add_parser("gallery", help="仅维护旧单已有的图文交付格式")
    p.add_argument("--input", type=Path, help="可选，按题号提供已核实的同轮补充截图和说明")
    sub.add_parser("finish").add_argument("--note", default="按逐项原件和复核入口核对本版。")
    sub.add_parser("stop", help="仅用户明确叫停时交未完稿，保留原话").add_argument("--note", required=True)
    p = sub.add_parser("resume", help="仅用户明确决定后执行")
    p.add_argument("--keep-deadline",action="store_true",help="提前交稿后按用户要求用原时限继续，不增时")
    p.add_argument("--minutes", type=int, help="用户只说继续时沿用上一段上限")
    p.add_argument("--note", required=True)
    p.add_argument("--view", action="store_true")
    p = sub.add_parser("feedback", help="追加用户复核和反证，保留模型原判")
    p.add_argument("--id", required=True)
    p.add_argument("--note", required=True)
    p.add_argument("--tier", type=int)
    p.add_argument("--file", type=Path)
    p.add_argument("--issue", help="有明确人工结论时，按用户原意更新该项短评")
    sub.add_parser("verify")
    # Accept both "review --root R put" and "review put --root R".
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in sub.choices:
        head = argv[:argv.index("--")] if "--" in argv else argv
        for i, opt in enumerate(head):
            if opt == "--root" or opt.startswith("--root="):
                j = i + (2 if opt == "--root" else 1)
                argv = argv[i:j] + argv[:i] + argv[j:]
                break
    a = parser.parse_args(argv)
    if a.command == "run" and a.cmd[:1] == ["--"]:
        a.cmd.pop(0)
    from contextlib import ExitStack
    leases=ExitStack()
    try:
        need(not a.root.is_symlink(),"工作区根目录不能为符号链接，请用本单的真实 root 路径")
        root = a.root.resolve()
        if a.command=="init":
            root.mkdir(parents=True,exist_ok=True)
        takeover = a.command=="handoff" and a.user
        for name in (("review",) if takeover else ("review","evidence",".review.lock")):
            need(not (root/name).is_symlink(),"工作区路径不安全")
        from review_ownership import DEVICES,reserve
        if (a.command in DEVICES or a.command=="finish" or
                a.command=="flow" and a.action in ("resolve","invalidate","scene","watch","plan","path")):
            from review_decision import enabled as current_flow
            if current_flow(snapshot(root)[0]):
                # The device lease is distinct from the rolling grade writer.
                leases.enter_context(reserve(root,a.command))
                a.device_only=a.command in ("act","script","segment","launch")
        if a.command=="launch":
            from review_launch import invoke
            state,specs=snapshot(root,deep=True)
            result=invoke(root,state,specs,a)
            review_attention.attach(root,state,specs,result,"recover")
            print(json.dumps(result,ensure_ascii=False))
            return int(bool(result.get("reason")))
        if a.command=="dismiss":
            from review_flow_io import dismiss
            with review_writer(root,a):
                state,specs=snapshot(root,deep=True)
                result=dismiss(root,state,specs,a)
                review_attention.attach(root,state,specs,result,"recover")
            print(json.dumps(result,ensure_ascii=False))
            return 0
        if a.command=="script":
            from review_script import Controller, program
            with review_writer(root,a):
                state,specs=snapshot(root,deep=True)
                expire(root,state,specs)
                body=program(root,a.input)
                result=Controller(root,state,specs,a.id,a.device).run(body)
                review_attention.attach(root,state,specs,result,"exception" if result.get("reason") else "continue")
                from review_flow_support import offer
                offer(root,state,specs,result)
            print(json.dumps(result,ensure_ascii=False))
            return int(bool(result.get("reason")))
        if a.command=="package":
            from review_package import prepare
            with review_writer(root,a):
                state,specs=snapshot(root,deep=True)
                expire(root,state,specs)
                result=prepare(root,state,a)
                review_attention.attach(root,state,specs,result)
            print(json.dumps(result,ensure_ascii=False))
            return 0 if result["match"] else 1
        if a.command=="ready":
            from review_flow_io import ready
            state,specs=snapshot(root)
            result=ready(root,state,a.device)
            review_attention.attach(root,state,specs,result)
            print(json.dumps(result,ensure_ascii=False))
            return 0 if result["ready"] else 1
        if a.command=="flow":
            payload=read(a.input) if a.input else {}
            with review_writer(root,a):
                state,specs=snapshot(root)
                expire(root,state,specs)
                value=review_attention.invoke(root,state,specs,a,payload)
                from review_verification import enabled
                if enabled(state) and a.action in ("propose","compare","reuse","carry","verify","resolve","restore","invalidate","defer","block","challenge","handle","supplement") and not (state.get("closed") or state.get("halt")):
                    save(root,state,specs)
            print(json.dumps(value,ensure_ascii=False))
            return 0
        if a.command=="task":
            import review_task_time as timing
            state,specs=snapshot(root,deep=False)
            need(timing.enabled(state),"旧单未启用逐题计时")
            need(a.id or not (a.brief or a.device),"--brief 和 --device 需给 --id")
            if a.id is not None or a.pause:
                need(not (state.get("closed") or state.get("halt")) and now()<state["deadline"],"已停手，仅可查时间")
                timing.change(root,state,specs,[a.id] if a.id is not None else [],explicit=True)
            result=(timing.brief(root,state,specs) if a.id or a.pause else timing.snapshot(root,state,specs))
            out = {"task_time":result}
            if a.id and state.get("workflow_release"):
                from review_insights import receipt
                receipt(root,state,specs,out,[a.id],device=a.device)
                if state.get("batch_checks") and not hard(specs[a.id]):
                    out["repeat_hint"]=(f"本机首例核对实际变化后，用 repeat --id {a.id}" if state.get("flow")
                                       else f"批量前用 repeat --id {a.id}，自写动作加 --blank adb 或 --blank hdc")
            if a.brief and state.get("batch_first") and "next_step" in out:
                from review_batch import brief
                out=brief(out)
            review_attention.attach(root,state,specs,out,"switch" if a.id else "continue")
            out=review_attention.present(root,state,specs,out,"task",brief=a.brief)
            print(json.dumps(out,ensure_ascii=False))
            return 0
        if a.command in ("inbox","finding","reply","report","methods","check","guide","targets","bundle"):
            # Discussion stays available even while run owns the judgement writer.
            state, specs = snapshot(root)
            rc=0
            need(a.command!="reply", "仅项目助手从管理入口回复。执行方请用 finding 提交内部核查意见。")
            if a.command=="bundle":
                import review_bundle
                value=review_bundle.build(root,state,specs,a)
                rc=int(bool(value.get("errors")))
                if a.emit:
                    need(not rc,"草稿有误，去掉 --emit 查看逐题提示")
                    print(json.dumps(value["draft"],ensure_ascii=False))
                    return 0
            elif a.command=="targets":
                import review_targets
                need(state.get("workflow")=="2.11","首例定位仅支持本轮日常流程")
                value=review_targets.catalog(root,state,a.tree,a.match,a.point)
            elif a.command=="guide":
                from review_guidance import view
                value=view(state,specs,a.id,detail=True)
            elif a.command in ("methods","check"):
                import review_methods
                need(state.get("workflow")=="2.11","只适用 2.11 轮")
                if a.command=="methods":
                    value=review_methods.guide(state,specs,a.id)
                    if state.get("guide_file"):
                        from review_guidance import view
                        value["guidance"]=view(state,specs,[a.id] if a.id else None,detail=bool(a.id))
                else:
                    value=review_methods.invoke(root,state,specs,a.id,a.method,lambda:read(a.input))
                    rc=0 if value["matched"] else 1
            elif a.command == "report":
                value = dict(reported=signals.report(root,state,a.id,read(a.input)))
                if state.get("flow"):
                    from review_flow_support import reported
                    value.update(reported(root,state,specs,a.id,value["reported"]))
                    review_attention.attach(root,state,specs,value)
            elif a.command == "finding":
                objections.change(root, rid=a.id, ref=a.ref, message=a.note, finding=True)
                value = dict(finding_saved=a.ref,owner="助手")
            elif a.ref is not None:
                value = dict(entries=objections.inbox(root,state,local=True,refs=a.ref))
            else:
                value = {}
                if not signals.summary(root,state).get("tool_warning"):
                    value["reports"]=signals.read(root,state)
            if state.get("workflow_release") and a.command in ("guide","methods","report"):
                from review_insights import receipt
                rid=getattr(a,"id",None)
                receipt(root,state,specs,value,[rid] if isinstance(rid,str) else rid,node=True)
            value.update(signals.summary(root,state))
            value.update(closed=bool(state.get("closed")),
                         halt=state.get("halt"), user_control=user_controls(root), deadline=stamp(state["deadline"]))
            if a.command=="report":
                value=review_attention.present(root,state,specs,value,a.command)
            print(json.dumps(value, ensure_ascii=False))
            return rc
        if a.command == "handoff":
            # Interrupt even when a writer holds the lock or a snapshot has become unreadable.
            if a.user:
                folder = root/"review"
                need(folder.is_dir() and any((folder/n).is_file() and not (folder/n).is_symlink()
                     for n in ("state.json","state.sha256","rubric.json")), "未找到本轮复核目录")
                write(folder/".user-control", stamp(now()))
            try:
                state, specs = snapshot(root)
                if (a.user or a.release) and state.get("task_clock"):
                    from review_task_time import change
                    change(root,state,specs)
                if state.get("flow") and (a.user or a.release):
                    from review_flow_io import handoff as revoke
                    revoke(root,state,a.release)
                details = handoff(root, state, a)
            except (ValueError,OSError,KeyError,TypeError,AttributeError,OverflowError,IndexError,RecursionError) as exc:
                if not a.user:
                    raise
                details = dict(user=True, warning="已接管。交接详情读取失败，核实工作区后再交还。" + str(exc))
            print(json.dumps(details, ensure_ascii=False))
            return 0
        if a.command in ("mark","frames"):
            state,specs=snapshot(root)
            if a.command=="mark":
                from review_timeline import mark
                result=mark(root,state,specs,a.note,a.id,a.file)
            else:
                from review_frames import extract
                result=extract(root,state,a.video,a.at)
                from review_context_media import selected
                selected(root,state,a.video)
            print(json.dumps(result,ensure_ascii=False))
            return 0
        if a.command=="draft" and not a.input and not a.discard:
            from review_drafts import command
            state,specs=snapshot(root)
            result=command(root,state,specs,a)
            print(json.dumps(result,ensure_ascii=False))
            return 1 if result.get("errors") else 0
        if a.command in ("record","shot"):
            from review_capture import capture
            from review_timeline import context
            state,specs = snapshot(root)
            ids=context(specs,a.id,a.mark)
            if state.get("flow") and unmet_gates(state,specs,root=root):
                need(ids and all(hard(specs[k]) for k in ids),"门槛未过，只可指定硬门槛采集")
            if ids:
                from review_task_time import change
                change(root,state,specs,ids)
            # Never hold the judgement/finish lock while recording.
            if a.command == "shot":
                if state.get("flow") and a.tree:
                    from review_flow_io import Operation
                    observer=Operation(root,state,specs)
                result = capture(root,state,a.device,photo=True,tree=a.tree,label=a.label,ids=ids,mark=a.mark)
                from review_context_media import selected
                selected(root,state,result.get("image"))
                if state.get("flow") and a.tree and result.get("tree"):
                    observer.capture(result,a.device)
            else:
                result = capture(root,state,a.device,a.seconds,window_id=a.window_id,ids=ids,mark=a.mark)
            if not result.get("skipped"):
                from review_insights import receipt
                receipt(root,state,specs,result,ids,action=True,node=a.command=="record")
            review_attention.attach(root,state,specs,result)
            result=review_attention.present(root,state,specs,result,a.command)
            print(json.dumps(result, ensure_ascii=False))
            return 1 if "reason" in result else 0
        # Reading a pipe can take arbitrarily long. Never keep the timer behind that read.
        version = None
        if a.command in ("put","gallery","segment","draft") and a.input is not None:
            token = root/"review/state.sha256"
            need(not token.is_symlink() and token.is_file(),"复核记录路径异常")
            version = token.read_text()
            a.payload = read(a.input)
        with review_writer(root,a):
            if version is not None:
                current, rules = snapshot(root,deep=True) if a.command=="segment" else snapshot(root)
                if a.command!="segment":
                    expire(root,current,rules)
                need(token.read_text()==version, "等待输入期间版本或时限已改变，未写入本批。请核对 status")
            if a.command=="draft":
                import review_drafts
                state,specs=snapshot(root)
                # A gate failure must reach the original writer, even in a proposed draft.
                payload=getattr(a,"payload",{})
                gates={k:v for k,v in payload.items() if k in specs and hard(specs[k]) and
                       isinstance(v,dict) and "tier" in v and (type(v["tier"]) is not int or
                       v["tier"] not in (2,3))} if isinstance(payload,dict) else {}
                if gates:
                    a.command,a.payload="put",gates
                    return dispatch(root,a)
                result=review_drafts.command(root,state,specs,a)
                print(json.dumps(result,ensure_ascii=False))
                return 1 if result.get("errors") else 0
            if a.command=="repeat":
                from review_insights import receipt
                state,specs=snapshot(root,deep=True)
                result=review_template.generate(root,state,specs,a)
                receipt(root,state,specs,result,[a.id],suggestions=False)
                result=review_attention.present(root,state,specs,result,a.command)
                print(json.dumps(result,ensure_ascii=False))
                return 0
            if a.command=="act":
                import review_actions, review_insights
                current,rules=snapshot(root,deep=True)
                result=review_actions.invoke(root,current,rules,a)
                review_insights.receipt(root,current,rules,result,a.id,action=True)
                review_attention.attach(root,current,rules,result)
                result=review_attention.present(root,current,rules,result,a.command)
                print(json.dumps(result,ensure_ascii=False))
                return 1 if result["issues"] else 0
            if a.command=="segment":
                import review_segment
                result=review_segment.invoke(root,current,rules,a.device,a.id,a.payload)
                from review_insights import receipt
                receipt(root,current,rules,result,a.id,action=True)
                review_attention.attach(root,current,rules,result)
                result=review_attention.present(root,current,rules,result,a.command)
                print(json.dumps(result,ensure_ascii=False))
                return 1 if result["issues"] else 0
            if a.command in ("gallery","repair"):
                state, specs = snapshot(root)
                expire(root,state,specs)
                single = state.get("report_only")
                if single:
                    need(a.command=="repair","本单只交判档原稿。原稿或展示副本待核时用 repair")
                    need(state.get("closed") or state.get("halt"),"进行中的单按原流程保存，交稿后才能修复")
                else:
                    need(a.command=="gallery","本单沿用旧版交付格式，必要时用 gallery 修复")
                if not state.get("halt"):
                    validate_global(root,state)
                errors = {} if state.get("halt") else verify_files(root,state,specs)
                view = publication.project(root,state,stage=True)
                for rid in errors:
                    if rid not in view["_unavailable"]:
                        publication.warn(view,rid,"原件校验失败")
                if single or (state.get("publication_version") and state.get("closed") and not state.get("halt")):
                    # A repair uses only the original judgement, never display-only supplements.
                    path = root/"review/review.md"
                    body = render(root,view,specs)
                    if path.is_symlink() or not path.is_file() or path.read_bytes()!=body.encode("utf-8"):
                        write(path,body)
                if single:
                    publication.published(root,view)
                    result = publication.entry_points(root,view)
                else:
                    result = publish_gallery(root,state,specs,a.payload if a.input else None,view=view)
                print(json.dumps(result, ensure_ascii=False))
                return 1 if errors or result.get("blocked") or result.get("unavailable") else 0
            return dispatch(root,a)
    except (ValueError, OSError, RuntimeError, TypeError, KeyError, AttributeError, OverflowError, IndexError, RecursionError) as exc:
        failed=dict(kind="review",formal=False,blocked=str(exc))
        if not a.root.is_symlink() and (a.root/"review/flow.json").is_file():
            try:
                root=a.root.resolve()
                state,specs=snapshot(root)
                failed.update(closed=bool(state.get("closed")),halt=state.get("halt"))
                review_attention.attach(root,state,specs,failed,"exception")
            except (ValueError,OSError,KeyError,TypeError,AttributeError,IndexError):
                pass
        print(json.dumps(failed,ensure_ascii=False))
        return 1
    finally:
        leases.close()


if __name__ == "__main__":
    raise SystemExit(main())
