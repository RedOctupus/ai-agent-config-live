#!/usr/bin/env python3
"""check_evidence_mobile 回归（随 skill 分发；v2.6：15 条门规则各备判别性反例，防 C1 复发）。
用法: python3 test_check_evidence.py  → 全过 exit0。配套 mutation_check.py 逐条改坏门须全被杀。
用例=合成 rubric+record，不绑任何项目。"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATE = HERE / "check_evidence_mobile.py"

RUB = [
    {"rubric-id": "1", "action": "查看界面", "anchors": {"2": "界面无障碍问题不存在", "3": "另连续显示两条消息"}},
    {"rubric-id": "2", "action": "点删除按钮", "anchors": {"2": "点不动时要有提示", "3": "另多轮复核"}},
    {"rubric-id": "3", "action": "查源码与配置", "anchors": {"2": "compileSdk 36", "3": "另抽查"}},
    {"rubric-id": "4", "action": "看计数", "anchors": {"2": "共 3 条回复", "3": "另复核"}},
    {"rubric-id": "5", "action": "看拒绝分支", "anchors": {"2": "拒绝后要有中文提示", "3": "另复核"}},
    {"rubric-id": "6", "type": "hard-gate", "action": "看恢复", "anchors": {"2": "强停重启后恢复", "3": "另逐轮复核"}},
    {"rubric-id": "7", "action": "看旋转", "anchors": {"2": "旋转时保持草稿", "3": "另复核"}},
]
REASON = "做了甲。看到乙。没丙。所以 {t} 档。复核见 R{i}"
REPORT = ("| 编号 | 维度 | 权重 | mA | 证据 | mA 理由 |\n| --- | --- | --- | --- | --- | --- |\n"
          + "".join(f"| R{i} | G | 等权 | {t} | 截图 a.png 见现象 | " + REASON.format(t=t, i=i) + " |\n"
                    for i, t in ((1, 2), (2, 1), (3, 3), (4, 2), (5, 2), (6, 2), (7, 2))))


def rec(i, tier, **kw):
    r = {"claim_id": f"R{i}", "model": "mA", "depth_class": kw.get("depth", "shallow"),
         "steps": [{"op": "操作甲", "rounds": kw.get("rounds", 1), "target": "对象", "readout_human": "见理由"}],
         "negative": kw.get("negative", [{"probe": "重复操作三次看状态不变", "result": "不变"}]),
         "untested": kw.get("untested", []), "artifacts": kw.get("artifacts", [{"kind": "png", "path": "a.png", "step": 1}]),
         "verdict": {"tier": tier, "reason_human": kw.get("reason", REASON.format(t=tier, i=i)), "pointer": f"R{i}"},
         "rubric_flags": kw.get("flags", []), "rounds_source": "manual"}
    for k in ("oracle", "reconciliation", "ineffective_diagnosis", "depth_override", "untested_reason", "untested_note", "untested_override",
              "tier3_class", "deduction", "spot_check"):
        if k in kw:
            r[k] = kw[k]
    if "rounds_source" in kw:
        r["rounds_source"] = kw["rounds_source"]
    return r


def base():
    return {1: rec(1, 2), 2: rec(2, 1, depth="deep", rounds=3, ineffective_diagnosis=[{"seen_in_full_image": "全图无遮挡", "hypothesis": "控件死", "reprobe": "重进复点", "result": "仍无效"}]),
            3: rec(3, 3), 4: rec(4, 2, oracle={"expected": "3 条", "actual": "3 条", "diff": "0", "source": "fixture"}),
            5: rec(5, 2, depth="deep", rounds=3), 6: rec(6, 2, depth="deep", rounds=3, reconciliation={"channel": "dumpdiff", "pairs": ["a", "b"], "note": "无业务日志替代"}),
            7: rec(7, 2, artifacts=[{"kind": "mp4", "path": "b.mp4", "step": 1}])}


CASES = []




def case(name, mutate, expect_err=(), expect_passed=False, drop=None, report3=False, reasoncol=None, reasoncol3=None, extra=None, **kw):
    CASES.append((name, mutate, expect_err, expect_passed, drop, report3, reasoncol, reasoncol3, dict(kw, extra=extra)))


def _ded(i=3, **over):
    d = {"tier3_class": "deductive", "deduction": {"code_pointer": "Q.ets:10", "argument": "纯重算重复不变"},
         "spot_check": {"round": 7, "source": "stress-log", "evidence": "round7 ok"},
         "rounds_source": "deductive+spot", "depth": "deep", "rounds": 1}
    d.update(over)
    t = d.pop("tier", 3)
    return rec(i, t, **d)


case("deductive-green", lambda r: r.update({3: _ded()}) or r, expect_passed=True)
case("deductive-missing-deduction", lambda r: r.update({3: _ded(deduction={})}) or r, expect_err=["deduction.code_pointer"])
case("deductive-missing-spot", lambda r: r.update({3: _ded(spot_check={})}) or r, expect_err=["spot_check.round"])
case("deductive-with-untested", lambda r: r.update({3: _ded(untested=["x"], untested_reason="sample-unreachable", untested_note="y", flags=["unreachable-sample"])}) or r, expect_err=["不得带 untested"])
case("deductive-tier-not3", lambda r: r.update({3: _ded(tier=2)}) or r, expect_err=["档非3"])
case("deductive-bad-enum", lambda r: r.update({3: rec(3, 3, tier3_class="maybe")}) or r, expect_err=["tier3_class 非法枚举"])

case("baseline", lambda r: r, expect_passed=True)
case("motion-narrow-bare-continuous", lambda r: r, expect_passed=True)  # 连续显示 不触发 mp4
case("neg-narrow-bare-wu", lambda r: r.update({1: rec(1, 2, negative=[])}) or r, expect_passed=True)  # 裸无 不触发 negative
case("neg-trigger-missing", lambda r: r.update({5: rec(5, 2, negative=[])}) or r, expect_err=["negative 为空"])
case("oracle-quantifier-trigger", lambda r: r.update({4: rec(4, 2)}) or r, expect_err=["oracle.expected"])
case("oracle-no-quantifier-no-trigger", lambda r: r.update({1: rec(1, 2, oracle=None)}) or r, expect_passed=True)
case("diagnosis-missing", lambda r: r.update({2: rec(2, 1)}) or r, expect_err=["ineffective_diagnosis"])
case("report-missing-row", lambda r: r, expect_err=["报告缺"], )
case("sha-param", lambda r: r, expect_err=["sha"])
case("deep-rounds", lambda r: r.update({6: rec(6, 2, depth="deep", rounds=1, reconciliation={"channel": "dumpdiff", "pairs": ["a"], "note": "x"})}) or r, expect_err=["rounds"])
case("short-probe", lambda r: r.update({1: rec(1, 2, negative=[{"probe": "无", "result": "无"}])}) or r, expect_err=["probe"])
case("oracle-diff", lambda r: r.update({4: rec(4, 2, oracle={"expected": "3", "actual": "3", "diff": "", "source": "f"})}) or r, expect_err=["diff"])
case("override-missing-field", lambda r: r.update({1: rec(1, 2, depth_override={"reason": "x", "cost_saved": "", "tier2_evidence": "y"})}) or r, expect_err=["override"])
case("untested-tier3-hard-cap", lambda r: r.update({1: rec(1, 3, untested=["子项"], untested_reason="evidence-gap")}) or r, expect_err=["硬封顶 2，豁免须"])
case("untested-reason-missing", lambda r: r.update({1: rec(1, 2, untested=["子项"])}) or r, expect_err=["untested_reason"])
case("untested-gap-ok", lambda r: r.update({1: rec(1, 2, untested=["子项"], untested_reason="evidence-gap")}) or r, expect_passed=True)
case("sample-unreachable-no-flag", lambda r: r.update({1: rec(1, 2, untested=["子项"], untested_reason="sample-unreachable", untested_note="补法：造样本")}) or r, expect_err=["unreachable-sample flag"])
case("sample-unreachable-no-note", lambda r: r.update({1: rec(1, 2, untested=["子项"], untested_reason="sample-unreachable", flags=["unreachable-sample"])}) or r, expect_err=["untested_note（补法）"])
case("sample-unreachable-tier3", lambda r: r.update({1: rec(1, 3, untested=["子项"], untested_reason="sample-unreachable", untested_note="补法", flags=["unreachable-sample"])}) or r, expect_err=["硬封顶 2（不可 override）"], report3=True)
case("tool-limit-no-note", lambda r: r.update({1: rec(1, 2, untested=["子项"], untested_reason="tool-limit")}) or r, expect_err=["tool-limit 须填 untested_note"])
case("tool-limit-ok", lambda r: r.update({1: rec(1, 2, untested=["子项"], untested_reason="tool-limit", untested_note="读屏服务未预装，记边界不扣分")}) or r, expect_passed=True)
case("user-deferred-not-in-arb", lambda r: r.update({1: rec(1, 2, untested=["子项"], untested_reason="user-deferred", untested_note="待拍板")}) or r, expect_err=["须列入报告§仲裁"])
case("user-deferred-ok", lambda r: r.update({1: rec(1, 2, untested=["子项"], untested_reason="user-deferred", untested_note="待拍板")}) or r, expect_passed=True)
case("jargon-resource-id", lambda r: r.update({1: rec(1, 2, reason="做了甲。看到 btn:send 无回显。没丙。所以 2 档。复核见 R1")}) or r, expect_err=["内部标识"])
case("jargon-camel", lambda r: r.update({1: rec(1, 2, reason="做了甲。看到 energyMargin 不变。没丙。所以 2 档。复核见 R1")}) or r, expect_err=["内部标识"])
case("jargon-logtag", lambda r: r.update({1: rec(1, 2, reason="做了甲。看到 TRACK_COMMITTED 事件。没丙。所以 2 档。复核见 R1")}) or r, expect_err=["内部标识"])
case("jargon-hash", lambda r: r.update({1: rec(1, 2, reason="做了甲。看到 66cef9bea5455a53 哈希。没丙。所以 2 档。复核见 R1")}) or r, expect_err=["内部标识"])
case("process-word", lambda r: r.update({1: rec(1, 2, reason="做了甲。本轮看到乙。没丙。所以 2 档。复核见 R1")}) or r, expect_err=["过程词"])
case("code-level-exempt", lambda r: r.update({3: rec(3, 3, reason="查源码与配置。compileSdk 36 原生。没跨端壳。所以 3 档。复核见 R3")}) or r, expect_passed=True, reasoncol3="查源码与配置。compileSdk 36 原生。没跨端壳。所以 3 档。复核见 R3")
case("artifact-missing", lambda r: r.update({1: rec(1, 2, artifacts=[{"kind": "png", "path": "nope.png", "step": 1}])}) or r, expect_err=["产物不存在"])
case("tier-mismatch", lambda r: r.update({1: rec(1, 3)}) or r, expect_err=["报告档"])
case("two-sentences", lambda r: r.update({1: rec(1, 2, reason="做了甲看到乙。所以 2 档。复核见 R1")}) or r, expect_err=["四句"])
case("too-long", lambda r: r.update({1: rec(1, 2, reason="做了甲。" * 40 + "所以 2 档。复核见 R1")}) or r, expect_err=["超 160"])
case("missing-pointer", lambda r: r.update({1: rec(1, 2, reason="做了甲。看到乙。没丙。所以 2 档。")}) or r, expect_err=["复核指针"])
case("scope-limited-needs-confirm", lambda r: r, expect_err=["scope_limited"])
case("artifact-step-invalid", lambda r: r.update({1: rec(1, 2, artifacts=[{"kind": "png", "path": "a.png", "step": 99}])}) or r, expect_err=["step"])
case("record-missing", lambda r: r, expect_err=["缺 record"], drop=1)
case("recon-channel-missing", lambda r: r.update({6: rec(6, 2, depth="deep", rounds=3, reconciliation={"channel": "", "note": "x"})}) or r, expect_err=["channel"])
case("recon-note-missing", lambda r: r.update({6: rec(6, 2, depth="deep", rounds=3, reconciliation={"channel": "dumpdiff", "pairs": ["a"]})}) or r, expect_err=["note"])
case("model-mismatch", lambda r: r.update({1: dict(rec(1, 2), model="mB")}) or r, expect_err=["混用"])
case("claim-mismatch", lambda r: r.update({1: dict(rec(1, 2), claim_id="R2")}) or r, expect_err=["混用"])
case("deep-selfreport-shallow", lambda r: r.update({6: rec(6, 2, depth="shallow", rounds=1, reconciliation={"channel": "dumpdiff", "pairs": ["a"], "note": "x"})}) or r, expect_err=["depth_override"])
case("untested-tier3-keyword-bypass", lambda r: r.update({1: rec(1, 3, untested=["子项"], reason="做了甲。看到乙。没丙注记。所以 3 档。复核见 R1")}) or r, expect_err=["untested"], report3=True)
case("reason-col-jargon", lambda r: r, expect_err=["报告理由列"], reasoncol="做了甲。看到 btn:send 无回显。没丙。所以 2 档。复核见 R1")
case("reason-col-diverge", lambda r: r, expect_err=["不一致"], reasoncol="做了甲。看到别的。没丙。所以 2 档。复核见 R1")
case("flags-enum", lambda r: r.update({1: dict(rec(1, 2), rubric_flags=["bogus"])}) or r, expect_err=["枚举"])
case("mp4-ext", lambda r: r.update({7: rec(7, 2, artifacts=[{"kind": "mp4", "path": "a.png", "step": 1}])}) or r, expect_err=["扩展名"])
case("unfrozen-default-refused", lambda r: r, expect_err=["冻结 sha 未提供"])
case("rounds-source-missing", lambda r: r.update({1: {k: v for k, v in rec(1, 2).items() if k != "rounds_source"}}) or r, expect_err=["rounds_source"])


def run(tmp, records, extra=(), report=REPORT, drop=None, unfrozen=True, dict_vacuum=False, narrow_report=False, report_pending=False, arb_r10=False, hardgate=False):
    rd = tmp / "records" / "mA"
    rd.mkdir(parents=True, exist_ok=True)
    for i, r in records.items():
        if drop == i:
            continue
        (rd / f"R{i}.json").write_text(json.dumps(r, ensure_ascii=False))
    rub = {"schema": "x"} if dict_vacuum else ([dict(r, type="hard-gate") if i == 1 else r for i, r in enumerate(RUB, 1)] if hardgate else RUB)
    (tmp / "rubric.json").write_text(json.dumps(rub, ensure_ascii=False))
    if narrow_report:
        report = "\n".join("|".join(l.strip().strip("|").split("|")[:6]) + "|" if l.strip().startswith("| R") else l for l in report.splitlines())
    if report_pending:
        report = report.replace("| R1 | G | 等权 | 2 |", "| R1 | G | 等权 | 待定 |", 1)
    if arb_r10:
        report = report + "\n## 仲裁\n\n- R10 留用户拍板\n"
    (tmp / "report.md").write_text(report)
    (tmp / "a.png").write_bytes(b"x")
    (tmp / "b.mp4").write_bytes(b"x")
    p = subprocess.run([sys.executable, str(GATE), str(tmp / "report.md"), "--records", str(tmp / "records"),
                        "--task-root", str(tmp), "--models", "mA", "--rubric", str(tmp / "rubric.json"), *(["--allow-unfrozen"] if unfrozen else []), *extra],
                       capture_output=True, text=True)
    try:
        d = json.loads(p.stdout)
    except json.JSONDecodeError:
        d = {"passed": False, "errors": ["CRASH: " + p.stderr[-160:]]}
    d["_exit"] = p.returncode
    return d


case("pending-escape", lambda r: r.update({1: rec(1, 3, untested=["子项"], untested_reason="evidence-gap", untested_note="x")}) or r, expect_err=["待定"], report_pending=True)
case("dict-vacuum", lambda r: r, expect_err=["缺 items"], dict_vacuum=True)
case("reason-col-missing", lambda r: r, expect_err=["理由列"], narrow_report=True, extra=("--models", "mA,mB"))
case("probe-jargon", lambda r: r.update({1: rec(1, 2, negative=[{"probe": "看 btn:send 是否回显", "result": "无"}])}) or r, expect_err=["probe 含内部标识"])
case("readout-jargon", lambda r: r.update({1: dict(rec(1, 2), steps=[{"op": "甲", "rounds": 1, "target": "x", "readout_human": "energyMargin=320430"}])}) or r, expect_err=["readout_human"])
case("diag-structure", lambda r: r.update({2: rec(2, 1, ineffective_diagnosis="x")}) or r, expect_err=["四字段结构"])
case("arb-substring", lambda r: r.update({1: rec(1, 2, untested=["留用户"], untested_reason="user-deferred", untested_note="暂定")}) or r, expect_err=["仲裁"], arb_r10=True)
case("tier-range", lambda r: r.update({1: rec(1, 9)}) or r, expect_err=["越界"])
case("three-sentences", lambda r: r.update({1: rec(1, 2, reason="做了甲看到乙。没丙。所以 2 档。复核见 R1")}) or r, expect_err=["四句"])
case("forty-char", lambda r: r.update({1: rec(1, 2, reason="做了甲看到乙看到丙看到丁看到戊看到己看到庚看到辛看到壬看到癸看到子看到丑看到寅看到卯。没丙。所以 2 档。复核见 R1")}) or r, expect_err=["40 字"])
case("neg-cluster-deep", lambda r: r.update({5: rec(5, 2, depth="shallow")}) or r, expect_err=["负向簇"])


def main():
    fails = []
    for name, mutate, expect_err, expect_passed, drop, report3, reasoncol, reasoncol3, kw in CASES:
        recs = base()
        mutate(recs)
        extra = ()
        report = REPORT
        if name == "report-missing-row":
            report = REPORT.replace("| R2 | G | 等权 | 1 | 截图 a.png 见现象 | " + REASON.format(t=1, i=2) + " |\n", "")
        if name in ("untested-tier3-hard-cap",) or report3:
            report = REPORT.replace("| R1 | G | 等权 | 2 |", "| R1 | G | 等权 | 3 |")
        if reasoncol:
            report = report.replace("做了甲。看到乙。没丙。所以 2 档。复核见 R1 |", reasoncol + " |", 1)
        if reasoncol3:
            report = report.replace("做了甲。看到乙。没丙。所以 3 档。复核见 R3 |", reasoncol3 + " |", 1)
        if name == "user-deferred-ok":
            report = REPORT + "\n## 仲裁提请\n\n- R1 待用户拍板\n"
        if name == "sha-param":
            extra = ("--frozen-sha", "0" * 64)
        if name == "scope-limited-needs-confirm":
            extra = ("--items", "R1")
        with tempfile.TemporaryDirectory() as td:
            if drop:
                pass
            kw = dict(kw)
            ex = kw.pop("extra", None) or extra
            exit_expect = kw.pop("exit", None)
            out = run(Path(td), recs, ex, report, drop=drop, unfrozen=(name != "unfrozen-default-refused"), **kw)
        errs = " ".join(out["errors"])
        for e in expect_err:
            if e not in errs:
                fails.append(f"{name}: 期望含 {e}，实际 {errs[:100]}")
        if expect_passed and not out["passed"]:
            fails.append(f"{name}: 期望 passed，实际 {errs[:100]}")
    for nm, tier, want in (("halt-tier1", 1, True), ("halt-tier2", 2, False)):
        recs = base()
        recs[6] = rec(6, tier, depth="deep", rounds=3, reconciliation={"channel": "dumpdiff", "pairs": ["a"], "note": "替代"})
        rep = REPORT.replace("| R6 | G | 等权 | 2 |", f"| R6 | G | 等权 | {tier} |")
        with tempfile.TemporaryDirectory() as td:
            out = run(Path(td), recs, report=rep)
        if bool(out.get("halt_required")) != want:
            fails.append(f"{nm}: 期望 halt_required={want}，实际 {out.get('halt_required')}")
        if want and out.get("_exit") != 2:
            fails.append(f"{nm}: 硬门槛 1 档须 exit 2，实际 {out.get('_exit')}")
        if not want and out.get("_exit") == 2:
            fails.append(f"{nm}: 非 halt 不应 exit 2")
    if fails:
        print("FAIL:\n" + "\n".join(fails))
        sys.exit(1)
    print(f"GREEN: {len(CASES)}/{len(CASES)} cases passed")


if __name__ == "__main__":
    main()
