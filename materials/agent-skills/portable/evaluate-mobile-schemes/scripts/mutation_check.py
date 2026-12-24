#!/usr/bin/env python3
"""先在独立副本核对原样测试，再逐条改坏规则并复测。

运行 python3 -B mutation_check.py。原样测试、运行环境或变异定位异常均须单列。
每次只改一项。回归仍通过时，列出没有被发现的缺陷并返回失败。
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = {"ev": ["test_check_evidence.py", "test_rubric_ids.py", "test_rehearsal.py"], "dl": ["test_check_delivery.py", "test_delivery_contract.py"],
         "gc": ["test_replay_v29.py"], "rc": ["test_replay_v29.py", "test_recording_limit.py"],
         "br": ["test_visible_caption.py", "test_bind_report.py", "test_replay_v29.py", "test_bind_contract.py", "test_rehearsal.py"],
         "ri": ["test_rubric_ids.py"], "dm": ["test_deliver_mobile.py"], "er": ["test_evidence_rules.py", "test_bind_contract.py"],
         "cp": ["test_channel_preflight.py"], "gp": ["test_guard_preflight.py"], "pf": ["test_plan_freeze.py"],
         "cr": ["test_plan_freeze.py", "test_guard_preflight.py"], "pv": ["test_progress_view.py"]}
TESTS["ag"] = ["test_attempt_guard.py"]
TESTS["modes"] = ["test_assessment_modes.py"]
TESTS["proof"] = ["test_preflight_evidence.py"]
TESTS["review"] = ["test_mobile_review.py"]
TESTS["pressure"] = ["test_mobile_review.py"]
TARGETS = {
    "pressure": "classify_deductive", "review": "mobile_review", "proof": "preflight_evidence",
    "modes": "assessment_modes", "ag": "attempt_guard", "ev": "check_evidence_mobile",
    "dl": "check_delivery_mobile", "gc": "guard_channel", "rc": "recording_coverage",
    "br": "bind_report", "ri": "rubric_ids", "dm": "deliver_mobile", "er": "evidence_rules",
    "cp": "channel_preflight", "gp": "guard_preflight", "pf": "plan_freeze",
    "cr": "calibration_rules", "pv": "progress_view", "sweep": "review_audit", "blind": "review_audit",
    "suitability": "review_provenance", "media": "review_provenance", "handover": "review_explore",
    "credit": "review_explore", "negative": "review_explore", "before": "review_lane",
    "changed_label":"review_targets","label_read":"review_segment",
    "readings_extra":"review_context_media", "footage":"review_explore",
    "stop_a":"review_projection",
    "png_in": "review_projection", "png_out": "review_provenance",
    "hap": "review_hap", "harmony": "review_harmony", "idle": "review_lane", "hreceipt":"review_origin"
}
TESTS.update({
    "changed_label":["test_review_segment.ChangedStatus"],
    "label_read":["test_review_segment.ChangedStatus"],
    "readings_extra":["test_review_extra_views.ExtraViews"],
    "footage":["test_review_extra_views.OwnFootage.test_an_op_does_not_authorize_another_file_or_another_lane",
               "test_review_extra_views.OwnFootage.test_another_machine_or_rewritten_receipt_cannot_become_a_sample"],
    "stop_a":["test_review_projection.Lease.test_returned_while_closing_cannot_certify_another_image"],
    "hap":["test_review_hap.FirstInstall"],
    "harmony":["test_review_harmony"],
    "idle":["test_review_harmony.VFR"],
    "hreceipt":["test_review_media_scope.MediaScope.test_a_harmony_movie_needs_its_own_window_and_a_live_interval"],
    "png_in":["test_review_projection.Lease.test_a_live_capture_with_incomplete_or_corrupted_pixels_never_becomes_an_original"],
    "png_out":["test_review_verification.AdditionalScope.test_matching_receipt_does_not_rescue_an_undecodable_original_image"],
    "sweep":["test_review_verification.Interlock.test_finished_business_work_calls_for_only_the_actual_remaining_review"],
    "blind":["test_review_blind_channel.FirstLook.test_early_exploration_question_survives_a_restart_and_is_not_blind"],
    "suitability":["test_review_verification.Coverage.test_mutable_static_inventory_and_other_role_cannot_establish_runtime_effect"],
    "media":["test_review_media_scope.MediaScope.test_a_valid_video_cannot_discharge_a_condition_that_also_requires_a_picture",
             "test_review_verification.VisibleOutcome.test_screenshot_and_recording_are_separate_even_when_analysts_agree"],
    "handover":["test_review_route_change.Departure.test_unshared_evidence_survives_many_reads_and_a_switch_only_pauses_the_unrelated_mutation"],
    "before":["test_review_media_scope.MediaScope.test_condition_only_movie_is_protected_before_a_one_way_action"],
    "credit":["test_review_script.TwoRoles.test_a_success_after_receipt_without_citation_has_unknown_attribution"],
    "negative":["test_review_script.TwoRoles.test_confirming_a_counterexample_does_not_mean_the_verification_method_failed"],
})
SRCS = {gate: (HERE/(module+".py")).read_text() for gate,module in TARGETS.items()}

MUTS = [
    ("label_read","reuse-stale-label",'actual=self.layout.read_changed_label(before,choice,field)','actual=self.node(ref).value(field)'),
    ("label_read","echo-expected-state",'actual=self.layout.read_changed_label(before,choice,field)','actual=want'),
    ("changed_label","another-page-same-status",'first is old and start==end and all','first is old and all'),
    ("changed_label","ambiguous-live-label",'len(hits)==1 and layout.focused[0][1]==win','bool(hits) and layout.focused[0][1]==win'),
    ("changed_label","read-private-status",'private=private or any(flag(a.get(k))', 'private=private and any(flag(a.get(k))'),
    ("changed_label","forget-status-meaning",'for k in ("text","desc","id") if k!=field),fail)','for k in ("id",) if k!=field),fail)'),
    ("hap","ignore-fresh-hap-bytes",'m.sha(mirror)==want==m.sha(source)', 'True'),
    ("hap","reuse-package-after-update",'d["firstInstallTime"]==d["installTime"]==d["updateTime"]', 'True'),
    ("hap","skip-hap-install-witness",'receipt=={p:m.sha(root/p) for p in (args.identity,args.raw)}', 'True'),
    ("readings_extra","drop-ungraded-views", '*data["facts"].values()', '*()'),
    ("readings_extra","skip-explicit-preview", '*data["verification"]["media"].values()', '*()'),
    ("readings_extra","reuse-sweep-after-extra-read", 'sorted(note["version"] for note in checks.values() if note.get("observation_only"))', '[]'),
    ("footage","other-machine-footage", 'op.get("serial")==self.state["serial"] and', ''),
    ("footage","trust-replacement-as-its-own-original", 'hashes=op.get("sample_hashes",{})',
     'hashes={name:m.evidence(self.root,name,self.state) for name in op.get("sample_hashes",{})}'),
    ("stop_a","release-android-still-after-handoff",'self.disconnect()\n        self.guard()\n        if path is not None:', 'self.disconnect()\n        if path is not None:'),
    ("harmony","release-harmony-still-after-handoff",'receipt=self._finish(path)\n        self.guard()', 'receipt=self._finish(path)'),
    ("harmony","replay-old-window-id",'expected.get(k)==v for k,v', 'True for k,v'),
    ("harmony","wrong-window-geometry",'rect.partition("]")[0].split()==["0","0",str(2*WIDTH),str(2*HEIGHT)]', 'True'),
    ("harmony","copy-system-consent",'need(len(matches)==1,fail)', 'need(True,fail)'),
    ("harmony","stale-button-coordinates",'node.attrs.get("bounds")==new.attrs.get("bounds")', 'True'),
    ("harmony","hide-an-unobserved-transition",'need(previous==current,', 'need(True,'),
    ("idle","credit-input-inside-sparse-gap", 'lo+a<=issued<=hi+b for a,b', 'False for a,b'),
    ("hreceipt","lose-harmony-origin",'for k in ("window","window_pid")', 'for k in ()'),
    ("pressure","ignore-live","if LIVE.search(anchor):","if False:"),
    ("pressure","ignore-count","if re.search(COUNT, anchor) or","if False or"),
    ("pressure","ignore-boundary","if LIMIT.search(anchor):","if False:"),
    ("review","stale-base","if base and intact(root, state, specs[rid], base):","if base:"),
    ("review","lose-base","if upgrade:","if False:"),
    ("review","artifact-path",'need(ident["eval_sha"] == digest,', 'need(True,'),
    ("review","gap-as-judged",'rows.get(rid, {}).get("tier") is None','rid not in rows'),
    ("review","invalid-overwrite",'if rid in state["items"]:', 'if False:'),
    ("review","early-cutoff",'    return state["deadline"]\n', '    return state["deadline"] - 1200\n'),
    ("review","late-writes",'if not clock(state)[1] and state["format"] == FORMAT:', "if False:"),
    ("review","halt-inferred",'need("observed" in result,', 'need(True,'),
    ("review","retry-loop","for x in runs) < 2","for x in runs) < 3"),
    ("review","identity-sha",'ident["installed_sha"] == ident["eval_sha"]', 'True'),
    ("review","device",'doc["serial"] == state["serial"]', 'True'),
    ("review","tier-range","text(anchors.get(str(tier)))","True"),
    ("review","raw-edits","item(root, state, specs[rid], row) == row","True"),
    ("review","hard-halt",'result["tier"] in (0, 1)', 'False'),
    ("review","frozen-sha",'sha(path) == state["rubric_sha"]', 'True'),
    ("review","missing-evidence","and files and all(text(note)","and all(text(note)"),
    ("proof", "positive-control", "require(a[3] > a[2],", "require(True,"),
    ("proof", "device", 'and contract["serial"] == proof["serial"]', ''),
    ("proof", "distinct-traces", 'a[4] != b[4] and ', ''),
    ("proof", "action-delivered", 'sample["action_verified"] is True and ', ''),
    ("modes", "manual-evidence-drift", 'row["hashes"] == trace(', 'True or row["hashes"] == trace('),
    ("modes", "manual-plan", 'require(all(nonempty(spec.get(k))', 'require(True or all(nonempty(spec.get(k))'),
    ("ag", "manual-third", "len(unresolved(rows).get(key, [])) < 2", "len(unresolved(rows).get(key, [])) < 3"),
    ("ag", "manual-reset", 'replay["initial"] != manual["initial"]', 'False'),
    ("ag", "manual-budget", 'manual["seconds"] <= 180', 'manual["seconds"] <= 500'),
    ("ag", "manual-drift", 'if replay["script_sha256"] != hashes[', 'if False and replay["script_sha256"] != hashes['),
    ("ag", "retry-limit", "len(prior) >= 3", "len(prior) >= 7"),
    ("ag", "stage-limit", "total >= 4", "total >= 9"),
    ("ag", "wall-limit", "2100)-(now-start)", "2100)-0"),
    ("ag", "progress-reset", "actual != expected", "False"),
    ("ag", "download-instant", 'if data["download"]:', 'if False:'),
    ("ev", "wide-T_NEG", 'T_NEG = re.compile(r"拒绝|失败|拦截|隐藏|不响应|不创建|部分导入|不丢|不重叠|不改|不串|不变")', 'T_NEG = re.compile(r"不|无|拒绝|失败|边界|拦截|隐藏")'),
    ("ev", "wide-T_ORACLE", '|\\d+ 条|序列|diffs")', '|序列|diffs")'),
    ("ev", "wide-T_MOTION", 'T_MOTION = re.compile(r"动画|连续.{0,6}(轮|切换|进出|播放|暂停)|滚动中|手势|旋转|拖拽")', 'T_MOTION = re.compile(r"动画|连续|滚动|手势|旋转|拖拽")'),
    ("ev", "del-deep-rounds", 'if rec.get("depth_class") == "deep" and not any(s.get("rounds", 0) >= 3 for s in rec.get("steps", [])) and not (ded_ok and any(s.get("rounds", 0) >= 1 for s in rec.get("steps", []))):', 'if False:'),
    ("ev", "del-deep-selfreport", 'if expect_deep and rec.get("depth_class") != "deep" and not all(ov.get(k) for k in ("reason", "cost_saved", "tier2_evidence")):', 'if False:'),
    ("ev", "del-probe-len", 'if neg and any(len(x.get("probe", "")) < 8 for x in neg):', 'if False:'),
    ("ev", "del-oracle-diff", 'if orc and (not orc.get("expected") or not orc.get("diff")):', 'if False:'),
    ("ev", "del-missing-row", 'errors.append(f"{it} {m}: 报告缺该项行（检查对象由 rubric 驱动）")', 'pass'),
    ("ev", "del-record-missing", 'errors.append(f"{it} {m}: 缺 record")', 'pass'),
    ("ev", "del-recon-channel", 'errors.append(f"{it} {m}: 状态机触发器应填 reconciliation.channel 为空")', 'pass'),
    ("ev", "del-recon-note", 'errors.append(f"{it} {m}: 替代对账通道缺 note 显式声明")', 'pass'),
    ("ev", "del-sha", 'if sha != a.frozen_sha:', 'if False:'),
    ("ev", "del-unfrozen-default", 'elif not a.allow_unfrozen:', 'elif False:'),
    ("ev", "del-jargon", 'if not code_level and (JARGON.search(reason) or PROCESS_WORDS.search(reason)):', 'if False:'),
    ("ev", "del-artifacts", 'if not p.exists():', 'if False:'),
    ("ev", "del-tier-match", 'if report_tier is not None and rt is not None and report_tier != rt:', 'if False:'),
    ("ev", "del-override", 'if ov and not all(ov.get(k) for k in ("reason", "cost_saved", "tier2_evidence")):', 'if False:'),
    ("ev", "del-untested-hard", 'if rec.get("untested") and tier is not None and tier > 2 and not all(uov.get(k) for k in ("reason", "cost_saved", "tier2_evidence")):', 'if False:'),
    ("ev", "del-step", 'if not isinstance(art.get("step"), int) or art["step"] < 1 or art["step"] > len(rec.get("steps", [])):', 'if False:'),
    ("ev", "del-scope", 'if scope_limited and not a.allow_partial:', 'if False:'),
    ("ev", "del-model-path", 'if rec.get("model") != m or rec.get("claim_id") != it:', 'if False:'),
    ("ev", "del-reason-col", 'if rcell != reason:', 'if False:'),
    ("ev", "del-rounds-source", 'if rec.get("rounds_source") not in ("actlog", "manual", "synthetic", "deductive+spot"):', 'if False:'),
    ("ev", "del-flags-enum", 'if f not in FLAGS:', 'if False:'),
    ("ev", "del-mp4-ext", 'elif any(not x["path"].endswith(".mp4") for x in mp4s):', 'elif False:'),
    ("ev", "del-untested-reason", 'if ur not in UNTESTED_REASONS:', 'if False:'),
    ("ev", "del-sample-flag", 'if "unreachable-sample" not in rec.get("rubric_flags", []):', 'if False:'),
    ("ev", "del-sample-note", 'errors.append(f"{it} {m}: sample-unreachable 须填 untested_note（补法）")', 'pass'),
    ("ev", "del-sample-cap", 'errors.append(f"{it} {m}: sample-unreachable 硬封顶 2（不可 override）")', 'pass'),
    ("ev", "del-tool-note", 'errors.append(f"{it} {m}: tool-limit 须填 untested_note（边界说明，不扣模型）")', 'pass'),
    ("ev", "del-halt", 'halt.append(f"{it} {m}={tier}")', 'pass'),
    ("dl", "del-embed", "if not any(re.search(r'!\\[[^\\]]*(?<![A-Z0-9])' + re.escape(item) + r'(?![0-9])', i) for i in emb_sec.get(m, [])):", "if False:"),
    ("dl", "del-cols", "errors.append('列结构不明确（≥7列）：请显式传 --models，拒绝自动猜列')", "pass"),
    ("dl", "del-jargon", "if JARGON.search(evidence):", "if False:"),
    ("dl", "del-abspath", "if not path.is_absolute():", "if False:"),
    ("dl", "del-under-root", "elif root and not path.resolve().is_relative_to(root):", "elif False:"),
    ("dl", "del-comment-models", "if sum(1 for m in models if m in body) < min(2, len(models)):", "if False:"),
    ("dl", "del-evidence-len", "if len(evidence) < 8:", "if False:"),
    ("dl", "del-desc-len", "if len(desc) < 4:", "if False:"),
    ("dl", "del-desc-jargon", "if JARGON.search(desc):", "if False:"),
    ("dl", "del-xml-pointer", "json|jpeg|jpg|png|log|txt|xml|mp4", "json|jpeg|jpg|png|log|txt"),
    ("dl", "del-table-cols", "if len(cells) != nh or nh != ns:", "if False:"),
    ("ev", "del-pending-cross", 'if report_tier is None and rt is not None:', 'if False:'),
    ("ri", "del-dict-vacuum", 'if not isinstance(entries, list) or not entries:', 'if False:'),
    ("ev", "del-reason-col-missing", 'if len(cells) <= rcol:', 'if False:'),
    ("ev", "del-probe-jargon", 'if neg and any(JARGON.search(x.get("probe", "")) for x in neg):', 'if False:'),
    ("ev", "del-readout-jargon", 'if any(JARGON.search(s.get("readout_human", "")) for s in rec.get("steps", [])):', 'if False:'),
    ("ev", "del-diag-struct", 'if not diag or not isinstance(diag, list) or not all(isinstance(d, dict) and all(d.get(k) for k in DIAG_KEYS) for d in diag):', 'if not diag:'),
    ("ev", "del-arb-boundary", 'if not re.search(rf"(?<![A-Z0-9]){re.escape(it)}(?![0-9])", arb_sec):', 'if it not in arb_sec:'),
    ("ev", "del-tier-range", 'if rt is not None and not (isinstance(rt, int) and 0 <= rt <= 4):', 'if False:'),
    ("ev", "del-4sent", 'if len(sents) < 4:', 'if False:'),
    ("ev", "del-40char", 'if any(len(s) > 40 for s in sents):', 'if False:'),
    ("ev", "del-negcluster", 'neg_cluster = len(T_NEG.findall(text)) >= 2', 'neg_cluster = False'),
    ("ev", "del-deferred-note", 'elif ur == "user-deferred":', 'elif False:'),
    ("ev", "del-halt-exit2", 'sys.exit(2 if halt else (0 if not errors else 1))', 'sys.exit(0 if not errors else 1)'),
    ("ev", "del-diagnosis", 'if INEFFECTIVE.search(text + reason + json.dumps(neg, ensure_ascii=False)):', 'if False:'),
    ("ev", "del-deferred-arb", 'if not re.search(rf"(?<![A-Z0-9]){re.escape(it)}(?![0-9])", arb_sec):', 'if False:'),
    ("gc", "del-guard-saveonly", 'v.append(f"save-only: snap {tag} 读活体({status})但自上次 start 以来无 save")', 'pass'),
    ("gc", "del-guard-recov", 'v.append(f"recording-coverage: {mp4.name} 起点 {rs} 晚于行为连拍 {fb}（录屏缺被证行为）")', 'pass'),
    ("gc", "del-guard-precond", 'v.append("precondition: 支持 --only 但无前台查询自保证（mCurrentFocus/ResumedActivity/dumpsys 任一）")', 'pass'),
    ("gc", "del-guard-scope", 'v.append("session-scope: 用 logcat -d 但无会话级过滤（-c/pid/时间窗任一）")', 'pass'),
    ("gc", "del-guard-bounds", 'v.append("stale-bounds: 用缓存 bounds 但点击前未刷新定位（quick_nodes/nodes/dump 任一）")', 'pass'),
    ("rc", "del-recov-window", 'if in_win:\n        return latest, min(in_win), True', 'if mids:\n        return latest, min(mids), min(mids) >= rs[0]'),
    ("br", "del-bind-mp4", 'if rid not in hard and not has_media and not text_ok:', 'if False:'),
    ("ri", "del-canonical-prefix", 'return m.group(1) + m.group(2)', 'return text'),
    ("rc", "del-limit-no-stop", 'if limit is not None:', 'if limit is not None and stop != "99:99:99":'),
    ("br", "del-caption", 'if not caption_ok(art):', 'if False:'),
    ("br", "del-artifact-reconcile", 'if href is None:', 'if False:'),
    ("ev", "del-rubric-missing", 'errors.append(f"{it} {m}: 找不到 rubric 项，拒绝跳过触发器与硬门槛")', 'pass'),
    ("dm", "del-exemption-arb", 'if "## 仲裁" not in report or a.guard_exemption not in report.split("## 仲裁")[-1]:', 'if False:'),
    ("dm", "del-exit2", 'if any(c["name"] == "evidence" and c["exit"] == 2 for c in checks):', 'if False:'),
    ("dm", "del-aggregate", 'failures = [c for c in checks if c["exit"] != 0 or c["output"].get("passed") is not True]', 'failures = []'),
    ("br", "del-http-check", 'elif a.http_check:', 'elif False:'),
    ("er", "text-always-true", 'return code_level(rubric) or rec.get("evidence_mode") == "textual"', 'return True'),
    ("ev", "ded-deduction-always-ok", 'if not (ded.get("code_pointer") and ded.get("argument")):', 'if False:'),
    ("ev", "ded-spot-always-ok", 'if not (spot.get("round") is not None and spot.get("source") and spot.get("evidence")):', 'if False:'),
    ("ev", "ded-untested-always-ok", 'if rec.get("untested"):\n                    errors.append(f"{it} {m}: 演绎型三档不得带 untested（不可达/缺陷应走不可演绎标签）")', 'if False:\n                    pass'),
    ("br", "ledger-completeness-off", 'if not ent.get("class"):', 'if False:'),
    ("br", "cap-missing-always-ok", 'if not caps or ev.startswith("见"):', 'if False:'),
    ("br", "cap-same-always-ok", 'if cap in seen_exact and seen_exact[cap][0] != key:', 'if False:'),
    ("cp", "cp-dump-forbidden", 'contract["channels"]["dump_ticking"] = "allowed" if tk_ok else "forbidden"', 'contract["channels"]["dump_ticking"] = "allowed"'),
    ("cp", "cp-saveonly-live", 'snap_m["mode"] = "save-only"', 'snap_m["mode"] = "live"'),
    ("cp", "cp-identity", 'if not match:\n                issues.append(f"identity-mismatch: installed {installed[:12]} != eval {str(eval_apk_sha)[:12]}")', 'if False:\n                pass'),
    ("gp", "gp-probe-drift", '        elif sha256(p) != want:\n            add("probe-hash-drift", f"{rel} sha 变化")', '        elif False:\n            add("probe-hash-drift", f"{rel} sha 变化")'),
    ("gp", "gp-artifact-outside", '                    if not path_allowed(rel, allowed_dirs):\n                        add("artifact-outside-allowed-run", rel)', '                    if False:\n                        add("artifact-outside-allowed-run", rel)'),
    ("gp", "gp-unplanned", '        else:\n            add("unplanned-run", f"purpose={purpose!r}")', '        else:\n            pass'),
    ("pf", "pf-missing-item", '        if rid not in plan_items:\n            errors.append(f"plan item missing: {rid}")', '        if False:\n            errors.append(f"plan item missing: {rid}")'),
    ("pf", "pf-mp4-mid", '                if ev.get("mid") is not True:\n                    errors.append(f"mp4-mid-missing: {rid}")', '                if False:\n                    errors.append(f"mp4-mid-missing: {rid}")'),
    ("ev", "del-plan-check-off", '    if a.plan_check:\n        raise SystemExit(plan_check_main(a, models))', '    if False:\n        raise SystemExit(plan_check_main(a, models))'),
    ("br", "br-plan-section", '    if "## 证据" not in lines:\n        errors.append("缺节名 ## 证据")', '    if False:\n        errors.append("缺节名 ## 证据")'),
    ("cr", "cr-component-pass", '        if c.get("passed") is not True:\n            errs.append(f"components-not-passed: {cat}")', '        if False:\n            errs.append(f"components-not-passed: {cat}")'),
    ("cr", "cr-budget", '    elif el > limit_sec:\n        errs.append(f"calibrate-budget-exceeded: {el} > {int(limit_sec)}s")', '    elif False:\n        errs.append(f"calibrate-budget-exceeded: {el} > {int(limit_sec)}s")'),
    ("cr", "cr-unexecuted", '        if pid not in ex:\n            errs.append(f"calibrate-path-unexecuted: {name}:{pid}")', '        if False:\n            errs.append(f"calibrate-path-unexecuted: {name}:{pid}")'),
    ("cr", "cr-probe-missing", '    for pname in (required_probes or []):\n        if pname not in probes:\n            errs.append(f"calibrate-probe-missing: {pname}")', '    for pname in (required_probes or []):\n        if False:\n            errs.append(f"calibrate-probe-missing: {pname}")'),
    ("gp", "gp-cal-hash", '            if sha256(cp) != cal.get(key_sha):\n                add("calibration-hash-mismatch", f"{rel} sha != manifest")\n                continue', '            if False:\n                add("calibration-hash-mismatch", f"{rel} sha != manifest")\n                continue'),
    ("pf", "pf-cal-skip", '    errors.extend(cal_errs)', '    pass'),
    ("pv","pv-step-id",'chain=obj["step"].strip()', 'chain=obj["chain"]'),
    ("pv","pv-foreign-probe","if parent in owned:", "if True:"),
    ("pv", "pv-faststop", '{"severity": "error", "kind": "faststop", "message": msg,', '{"severity": "error", "kind": "faststop-off", "message": msg,'),
    ("sweep", "skip-last-audit", 'v["open"]["sweep"]="原助手按本版原表和轨迹独立查漏"', 'return'),
    ("blind", "forget-advice", 'if disclosed["item"] in questions:', 'if False:'),
    ("suitability", "inventory-as-effect", 'if kind in ("effect","timing"):', 'if False:'),
    ("media", "drop-one-medium", 'need(set(c.get("media",[]))<=kinds,', 'need(True,'),
    ("media", "drop-rubric-media", 'if rules[kind] and kind not in unavailable and kind not in checked:', 'if False:'),
    ("handover", "discard-handoff", 'if not changed:', 'if True:'),
    ("credit", "invent-independent", 'if earlier else "unattributed"', 'if earlier else "independent"'),
    ("before", "miss-one-way-capture", 'self.required or transition or', 'self.required or'),
    ("png_in", "save-broken-pixels", '                        check_screenshot(raw)', '                        pass'),
    ("png_out", "trust-header-only", '            check_original(path)', '            pass'),
    ("negative", "counter-as-tool-failure", 'report["action"]=report["outcome"]', 'report["action"]="ineffective"'),
]


def prepare(work):
    # Copy the actual local runtime, including lazy imports, into every isolated control.
    for src in HERE.iterdir():
        if src.is_file() and src.suffix in (".py",".json",".swift") and not src.is_symlink():
            shutil.copyfile(src,work/src.name)
    if (HERE/"profiles").is_dir():
        shutil.copytree(HERE/"profiles",work/"profiles")
    (work/"frozen").mkdir()


def passes(work,test):
    args=[test] if test.endswith(".py") else ["-m","unittest",test]
    proc=subprocess.run([sys.executable,"-E","-B",*args],cwd=work,capture_output=True,text=True,
                        timeout=360)
    output=proc.stdout+"\n"+proc.stderr
    if proc.returncode<0 or any(signal in output for signal in
            ("ModuleNotFoundError:","ImportError:","SyntaxError:","Ran 0 tests","OK (skipped=1)")):
        raise RuntimeError(f"测试环境不可用 {test}\n{output[-1200:]}")
    return not proc.returncode


def main():
    with tempfile.TemporaryDirectory() as tmp:
        source=Path(tmp).resolve()
        prepare(source)
        evaluate(source)


def evaluate(source):
    controls=sorted({test for gate,*_ in MUTS for test in TESTS[gate]})
    for test in controls:
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp).resolve()
            shutil.copytree(source,work,dirs_exist_ok=True)
            if not passes(work,test):
                raise RuntimeError("未修改基线失败 "+test)
    print(f"BASELINE {len(controls)}/{len(controls)}",flush=True)
    survivors=[]
    for gate,name,old,new in MUTS:
        text=SRCS[gate]
        if old not in text or old==new:
            survivors.append(f"{name}(PATTERN-NOT-FOUND)")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp).resolve()
            shutil.copytree(source,work,dirs_exist_ok=True)
            target=work/(TARGETS[gate]+".py")
            if target.read_text()!=text:
                raise RuntimeError("规则在复制期间发生变化 "+target.name)
            changed=text.replace(old,new)
            compile(changed,target.name,"exec")
            target.write_text(changed)
            survived=all(passes(work,test) for test in TESTS[gate])
            print("SURVIVED" if survived else "KILLED",name,flush=True)
            if survived:
                survivors.append(name)
    if survivors:
        print("SURVIVED（回归无判别力，禁止交付）",survivors)
        sys.exit(1)
    print(f"KILLED {len(MUTS)}/{len(MUTS)} mutations")


if __name__=="__main__":
    main()
