#!/usr/bin/env python3
"""证据完整性门（双层证据契约 v2.6）。与 check_delivery_mobile.py 串联，双过才交付。
门清单全文（24 项）单一权威见 references/evidence-contract.md §7；本 docstring 不复述（防漂移，test_gate_list_sync.py 强制）。
用法: python3 check_evidence_mobile.py <report.md> --records <dir> --task-root <题目录> --models a,b --rubric <rubrics.json> [--frozen-sha HEX | --allow-unfrozen] [--items .. --allow-partial]
退出码: 0=过; 1=有 errors; 2=halt_required（硬门槛 0/1，停止交付通知用户）。
契约: references/evidence-contract.md；回归: test_check_evidence.py；变异: mutation_check.py；冒烟: test_hdc_scripts.py"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from evidence_terms import JARGON, PROCESS_WORDS  # noqa: E402
from evidence_rules import artifact_plan_errors, caption_norm  # noqa: E402
from rubric_ids import canonical_id, index_rubrics  # noqa: E402

CODE_LEVEL = re.compile(r"源码|配置|工程结构")
T_ORACLE = re.compile(r"=\s*[\d.]|为 \d|\d+ KB|\d+ 字节|总人数 \d|成员 \d|\d+ 条|序列|diffs")
T_RECON = re.compile(r"重启|强停|恢复|持久化|落盘|撤销|重做|回滚")
T_NEG = re.compile(r"拒绝|失败|拦截|隐藏|不响应|不创建|部分导入|不丢|不重叠|不改|不串|不变")
T_MOTION = re.compile(r"动画|连续.{0,6}(轮|切换|进出|播放|暂停)|滚动中|手势|旋转|拖拽")
T_DEEP = re.compile(r"连续\s*\d+\s*轮|至少\s*\d+\s*步|多轮|逐轮")
INEFFECTIVE = re.compile(r"点不动|无响应|没反应|点击无效|未生效|不切|不隐藏")
UNTESTED_HINT = re.compile(r"没测|未测|没跑|不可达|未验证")
ID_PREFIX = re.compile(r"^(R|VIS|SEM|INT|ADP)-?\d+$")
FLAGS = {"trivial-tier-delta", "unreachable-sample", "non-atomic", "ambiguous-anchor"}
UNTESTED_REASONS = {"evidence-gap", "sample-unreachable", "tool-limit", "user-deferred"}
DIAG_KEYS = ("seen_in_full_image", "hypothesis", "reprobe", "result")


def load_rubric(path):
    return index_rubrics(json.loads(Path(path).read_text()))


def rub_text(r):
    if "action" in r or "anchors" in r:
        return r.get("action", "") + " " + json.dumps(r.get("anchors", {}), ensure_ascii=False)
    return json.dumps(r, ensure_ascii=False)


def table_rows(report_text):
    rows = {}
    for ln in report_text.splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 6 and ID_PREFIX.match(cells[0]):
            rows[cells[0]] = cells
    return rows


def plan_check_main(a, models):
    """R-2-14 格式预演：骨架 records/报告，不查产物存在/档位/冻结 sha。"""
    rub, all_items, rub_err = load_rubric(a.rubric)
    errors = []
    if rub_err:
        errors.append(rub_err)
    report_text = Path(a.report).read_text()
    rows = table_rows(report_text)
    cap_entries = []
    for m in models:
        for it in all_items:
            if it not in rows:
                errors.append(f"{it} {m}: 报告缺该项行（检查对象由 rubric 驱动）")
                continue
            cells = rows[it]
            if len(cells) < 6:
                errors.append(f"{it} {m}: 列结构不足")
                continue
            rp = Path(a.records) / m / f"{it}.json"
            if not rp.exists():
                errors.append(f"{it} {m}: 缺 record")
                continue
            rec = json.loads(rp.read_text())
            if rec.get("model") != m or rec.get("claim_id") != it:
                errors.append(f"{it} {m}: record.model/claim_id 与路径不一致（跨模型混用）")
            v = rec.get("verdict") or {}
            reason = v.get("reason_human", "")
            sents = [s for s in reason.split("。") if s.strip() and not s.strip().startswith("复核见")]
            if len(reason) > 160 or len(sents) < 4 or any(len(s) > 40 for s in sents) or f"复核见 {it}" not in reason:
                errors.append(f"{it} {m}: 理由列模板不符")
            r = rub.get(canonical_id(it))
            if r is None:
                errors.append(f"{it} {m}: 找不到 rubric 项，拒绝跳过触发器与硬门槛")
                continue
            text = rub_text(r)
            orc = rec.get("oracle") or {}
            if T_ORACLE.search(text) and not orc.get("expected"):
                errors.append(f"{it} {m}: 数值触发器应填 oracle.expected 为空")
            if orc and (not orc.get("expected") or not orc.get("diff")):
                errors.append(f"{it} {m}: oracle 期望/差须齐（diff 为空）")
            if T_RECON.search(text):
                rc = rec.get("reconciliation") or {}
                if not rc.get("channel"):
                    errors.append(f"{it} {m}: 状态机触发器应填 reconciliation.channel 为空")
                elif rc["channel"] != "log" and not rc.get("note"):
                    errors.append(f"{it} {m}: 替代对账通道缺 note 显式声明")
            neg = rec.get("negative") or []
            if T_NEG.search(text) and not neg:
                errors.append(f"{it} {m}: 负向触发器应填 negative 为空")
            if neg and any(len(x.get("probe", "")) < 8 for x in neg):
                errors.append(f"{it} {m}: negative.probe 过短（<8字占位空话）")
            if any(JARGON.search(s.get("readout_human", "")) for s in rec.get("steps", [])):
                errors.append(f"{it} {m}: readout_human 含内部标识（人眼量只许人话）")
            errors += artifact_plan_errors(rec, it, m)
            for art in rec.get("artifacts", []):
                cap_entries.append((str(art.get("path", "")), it, str(art.get("caption", ""))))
    seen_exact, seen_norm = {}, {}
    for key, rid, cap in cap_entries:
        if cap in seen_exact and seen_exact[cap][0] != key:
            errors.append(f"{rid}: 图注与 {seen_exact[cap][1]} 全等（R-4-18 跨证据同注）")
        seen_exact.setdefault(cap, (key, rid))
        n = caption_norm(cap)
        if n in seen_norm and seen_norm[n][0] != key:
            errors.append(f"{rid}: 图注与 {seen_norm[n][1]} 骨架同（R-4-18 模板注）")
        seen_norm.setdefault(n, (key, rid))
    print(json.dumps({"passed": not errors, "plan_check": True, "errors": errors}, ensure_ascii=False, indent=1))
    return 1 if errors else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--records", required=True)
    ap.add_argument("--task-root", required=True)
    ap.add_argument("--models", required=True)
    ap.add_argument("--rubric", required=True)
    ap.add_argument("--frozen-sha", default=None)
    ap.add_argument("--allow-unfrozen", action="store_true")
    ap.add_argument("--items", default=None)
    ap.add_argument("--allow-partial", action="store_true")
    ap.add_argument("--plan-check", action="store_true")
    a = ap.parse_args()
    root = Path(a.task_root)
    models = a.models.split(",")
    if a.plan_check:
        raise SystemExit(plan_check_main(a, models))
    rub, all_items, rub_err = load_rubric(a.rubric)
    errors = []
    if rub_err:
        errors.append(rub_err)
    if a.frozen_sha:
        sha = hashlib.sha256(Path(a.rubric).read_bytes()).hexdigest()
        if sha != a.frozen_sha:
            errors.append(f"rubric sha 非冻结值: {sha[:12]}")
    elif not a.allow_unfrozen:
        errors.append("冻结 sha 未提供：交付须 --frozen-sha（或显式 --allow-unfrozen 豁免）")
    report_text = Path(a.report).read_text()
    rows = table_rows(report_text)
    arb_sec = report_text.split("## 仲裁")[-1] if "## 仲裁" in report_text else ""
    scope_limited = bool(a.items)
    if scope_limited and not a.allow_partial:
        errors.append("scope_limited: --items 缩范围须配 --allow-partial 显式确认")
    items = a.items.split(",") if a.items else all_items
    halt = []
    for m in models:
        for it in items:
            if it not in rows:
                errors.append(f"{it} {m}: 报告缺该项行（检查对象由 rubric 驱动）")
                continue
            cells = rows[it]
            if len(cells) < 6:
                errors.append(f"{it} {m}: 列结构不足")
                continue
            mi = models.index(m)
            rp = Path(a.records) / m / f"{it}.json"
            if not rp.exists():
                errors.append(f"{it} {m}: 缺 record")
                continue
            rec = json.loads(rp.read_text())
            if rec.get("model") != m or rec.get("claim_id") != it:
                errors.append(f"{it} {m}: record.model/claim_id 与路径不一致（跨模型混用）")
            v = rec.get("verdict") or {}
            rt = v.get("tier")
            if rt is not None and not (isinstance(rt, int) and 0 <= rt <= 4):
                errors.append(f"{it} {m}: record tier 越界 {rt}")
            cell = cells[3 + mi]
            nums = re.findall(r"\d+", cell)
            report_tier = int(nums[0]) if nums else None
            if report_tier is not None and not (0 <= report_tier <= 4):
                errors.append(f"{it} {m}: 报告档越界 {report_tier}")
            if report_tier is None and rt is not None:
                errors.append(f"{it} {m}: 报告「待定」但 record 有档 {rt}（待定须双源一致）")
            if report_tier is not None and rt is None:
                errors.append(f"{it} {m}: 报告有档但 record 缺 tier")
            if report_tier is not None and rt is not None and report_tier != rt:
                errors.append(f"{it} {m}: 报告档 {report_tier} 与 record 档 {rt} 不一致")
            tier = rt  # 权威源=record
            r = rub.get(canonical_id(it))
            if r is None:
                errors.append(f"{it} {m}: 找不到 rubric 项，拒绝跳过触发器与硬门槛")
                continue
            text = rub_text(r)
            if (r.get("type") == "hard-gate" or "硬门槛" in (r.get("action") or "")) and tier is not None and tier <= 1:
                halt.append(f"{it} {m}={tier}")
            code_level = bool(CODE_LEVEL.search(r.get("action", "") or text))
            orc = rec.get("oracle") or {}
            if T_ORACLE.search(text) and not orc.get("expected"):
                errors.append(f"{it} {m}: 数值触发器应填 oracle.expected 为空")
            if orc and (not orc.get("expected") or not orc.get("diff")):
                errors.append(f"{it} {m}: oracle 期望/差须齐（diff 为空）")
            if T_RECON.search(text):
                rc = rec.get("reconciliation") or {}
                if not rc.get("channel"):
                    errors.append(f"{it} {m}: 状态机触发器应填 reconciliation.channel 为空")
                elif rc["channel"] != "log" and not rc.get("note"):
                    errors.append(f"{it} {m}: 替代对账通道缺 note 显式声明")
            neg = rec.get("negative") or []
            if T_NEG.search(text) and not neg:
                errors.append(f"{it} {m}: 负向触发器应填 negative 为空")
            if neg and any(len(x.get("probe", "")) < 8 for x in neg):
                errors.append(f"{it} {m}: negative.probe 过短（<8字占位空话）")
            if neg and any(JARGON.search(x.get("probe", "")) for x in neg):
                errors.append(f"{it} {m}: negative.probe 含内部标识")
            if any(JARGON.search(s.get("readout_human", "")) for s in rec.get("steps", [])):
                errors.append(f"{it} {m}: readout_human 含内部标识（人眼量只许人话）")
            if T_MOTION.search(text):
                mp4s = [x for x in rec.get("artifacts", []) if x.get("kind") == "mp4"]
                if not mp4s:
                    errors.append(f"{it} {m}: 动态触发器应含 mp4 产物")
                elif any(not x["path"].endswith(".mp4") for x in mp4s):
                    errors.append(f"{it} {m}: mp4 产物扩展名不符")
            neg_cluster = len(T_NEG.findall(text)) >= 2
            expect_deep = bool(T_DEEP.search(text)) or neg_cluster
            t3c = rec.get("tier3_class")
            T3_ENUM = (None, "empirical", "deductive", "not-deducible-render", "not-deducible-system",
                       "not-deducible-unreachable", "not-deducible-defect", "not-applicable")
            if t3c not in T3_ENUM:
                errors.append(f"{it} {m}: tier3_class 非法枚举 {t3c}")
            if t3c == "deductive":
                ded = rec.get("deduction") or {}
                spot = rec.get("spot_check") or {}
                if not (ded.get("code_pointer") and ded.get("argument")):
                    errors.append(f"{it} {m}: 演绎型三档缺 deduction.code_pointer/argument")
                if not (spot.get("round") is not None and spot.get("source") and spot.get("evidence")):
                    errors.append(f"{it} {m}: 演绎型三档缺 spot_check.round/source/evidence")
                if (rec.get("verdict") or {}).get("tier") != 3:
                    errors.append(f"{it} {m}: 演绎型标记但档非3")
                if rec.get("untested"):
                    errors.append(f"{it} {m}: 演绎型三档不得带 untested（不可达/缺陷应走不可演绎标签）")
            ov = rec.get("depth_override") or {}
            if expect_deep and rec.get("depth_class") != "deep" and not all(ov.get(k) for k in ("reason", "cost_saved", "tier2_evidence")):
                errors.append(f"{it} {m}: 锚点量词/负向簇要求 deep 但自报 {rec.get('depth_class')} 且无 depth_override 三字段")
            ded_ok = t3c == "deductive" and all((rec.get("deduction") or {}).get(k) for k in ("code_pointer", "argument")) and all((rec.get("spot_check") or {}).get(k) for k in ("round", "source", "evidence"))
            if rec.get("depth_class") == "deep" and not any(s.get("rounds", 0) >= 3 for s in rec.get("steps", [])) and not (ded_ok and any(s.get("rounds", 0) >= 1 for s in rec.get("steps", []))):
                errors.append(f"{it} {m}: depth_class=deep 但无 rounds≥3 的步骤（演绎型须抽查≥1轮）")
            if rec.get("rounds_source") not in ("actlog", "manual", "synthetic", "deductive+spot"):
                errors.append(f"{it} {m}: rounds_source 须为 actlog|manual|synthetic|deductive+spot")
            for art in rec.get("artifacts", []):
                if not isinstance(art.get("step"), int) or art["step"] < 1 or art["step"] > len(rec.get("steps", [])):
                    errors.append(f"{it} {m}: artifacts.step 非法（须为 1..len(steps) 的整数）")
                p = Path(art["path"])
                if not p.is_absolute():
                    p = root / p
                if not p.exists():
                    errors.append(f"{it} {m}: 产物不存在 {art['path']}")
            for f in rec.get("rubric_flags", []):
                if f not in FLAGS:
                    errors.append(f"{it} {m}: rubric_flags 非法枚举 {f}")
            reason = v.get("reason_human", "")
            if len(reason) > 160:
                errors.append(f"{it} {m}: 理由 {len(reason)} 字超 160")
            sents = [s for s in reason.split("。") if s.strip() and not s.strip().startswith("复核见")]
            if len(sents) < 4:
                errors.append(f"{it} {m}: 理由不足四句（现{len(sents)}句）")
            if any(len(s) > 40 for s in sents):
                errors.append(f"{it} {m}: 理由单句超 40 字")
            if f"复核见 {it}" not in reason:
                errors.append(f"{it} {m}: 理由缺复核指针 复核见 {it}")
            if not code_level and (JARGON.search(reason) or PROCESS_WORDS.search(reason)):
                hit = (JARGON.search(reason) or PROCESS_WORDS.search(reason)).group(0)
                errors.append(f"{it} {m}: 人话理由含内部标识/过程词: {hit}")
            rcol = 3 + len(models) + 1 + mi
            if len(cells) <= rcol:
                errors.append(f"{it} {m}: 报告缺该模型理由列（人读层不得逃逸）")
            else:
                rcell = cells[rcol]
                if rcell != reason:
                    errors.append(f"{it} {m}: 报告理由列与 record.reason_human 不一致")
                if len(rcell) > 160 or len([s for s in rcell.split("。") if s.strip() and not s.strip().startswith("复核见")]) < 4 or f"复核见 {it}" not in rcell:
                    errors.append(f"{it} {m}: 报告理由列违反四句/160字/指针模板")
                if not code_level and (JARGON.search(rcell) or PROCESS_WORDS.search(rcell)):
                    errors.append(f"{it} {m}: 报告理由列含内部标识/过程词")
            if INEFFECTIVE.search(text + reason + json.dumps(neg, ensure_ascii=False)):
                diag = rec.get("ineffective_diagnosis")
                if not diag or not isinstance(diag, list) or not all(isinstance(d, dict) and all(d.get(k) for k in DIAG_KEYS) for d in diag):
                    errors.append(f"{it} {m}: tap无效类结论缺 ineffective_diagnosis 四字段结构")
            if UNTESTED_HINT.search(reason) and not rec.get("untested"):
                errors.append(f"{it} {m}: 理由自承未测但 untested 空（人话层缺口须进 record）")
            uov = rec.get("untested_override") or {}
            if rec.get("untested") and tier is not None and tier > 2 and not all(uov.get(k) for k in ("reason", "cost_saved", "tier2_evidence")):
                errors.append(f"{it} {m}: untested 非空但 tier>2（硬封顶 2，豁免须 untested_override 三字段）")
            if rec.get("untested"):
                ur = rec.get("untested_reason")
                note = (rec.get("untested_note") or "").strip()
                if ur not in UNTESTED_REASONS:
                    errors.append(f"{it} {m}: untested 非空须填 untested_reason∈{sorted(UNTESTED_REASONS)}")
                elif ur == "sample-unreachable":
                    if "unreachable-sample" not in rec.get("rubric_flags", []):
                        errors.append(f"{it} {m}: sample-unreachable 须打 unreachable-sample flag")
                    if not note:
                        errors.append(f"{it} {m}: sample-unreachable 须填 untested_note（补法）")
                    if tier is not None and tier > 2:
                        errors.append(f"{it} {m}: sample-unreachable 硬封顶 2（不可 override）")
                elif ur == "tool-limit":
                    if not note:
                        errors.append(f"{it} {m}: tool-limit 须填 untested_note（边界说明，不扣模型）")
                elif ur == "user-deferred":
                    if not note:
                        errors.append(f"{it} {m}: user-deferred 须填 untested_note（暂定理由）")
                    if not re.search(rf"(?<![A-Z0-9]){re.escape(it)}(?![0-9])", arb_sec):
                        errors.append(f"{it} {m}: user-deferred 须列入报告§仲裁（词边界匹配）")
            if ov and not all(ov.get(k) for k in ("reason", "cost_saved", "tier2_evidence")):
                errors.append(f"{it} {m}: depth_override 三字段不齐")
    print(json.dumps({"passed": not errors, "scope_limited": scope_limited, "halt_required": bool(halt),
                      "halt_items": halt,
                      "not_checked": ["截图语义与内容正确性", "判档是否正确", "record 之外的跨模型溯源"],
                      "errors": errors}, ensure_ascii=False, indent=1))
    sys.exit(2 if halt else (0 if not errors else 1))


if __name__ == "__main__":
    main()
